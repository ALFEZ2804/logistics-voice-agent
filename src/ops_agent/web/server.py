"""API documental y emisión de tokens con alcance limitado."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from livekit import api
from pydantic import BaseModel, ValidationError

from ..config import DocumentSettings
from ..library_store import SupabaseLibrary
from ..local_document_store import LOCAL_OWNER, LocalDocumentStore
from ..models import CallRequest, CallSource, DocumentError, DocumentReservation
from ..pdf_extract import (
    MAX_EXTRACTED_CHARS,
    MAX_PDF_BYTES,
    MAX_PDF_PAGES,
    IngestionFailureError,
)
from ..rag.documents import MAX_DOCUMENT_CHUNKS
from ..sample_corpus import sample_manifest

_STATIC_DIR = Path(__file__).resolve().parent / "static"
_MAX_JSON = 8 * 1024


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
Store = LocalDocumentStore | SupabaseLibrary


def _is_local(request: Request) -> bool:
    host = request.url.hostname
    origin = request.headers.get("origin")
    return (
        host in ("127.0.0.1", "localhost", "::1")
        and request.client is not None
        and request.client.host in ("127.0.0.1", "::1")
        and (not origin or origin == f"{request.url.scheme}://{request.url.netloc}")
    )


def get_backend(request: Request, settings: Config) -> Store:
    if settings.document_local_mode:
        if os.environ.get("VERCEL") == "1" or not _is_local(request):
            raise DocumentError("local_only", "El modo local solo admite conexiones locales.", 403)
        return LocalDocumentStore(settings.document_local_db)
    if not settings.supabase_url or not settings.supabase_secret_key:
        raise DocumentError("library_unavailable", "La biblioteca no está configurada.", 503)
    return SupabaseLibrary(settings, request.app.state.http_client)


Backend = Annotated[Store, Depends(get_backend)]


def _response(value: object, status: int = 200) -> JSONResponse:
    return JSONResponse(value, status, headers={"Cache-Control": "no-store"})


@app.exception_handler(DocumentError)
async def document_error(_request: Request, error: DocumentError) -> JSONResponse:
    response = _response({"error": {"code": error.code, "message": str(error)}}, error.status)
    if error.retry_after is not None:
        response.headers["Retry-After"] = str(error.retry_after)
    return response


@app.exception_handler(sqlite3.Error)
async def local_storage_unavailable(request: Request, _error: sqlite3.Error) -> JSONResponse:
    error = DocumentError("library_unavailable", "La biblioteca local no está disponible.", 503)
    return await document_error(request, error)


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


async def _owner(request: Request, store: Store) -> UUID:
    if isinstance(store, LocalDocumentStore):
        return LOCAL_OWNER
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


@app.get("/api/config")
async def config(request: Request, settings: Config) -> JSONResponse:
    local = settings.document_local_mode and _is_local(request) and os.environ.get("VERCEL") != "1"
    supabase_store_available = bool(
        settings.supabase_url and settings.supabase_publishable_key and settings.supabase_secret_key
    )
    library_available = local or (not settings.document_local_mode and supabase_store_available)
    calls_error_code = (
        "calls_disabled"
        if not settings.document_calls_enabled
        else "library_unavailable"
        if not library_available
        else "call_unavailable"
        if not (
            settings.livekit_url
            and urlsplit(settings.livekit_url).scheme in ("ws", "wss")
            and settings.livekit_api_key
            and settings.livekit_api_secret
        )
        else None
    )
    calls_enabled = calls_error_code is None
    sample_calls_error_code = calls_error_code or (
        None if local or settings.document_ip_hmac_secret else "sample_scope_unavailable"
    )
    sample_calls_enabled = sample_calls_error_code is None
    return _response(
        {
            "supabase_url": None if local else settings.supabase_url,
            "supabase_publishable_key": None if local else settings.supabase_publishable_key,
            "library_available": library_available,
            "calls_enabled": calls_enabled,
            "calls_error_code": calls_error_code,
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


@app.post("/api/documents/{doc_id}/upload")
async def upload_document(
    doc_id: UUID, request: Request, settings: Config, store: Backend
) -> JSONResponse:
    if not isinstance(store, LocalDocumentStore):
        raise DocumentError("document_not_found", "Ruta no disponible.", 404)
    if not settings.document_uploads_enabled:
        raise DocumentError("uploads_disabled", "Las subidas están desactivadas.", 503)
    pdf = await _body(request, "application/pdf", MAX_PDF_BYTES)
    try:
        result = await store.upload(LOCAL_OWNER, doc_id, pdf)
    except IngestionFailureError as exc:
        raise DocumentError(
            exc.code,
            str(exc),
            503
            if exc.code in ("ingestion_unavailable", "processing_timeout", "provider_unavailable")
            else 422,
        ) from exc
    return _response(result, 201)


@app.get("/api/documents")
async def list_documents(request: Request, store: Backend) -> JSONResponse:
    return _response({"documents": await store.list_documents(await _owner(request, store))})


@app.get("/api/documents/{doc_id}")
async def get_document(doc_id: UUID, request: Request, store: Backend) -> JSONResponse:
    return _response(await store.get_document(await _owner(request, store), doc_id))


@app.post("/api/documents/{doc_id}/complete")
async def complete(
    doc_id: UUID, request: Request, settings: Config, store: Backend
) -> JSONResponse:
    owner = await _owner(request, store)
    if isinstance(store, LocalDocumentStore):
        result = await store.get_document(owner, doc_id)
        if result["status"] != "ready":
            code = "upload_missing" if settings.document_uploads_enabled else "uploads_disabled"
            raise DocumentError(
                code,
                "El archivo subido aún no está disponible.",
                409 if settings.document_uploads_enabled else 503,
            )
        return _response({"id": str(doc_id), "status": "ready"}, 202)
    return _response(
        await store.complete(owner, doc_id, uploads_enabled=settings.document_uploads_enabled), 202
    )


@app.post("/api/documents/{doc_id}/retry")
async def retry(doc_id: UUID, request: Request, store: Backend) -> JSONResponse:
    owner = await _owner(request, store)
    if isinstance(store, LocalDocumentStore):
        await store.get_document(owner, doc_id)
        raise DocumentError("retry_unavailable", "Vuelve a seleccionar el PDF.", 409)
    return _response(await store.change(owner, doc_id, "retry"), 202)


@app.delete("/api/documents/{doc_id}")
async def delete(doc_id: UUID, request: Request, store: Backend) -> JSONResponse:
    owner = await _owner(request, store)
    if isinstance(store, LocalDocumentStore):
        await store.delete(owner, doc_id)
        return _response({"id": str(doc_id), "status": "deleting"}, 202)
    return _response(await store.change(owner, doc_id, "delete"), 202)


@app.get("/api/documents/{doc_id}/file")
async def file(doc_id: UUID, request: Request, store: Backend) -> JSONResponse:
    owner = await _owner(request, store)
    if isinstance(store, LocalDocumentStore):
        await store.file(owner, doc_id)
        return _response({"url": f"/api/documents/{doc_id}/local-file"})
    return _response({"url": await store.sign_file(owner, doc_id)})


@app.get("/api/documents/{doc_id}/local-file")
async def local_file(doc_id: UUID, store: Backend) -> Response:
    if not isinstance(store, LocalDocumentStore):
        raise DocumentError("document_not_found", "No se encuentra el documento.", 404)
    pdf = await store.file(LOCAL_OWNER, doc_id)
    return Response(
        pdf,
        media_type="application/pdf",
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.post("/api/calls")
async def create_call(request: Request, settings: Config) -> JSONResponse:
    call = await _model(request, CallRequest)
    if not settings.document_calls_enabled:
        raise DocumentError("calls_disabled", "Las llamadas documentales están desactivadas.", 503)
    url, key, secret = settings.livekit_url, settings.livekit_api_key, settings.livekit_api_secret
    if not url or urlsplit(url).scheme not in ("ws", "wss") or not key or not secret:
        raise DocumentError("call_unavailable", "Falta la configuración de LiveKit.", 503)
    store = get_backend(request, settings)
    owner = await _owner(request, store) if call.source == CallSource.LIBRARY else None
    room, identity = f"web-docs-{secrets.token_hex(16)}", f"visitor-{secrets.token_hex(16)}"
    if isinstance(store, LocalDocumentStore):
        call_id = await store.create_call(owner, call, room, identity)
    else:
        scope = _scope(request, settings, call.source)
        call_id = await store.create_call(owner, call, room, identity, scope)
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
