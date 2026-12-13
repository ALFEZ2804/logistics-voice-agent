"""Arranque local de la demo. No se importa desde Vercel ni desde el worker alojado."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import uvicorn
from dotenv import dotenv_values
from livekit.agents import AgentServer, JobRequest
from pydantic import ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .agent import _check_phase1_credentials, entrypoint
from .config import DocumentSettings, Settings
from .library_store import SupabaseLibrary
from .logging import configure_logging, get_logger
from .models import CallRequest, CallSource, DocumentError
from .sample_corpus import SAMPLE_TITLES
from .web.server import app, get_document_settings

ROOT = Path(__file__).resolve().parents[2]
HOST = "127.0.0.1"


def linked_credentials() -> dict[str, str]:
    ref_file = ROOT / "supabase/.temp/project-ref"
    ref = ref_file.read_text().strip() if ref_file.is_file() else ""
    if not re.fullmatch("[a-z]{20}", ref):
        raise RuntimeError("Falta el vínculo local. Comprueba supabase link y el proyecto.")
    installed = shutil.which("supabase")
    cli = (
        [installed]
        if installed
        else ["npx.cmd" if os.name == "nt" else "npx", "--offline", "--yes", "supabase"]
    )
    try:
        result = subprocess.run(
            [*cli, "projects", "api-keys", f"--remote={ref}", "--reveal", "-o", "json"],
            cwd=ROOT,
            capture_output=True,
            timeout=30,
            check=True,
        )
        keys = {
            row["type"]: row["api_key"]
            for row in json.loads(result.stdout)
            if row["type"] in ("secret", "publishable")
        }
        if not (
            keys["secret"].startswith("sb_secret_")
            and keys["publishable"].startswith("sb_publishable_")
        ):
            raise ValueError
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError):
        raise RuntimeError(
            "No se pudieron cargar las claves vinculadas. Revisa Supabase CLI 3.6, "
            "supabase login y el acceso al proyecto, o usa variables sin --linked."
        ) from None
    return {
        "SUPABASE_URL": f"https://{ref}.supabase.co",
        "SUPABASE_SECRET_KEY": keys["secret"],
        "SUPABASE_PUBLISHABLE_KEY": keys["publishable"],
    }


def configure(linked: bool, trace: bool) -> DocumentSettings:
    if any(
        os.getenv(key)
        for key in (
            "LIVEKIT_AGENT_NAME_OVERRIDE",
            "LIVEKIT_WORKER_TOKEN",
            "LIVEKIT_AGENT_DEPLOYMENT",
            "VERCEL",
        )
    ):
        raise RuntimeError("Retira del proceso las variables de hosting de LiveKit o Vercel.")
    if os.getenv("OPS_LOCAL") == "1":
        raise RuntimeError("Usa los procesos locales separados con OPS_LOCAL.")
    linked_env = linked_credentials() if linked else {}
    fields = {
        name.upper() for name in Settings.model_fields.keys() | DocumentSettings.model_fields.keys()
    }
    for key, value in dotenv_values(ROOT / ".env", interpolate=False).items():
        if value is not None and key.upper() in fields | {"DEEPGRAM_KEY"}:
            os.environ.setdefault(key.upper(), value)
    os.environ.update(linked_env)
    os.environ.update(
        LIVEKIT_AGENT_NAME=f"ops-dev-{secrets.token_hex(8)}",
        DOCUMENT_IP_HMAC_SECRET=secrets.token_hex(32),
        DOCUMENT_UPLOADS_ENABLED="false",
        LOG_LEVEL="INFO",
        DOCUMENT_DEMO_TRACE="true" if trace else "false",
    )
    try:
        settings = DocumentSettings()
        voice = Settings()  # type: ignore[call-arg]
    except ValidationError as exc:
        names = ", ".join(str(error["loc"][0]).upper() for error in exc.errors())
        raise RuntimeError(f"Variables ausentes o inválidas: {names}") from None
    _check_phase1_credentials(voice)
    if not settings.document_calls_enabled:
        raise RuntimeError("Configura DOCUMENT_CALLS_ENABLED=true para probar voz.")
    if not settings.livekit_ready or not (settings.livekit_url or "").startswith("wss://"):
        raise RuntimeError("Revisa LIVEKIT_URL (wss), LIVEKIT_API_KEY y LIVEKIT_API_SECRET.")
    if not settings.openai_api_key:
        raise RuntimeError("Falta OPENAI_API_KEY para la recuperación híbrida.")
    if not (
        settings.supabase_secret_key
        and settings.supabase_publishable_key
        and re.fullmatch(r"https://[a-z0-9]+\.supabase\.co/?", settings.supabase_url or "")
    ):
        raise RuntimeError(
            "Revisa SUPABASE_URL, SUPABASE_PUBLISHABLE_KEY y SUPABASE_SECRET_KEY o usa --linked."
        )
    return settings


class DemoReservations(SupabaseLibrary):
    """reserve_call modificaría la cuota global sample:total de los usuarios reales."""

    remaining = 12

    async def create_call(
        self, owner: UUID | None, request: CallRequest, room_name: str, identity: str, scope: str
    ) -> UUID:
        prefix = f"web-docs-{self._settings.livekit_agent_name}-"
        if (
            owner
            or request.source != CallSource.SAMPLE
            or not room_name.startswith(prefix)
            or not self._settings.livekit_agent_name.startswith("ops-dev-")
        ):
            raise DocumentError("invalid_request", "Solo demo de desarrollo.", 403)
        if self.remaining <= 0:
            raise DocumentError("rate_limited", "Agotadas las 12 llamadas de este arranque.", 429)
        self.remaining -= 1
        rows = await self._rows(
            select="id,sample_key",
            status="eq.ready",
            owner_id="is.null",
            sample_key=f"in.({','.join(SAMPLE_TITLES)})",
            order="sample_key.asc",
        )
        if {row["sample_key"] for row in rows} != set(SAMPLE_TITLES):
            raise DocumentError("sample_unavailable", "Demo incompleta.", 503)
        call_id = uuid4()
        await self._request(
            "POST",
            "/rest/v1/call_sessions",
            json={
                "id": str(call_id),
                "room_name": room_name,
                "identity": identity,
                "source": request.source,
                "mode": request.mode,
                "language": request.language,
                "document_ids": [row["id"] for row in rows],
                "claim_by": (datetime.now(UTC) + timedelta(seconds=60)).isoformat(),
            },
        )
        return call_id


async def serve(settings: DocumentSettings, sock: socket.socket) -> None:
    name = settings.livekit_agent_name
    log = get_logger("ops_agent.dev")
    async with httpx.AsyncClient(timeout=httpx.Timeout(12, connect=4)) as client:
        demo = DemoReservations(settings, client)
        await demo.sample()
        app.state.demo_store = demo
        app.dependency_overrides[get_document_settings] = lambda: settings
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=[HOST, "localhost"])
        web = uvicorn.Server(uvicorn.Config(app, log_config=None, proxy_headers=False))
        server = AgentServer(host=HOST, port=0, num_idle_processes=1, max_retry=3)
        registered = asyncio.Event()

        def ready(worker_id: str, _: object) -> None:
            log.info("demo_registered", agent=name, worker=worker_id)
            registered.set()

        async def accept(request: JobRequest) -> None:
            if request.job.agent_name != name or not request.room.name.startswith(
                f"web-docs-{name}-"
            ):
                await request.reject()
                return
            await request.accept()

        server.rtc_session(entrypoint, agent_name=name, on_request=accept)
        server.on("worker_registered", ready)
        worker = asyncio.create_task(server.run(devmode=True))
        worker.add_done_callback(lambda _: registered.set())
        try:
            await asyncio.wait_for(registered.wait(), timeout=40)
            if worker.done():
                await worker
                raise RuntimeError("El worker salió antes de registrarse.")
            worker.add_done_callback(lambda _: setattr(web, "should_exit", True))
            log.info("demo_local", url=f"http://{HOST}:{sock.getsockname()[1]}", agent=name)
            # Uvicorn reemite SIGINT al salir. El runner cancela la tarea principal,
            # que debe recibir esa cancelación antes de esperar el cierre de LiveKit.
            await asyncio.shield(web.serve(sockets=[sock]))
            if worker.done():
                await worker
        finally:
            async with asyncio.timeout(25):
                await server.aclose()
                await asyncio.gather(worker, return_exceptions=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--linked", action="store_true", help="Usar el proyecto Supabase vinculado")
    parser.add_argument("--trace", action="store_true", help="Mostrar contenido hablado de la demo")
    parser.add_argument("--port", type=int, default=8010)
    args = parser.parse_args()
    configure_logging(json_logs=True, documents=True)
    with socket.socket() as sock:
        try:
            sock.bind((HOST, args.port))
        except (OSError, OverflowError):
            parser.error(f"Puerto {args.port} ocupado o inválido. Prueba --port 8011.")
        try:
            asyncio.run(serve(configure(args.linked, args.trace), sock))
        except KeyboardInterrupt:
            print("Demo detenida.")
        except DocumentError as exc:
            parser.error(f"Supabase: {exc.code}. Revisa la conexión, las claves y los tres PDFs.")
        except TimeoutError:
            parser.error("Tiempo agotado al registrar o cerrar el worker. Revisa LiveKit y la red.")
        except RuntimeError as exc:
            parser.error(str(exc))


if __name__ == "__main__":
    main()
