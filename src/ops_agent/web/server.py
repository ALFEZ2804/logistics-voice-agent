"""API documental y emisión de tokens con alcance limitado."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from fastapi import BackgroundTasks, Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from livekit import api
from pydantic import BaseModel, ValidationError

from ..config import DEFAULT_LIVEKIT_AGENT_NAME, DocumentSettings
from ..ingestion import cleanup_once, process_pending
from ..library_store import SupabaseLibrary
from ..logging import get_logger
from ..models import CallRequest, CallSource, DocumentError, DocumentReservation
from ..pdf_extract import MAX_EXTRACTED_CHARS, MAX_PDF_BYTES, MAX_PDF_PAGES
from ..rag.documents import MAX_DOCUMENT_CHUNKS
from ..rag.embeddings import OpenAIEmbeddings
from ..sample_corpus import sample_manifest

_STATIC_DIR = Path(__file__).resolve().parent / "static"
_MAX_JSON = 8 * 1024
_log = get_logger("ops_agent.web")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    async with httpx.AsyncClient(timeout=httpx.Timeout(12, connect=4)) as client:
        app.state.http_client = client
        yield


app = FastAPI(
    title="Conversa con tus documentos",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)


def get_document_settings() -> DocumentSettings:
    return DocumentSettings()


Config = Annotated[DocumentSettings, Depends(get_document_settings)]


def get_backend(request: Request, settings: Config) -> SupabaseLibrary:
    if _public_preview():
        raise DocumentError("library_unavailable", "Solo demo de logística.", 403)
    demo = getattr(request.app.state, "demo_store", None)
    if isinstance(demo, SupabaseLibrary):
        if request.url.path not in {"/api/sample", "/api/calls"}:
            raise DocumentError("library_unavailable", "Solo demo de desarrollo.", 403)
        return demo
    if not settings.supabase_url or not settings.supabase_secret_key:
        raise DocumentError("library_unavailable", "La biblioteca no está configurada.", 503)
    return SupabaseLibrary(settings, request.app.state.http_client)


Backend = Annotated[SupabaseLibrary, Depends(get_backend)]


def _response(value: object, status: int = 200) -> JSONResponse:
    return JSONResponse(value, status, headers={"Cache-Control": "no-store"})


@app.exception_handler(DocumentError)
async def document_error(_request: Request, error: DocumentError) -> JSONResponse:
    response = _response({"error": {"code": error.code, "message": str(error)}}, error.status)
    if error.retry_after is not None:
        response.headers["Retry-After"] = str(error.retry_after)
    return response


async def _body(request: Request, content_type: str, limit: int) -> bytes:
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != content_type:
        raise DocumentError("unsupported_media_type", f"Se requiere {content_type}.", 415)
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > limit:
            raise DocumentError("too_large", "La solicitud supera el tamaño permitido.", 413)
        data.extend(chunk)
    return bytes(data)


async def _model[T: BaseModel](request: Request, model: type[T]) -> T:
    body = await _body(request, "application/json", _MAX_JSON)
    try:
        return model.model_validate_json(body)
    except ValidationError:
        raise DocumentError(
            "invalid_request", "La solicitud contiene campos no válidos.", 422
        ) from None


async def _owner(request: Request, store: SupabaseLibrary) -> UUID:
    return await store.authenticate(request.headers.get("authorization"))


def _scope(request: Request, settings: DocumentSettings, source: CallSource) -> str:
    if source == CallSource.LIBRARY:
        return ""
    secret = settings.document_ip_hmac_secret
    if secret is None:
        raise DocumentError("call_unavailable", "La llamada pública no está configurada.", 503)
    candidate = (
        request.headers.get("x-vercel-forwarded-for", "").strip()
        if os.environ.get("VERCEL") == "1"
        else (request.client.host if request.client else "")
    )
    try:
        address = str(ipaddress.ip_address(candidate))
    except ValueError:
        address = "shared"
    return hmac.new(
        secret.get_secret_value().encode(), address.encode(), hashlib.sha256
    ).hexdigest()


def _unsafe_local_dispatch(request: Request, settings: DocumentSettings) -> bool:
    if (
        os.getenv("VERCEL") == "1"
        or settings.livekit_agent_name.strip() != DEFAULT_LIVEKIT_AGENT_NAME
    ):
        return False
    address = request.scope.get("server")
    host = address[0] if address else request.url.hostname or ""
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host.lower().rstrip(".") == "localhost"


def _public_preview() -> bool:
    return os.getenv("VERCEL_ENV") == "preview" and os.getenv("DOCUMENT_PUBLIC_DEMO_PREVIEW") == "1"


async def _public_demo(request: Request, call: CallRequest | None = None) -> JSONResponse:
    # Rutas fijas. Nunca reenviar cookies, cabeceras, parámetros ni documentos del visitante.
    origin = "https://logistics-voice-agent.vercel.app"
    if call is not None:
        if call.source != CallSource.SAMPLE:
            raise DocumentError("library_unavailable", "Solo demo de logística.", 403)
        outgoing = httpx.Request(
            "POST",
            origin + "/api/calls",
            json={"source": "sample", "mode": "ask", "language": call.language.value},
        )
    else:
        endpoint = "/api/config" if request.url.path == "/api/config" else "/api/sample"
        outgoing = httpx.Request("GET", origin + endpoint)
    try:
        response = await request.app.state.http_client.send(outgoing)
        body = response.json()
        if not isinstance(body, dict) or response.is_redirect:
            raise ValueError
    except (httpx.HTTPError, ValueError) as exc:
        raise DocumentError("call_unavailable", "Demo no disponible.", 503) from exc
    if request.url.path == "/api/config":
        body = {
            "library_available": False,
            "uploads_enabled": False,
            "calls_enabled": False,
            "calls_error_code": "library_unavailable",
            "sample_calls_enabled": body.get("sample_calls_enabled") is True,
            "sample_calls_error_code": body.get("sample_calls_error_code"),
        }
    result = _response(body, response.status_code)
    if "retry-after" in response.headers:
        result.headers["Retry-After"] = response.headers["retry-after"]
    return result


async def _linked_preview(request: Request, path: str) -> JSONResponse:
    # Solo rutas de la interfaz. Nunca reenviar cookies, query, credenciales de Vercel o cron.
    method = request.method
    routes = {
        "config": {"GET"},
        "sample": {"GET"},
        "calls": {"POST"},
        "workspace": {"DELETE"},
        "documents": {"GET", "POST"},
    }
    allowed = routes.get(path, set())
    match = re.fullmatch(r"documents/([a-f0-9-]{36})(?:/(complete|retry|file))?", path)
    if match:
        try:
            UUID(match[1])
        except ValueError:
            return _response({}, 404)
        allowed = {None: {"GET", "DELETE"}, "file": {"GET"}}.get(match[2], {"POST"})
    if method not in allowed:
        return _response({}, 404)
    headers = {}
    auth = request.headers.get("authorization", "")
    if path not in {"config", "sample"} and auth.startswith("Bearer "):
        headers["Authorization"] = auth
    content = b""
    if method == "POST" and path in {"calls", "documents"}:
        content = await _body(request, "application/json", _MAX_JSON)
        headers["Content-Type"] = "application/json"
    outgoing = httpx.Request(
        method, f"https://logistics-voice-agent.vercel.app/api/{path}",
        headers=headers, content=content,
    )
    try:
        response = await request.app.state.http_client.send(outgoing, follow_redirects=False)
        body = response.json()
        if response.is_redirect or not isinstance(body, dict):
            raise ValueError
    except (httpx.HTTPError, ValueError) as exc:
        raise DocumentError("provider_unavailable", "Servicio no disponible.", 503) from exc
    if path == "config":
        body["linked_preview"] = True
    result = _response(body, response.status_code)
    if "retry-after" in response.headers:
        result.headers["Retry-After"] = response.headers["retry-after"]
    return result


if os.getenv("VERCEL_ENV") == "preview" and os.getenv("DOCUMENT_LINKED_PREVIEW") == "1":
    app.add_api_route("/api/{path:path}", _linked_preview, methods=["GET", "POST", "DELETE"])


@app.get("/api/config")
async def config(request: Request, settings: Config) -> JSONResponse:
    if _public_preview():
        return await _public_demo(request)
    demo_only = hasattr(request.app.state, "demo_store")
    library_available = bool(
        settings.supabase_url and settings.supabase_publishable_key and settings.supabase_secret_key
    )
    calls_error_code = (
        "calls_disabled"
        if not settings.document_calls_enabled
        else "library_unavailable"
        if not library_available
        else "call_unavailable"
        if _unsafe_local_dispatch(request, settings)
        or not (
            settings.livekit_url
            and urlsplit(settings.livekit_url).scheme in ("ws", "wss")
            and settings.livekit_api_key
            and settings.livekit_api_secret
        )
        else None
    )
    calls_enabled = calls_error_code is None
    sample_calls_error_code = calls_error_code or (
        None if settings.document_ip_hmac_secret else "sample_scope_unavailable"
    )
    sample_calls_enabled = sample_calls_error_code is None
    return _response(
        {
            "supabase_url": None if demo_only else settings.supabase_url,
            "supabase_publishable_key": None if demo_only else settings.supabase_publishable_key,
            "library_available": library_available and not demo_only,
            "calls_enabled": calls_enabled and not demo_only,
            "calls_error_code": "library_unavailable" if demo_only else calls_error_code,
            "sample_calls_enabled": sample_calls_enabled,
            "sample_calls_error_code": sample_calls_error_code,
            "uploads_enabled": settings.document_uploads_enabled and library_available,
            "upload_limits": {
                "max_pdf_bytes": MAX_PDF_BYTES,
                "max_pdf_pages": MAX_PDF_PAGES,
                "max_extracted_chars": MAX_EXTRACTED_CHARS,
                "max_document_chunks": MAX_DOCUMENT_CHUNKS,
            },
        }
    )


@app.get("/api/sample")
async def sample(request: Request, settings: Config) -> JSONResponse:
    if _public_preview():
        return await _public_demo(request)
    # Keep the public demo chooser independent from private-library availability.
    # Sample voice calls still require the shared document store in /api/calls.
    sample_available = False
    error_code: str | None = "sample_store_unavailable"
    try:
        await get_backend(request, settings).sample()
    except DocumentError as error:
        error_code = (
            "sample_store_unavailable"
            if error.code == "library_unavailable"
            else "sample_unavailable"
        )
    else:
        sample_available = True
        error_code = None
    return _response(
        {
            **sample_manifest(),
            "sample_available": sample_available,
            "sample_error_code": error_code,
        }
    )


@app.post("/api/documents")
async def reserve_document(request: Request, settings: Config) -> JSONResponse:
    if not settings.document_uploads_enabled:
        raise DocumentError("uploads_disabled", "Las subidas están desactivadas.", 503)
    item = await _model(request, DocumentReservation)
    store = get_backend(request, settings)
    return _response(await store.reserve(await _owner(request, store), item), 201)


@app.get("/api/documents")
async def list_documents(
    request: Request, store: Backend, settings: Config, tasks: BackgroundTasks
) -> JSONResponse:
    documents = await store.list_documents(await _owner(request, store))
    if settings.document_uploads_enabled and os.getenv("VERCEL_ENV") == "production":
        pending = [row["id"] for row in documents if row["status"] in {"queued", "processing"}]
        if pending:
            _schedule_ingestion(tasks, request, settings, store, pending)
    return _response({"documents": documents})


@app.get("/api/documents/{doc_id}")
async def get_document(doc_id: UUID, request: Request, store: Backend) -> JSONResponse:
    return _response(await store.get_document(await _owner(request, store), doc_id))


@app.get("/api/maintenance")
async def maintenance(
    request: Request, store: Backend, settings: Config, tasks: BackgroundTasks
) -> JSONResponse:
    secret = os.getenv("CRON_SECRET", "").strip()
    if not secret or os.getenv("VERCEL_ENV") != "production" or not hmac.compare_digest(
        request.headers.get("authorization", "").encode(), f"Bearer {secret}".encode()
    ):
        return _response({"error": "unauthorized"}, 401)
    failures = await cleanup_once(store, batches=3)
    if settings.document_uploads_enabled:
        _schedule_ingestion(tasks, request, settings, store, None)
    return _response({"failed": failures}, 503 if failures else 200)


def _schedule_ingestion(
    tasks: BackgroundTasks,
    request: Request,
    settings: DocumentSettings,
    store: SupabaseLibrary,
    ids: list[str] | None,
) -> None:
    if os.getenv("VERCEL_ENV") != "production":
        return
    if not settings.openai_api_key:
        raise DocumentError("provider_unavailable", "Ingesta no disponible.", 503)
    embeddings = OpenAIEmbeddings(
        settings.openai_api_key.get_secret_value(), request.app.state.http_client
    )
    tasks.add_task(process_pending, store, embeddings, ids)


@app.post("/api/documents/{doc_id}/complete")
async def complete(
    doc_id: UUID, request: Request, settings: Config, store: Backend, tasks: BackgroundTasks
) -> JSONResponse:
    owner = await _owner(request, store)
    result = await store.complete(owner, doc_id, uploads_enabled=settings.document_uploads_enabled)
    if result["status"] == "queued":
        _schedule_ingestion(tasks, request, settings, store, [str(doc_id)])
    return _response(result, 202)


@app.post("/api/documents/{doc_id}/retry")
async def retry(
    doc_id: UUID, request: Request, settings: Config, store: Backend, tasks: BackgroundTasks
) -> JSONResponse:
    owner = await _owner(request, store)
    result = await store.change(owner, doc_id, "retry")
    if result["status"] == "queued":
        _schedule_ingestion(tasks, request, settings, store, [str(doc_id)])
    return _response(result, 202)


@app.delete("/api/workspace")
async def delete_workspace(request: Request, store: Backend) -> JSONResponse:
    owner = await _owner(request, store)
    return _response(await store.rpc("close_workspace", p_owner=str(owner)), 202)


@app.delete("/api/documents/{doc_id}")
async def delete(doc_id: UUID, request: Request, store: Backend) -> JSONResponse:
    owner = await _owner(request, store)
    return _response(await store.change(owner, doc_id, "delete"), 202)


@app.get("/api/documents/{doc_id}/file")
async def file(doc_id: UUID, request: Request, store: Backend) -> JSONResponse:
    owner = await _owner(request, store)
    return _response({"url": await store.sign_file(owner, doc_id)})


@app.post("/api/calls")
async def create_call(request: Request, settings: Config) -> JSONResponse:
    call = await _model(request, CallRequest)
    if _public_preview():
        return await _public_demo(request, call)
    if not settings.document_calls_enabled:
        raise DocumentError("calls_disabled", "Las llamadas documentales están desactivadas.", 503)
    if _unsafe_local_dispatch(request, settings):
        raise DocumentError("call_unavailable", "Usa el arranque aislado de desarrollo.", 503)
    url, key, secret = settings.livekit_url, settings.livekit_api_key, settings.livekit_api_secret
    if not url or urlsplit(url).scheme not in ("ws", "wss") or not key or not secret:
        raise DocumentError("call_unavailable", "Falta la configuración de LiveKit.", 503)
    store = get_backend(request, settings)
    demo_only = hasattr(request.app.state, "demo_store")
    if demo_only and call.source != CallSource.SAMPLE:
        raise DocumentError("library_unavailable", "Solo demo de desarrollo.", 403)
    owner = await _owner(request, store) if call.source == CallSource.LIBRARY else None
    prefix = f"{settings.livekit_agent_name}-" if demo_only else ""
    room = f"web-docs-{prefix}{secrets.token_hex(16)}"
    identity = f"visitor-{secrets.token_hex(16)}"
    scope = _scope(request, settings, call.source)
    call_id = await store.create_call(owner, call, room, identity, scope)
    if demo_only:
        _log.info(
            "demo_dispatch", agent=settings.livekit_agent_name, room=room, call_id=str(call_id)
        )
    token = (
        api.AccessToken(key.get_secret_value(), secret.get_secret_value())
        .with_identity(identity)
        .with_ttl(timedelta(seconds=60))
        .with_grants(
            api.VideoGrants(
                room_join=True,
                room=room,
                can_publish=True,
                can_subscribe=True,
                can_publish_sources=["microphone"],
                can_publish_data=False,
                can_update_own_metadata=False,
            )
        )
        .with_room_config(
            api.RoomConfiguration(
                empty_timeout=30,
                departure_timeout=10,
                agents=[
                    api.RoomAgentDispatch(
                        agent_name=settings.livekit_agent_name,
                        metadata=json.dumps({"v": 2, "kind": "documents", "call_id": str(call_id)}),
                    )
                ],
            )
        )
        .to_jwt()
    )
    return _response(
        {"url": url, "token": token, "call_id": str(call_id), "max_call_seconds": 240}, 201
    )


app.mount("/", StaticFiles(directory=str(_STATIC_DIR), html=True), name="static")
