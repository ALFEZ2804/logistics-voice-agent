"""Integración optativa de Auth, Storage y REST contra Supabase desechable local."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
from urllib.parse import quote, urlsplit
from uuid import UUID, uuid4

import httpx
from pydantic import SecretStr

from ops_agent.config import DocumentSettings
from ops_agent.ingestion import Lease, _ingest
from ops_agent.library_store import BUCKET, SupabaseLibrary
from ops_agent.models import DocumentError, DocumentReservation
from ops_agent.rag.embeddings import EMBEDDING_DIMENSIONS, OpenAIEmbeddings
from ops_agent.sample_corpus import EXAMPLES


def local_config() -> DocumentSettings:
    installed = shutil.which("supabase")
    program = (
        (installed,)
        if installed
        else ("npx.cmd" if os.name == "nt" else "npx", "--offline", "--yes", "supabase")
    )
    output = subprocess.run(
        [*program, "status", "-o", "env"], check=True, capture_output=True, timeout=60, text=True
    ).stdout
    values = {}
    for line in output.splitlines():
        name, sep, value = line.partition("=")
        if sep:
            values[name] = value.strip().strip('"')
    url = values["API_URL"]
    if urlsplit(url).hostname not in ("localhost", "127.0.0.1", "::1"):
        raise RuntimeError("La prueba solo admite un Supabase local.")
    return DocumentSettings(
        _env_file=None,  # type: ignore[call-arg]
        supabase_url=url,
        supabase_publishable_key=values.get("PUBLISHABLE_KEY") or values["ANON_KEY"],
        supabase_secret_key=SecretStr(values.get("SECRET_KEY") or values["SERVICE_ROLE_KEY"]),
    )


async def check(settings: DocumentSettings, pdf: bytes) -> None:
    assert settings.supabase_url and settings.supabase_secret_key
    key = settings.supabase_secret_key.get_secret_value()
    admin = {"apikey": key}
    if key.count(".") == 2:
        admin["Authorization"] = f"Bearer {key}"
    public = {"apikey": settings.supabase_publishable_key or ""}
    password = f"Test-{uuid4()}"
    doc_id = uuid4()
    async with httpx.AsyncClient(base_url=settings.supabase_url, timeout=20) as client:
        users: list[UUID] = []
        store = SupabaseLibrary(settings, client)
        path: str | None = None
        try:
            sessions = []
            for _ in range(2):
                auth = {"email": f"document-test-{uuid4()}@example.com", "password": password}
                created = await client.post(
                    "/auth/v1/admin/users",
                    headers=admin,
                    json={
                        **auth,
                        "email_confirm": True,
                    },
                )
                created.raise_for_status()
                users.append(UUID(created.json()["id"]))
                signed_in = await client.post(
                    "/auth/v1/token", headers=public, params={"grant_type": "password"}, json=auth
                )
                signed_in.raise_for_status()
                bearer = f"Bearer {signed_in.json()['access_token']}"
                assert await store.authenticate(bearer) == users[-1]
                sessions.append({**public, "Authorization": bearer})

            reservation = await store.reserve(
                users[0],
                DocumentReservation(
                    id=doc_id,
                    title="Guía de gastos ficticia",
                    size_bytes=len(pdf),
                ),
            )
            upload = reservation["upload"]
            assert isinstance(upload, dict)
            path = str(upload["path"])
            put = await client.put(
                f"/storage/v1/object/upload/sign/{BUCKET}/{quote(path)}",
                params={"token": upload["token"]},
                headers=public,
                files={"": ("test.pdf", pdf, "application/pdf")},
            )
            put.raise_for_status()
            print("Storage aceptó la subida firmada", flush=True)

            for headers in [public, *sessions]:
                direct = await client.get("/rest/v1/chunks", headers=headers)
                assert direct.status_code in (401, 403, 404)
                rpc = await client.post("/rest/v1/rpc/cleanup_documents", headers=headers, json={})
                assert rpc.status_code in (401, 403, 404)
                file = await client.get(
                    f"/storage/v1/object/{BUCKET}/{quote(path)}", headers=headers
                )
                assert not file.is_success
            try:
                await store.get_document(users[1], doc_id)
            except DocumentError as exc:
                assert exc.status == 404
            else:
                raise AssertionError("El segundo usuario vio un documento ajeno.")

            complete = await store.complete(users[0], doc_id, uploads_enabled=True)
            assert complete["status"] == "queued"
            print("Aislamiento de usuarios y transición a queued verificados", flush=True)

            def fake_embeddings(request: httpx.Request) -> httpx.Response:
                texts = json.loads(request.content)["input"]
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {"index": index, "embedding": [1.0] * EMBEDDING_DIMENSIONS}
                            for index in range(len(texts))
                        ],
                    },
                )

            lease = Lease.model_validate(await store.rpc("claim_ingestion", p_only=[str(doc_id)]))
            async with httpx.AsyncClient(transport=httpx.MockTransport(fake_embeddings)) as mock:
                await _ingest(store, OpenAIEmbeddings("test-key", mock), lease)
            assert (await store.get_document(users[0], doc_id))["status"] == "ready"
            original = await client.get(await store.sign_file(users[0], doc_id))
            original.raise_for_status()
            assert original.content == pdf
            print("Ingesta hasta ready y descarga firmada verificadas", flush=True)
        finally:
            if users:
                try:
                    await store.change(users[0], doc_id, "delete")
                except DocumentError as exc:
                    if exc.status != 404:
                        raise
                if path is not None:
                    # El entorno desechable elimina directamente solo el archivo de esta prueba.
                    await store.remove(str(doc_id), path)
            for user in users:
                deleted = await client.delete(f"/auth/v1/admin/users/{user}", headers=admin)
                deleted.raise_for_status()


if __name__ == "__main__":
    try:
        asyncio.run(check(local_config(), (EXAMPLES / "devoluciones.pdf").read_bytes()))
    except httpx.HTTPStatusError as failure:
        raise SystemExit(
            f"HTTP {failure.response.status_code} en {failure.request.url.path}"
        ) from None
    except (
        RuntimeError,
        ValueError,
        KeyError,
        AssertionError,
        OSError,
        subprocess.SubprocessError,
    ) as failure:
        raise SystemExit(f"Integración interrumpida: {type(failure).__name__}") from None
