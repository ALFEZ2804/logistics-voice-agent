"""API FastAPI para preparar documentos y autorizar una llamada efímera."""

from __future__ import annotations

import ipaddress
import json
import secrets
from datetime import timedelta
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from livekit import api

from ..config import DemoSettings
from ..document_store import (
    DemoDisabledError,
    DocumentStoreError,
    DocumentUnavailableError,
    RateLimitedError,
    RedisDocumentStore,
)
from ..logging import configure_logging, get_logger
from ..rag.documents import DocumentPage, chunk_document

_STATIC_DIR = Path(__file__).resolve().parent / "static"
_MAX_DOCUMENT_BODY = 1 * 1024 * 1024
_MAX_CALL_BODY = 1 * 1024
_ID_CHARS = frozenset("0123456789abcdef")
configure_logging()
_log = get_logger("ops_agent.web")
app = FastAPI(title="Voice PDF Demo", docs_url=None, redoc_url=None)


def get_demo_settings() -> DemoSettings:
    return DemoSettings()


def get_store(settings: Annotated[DemoSettings, Depends(get_demo_settings)]) -> RedisDocumentStore:
    return RedisDocumentStore(settings)


async def _read_json(
    request: Request, limit: int
) -> tuple[dict[str, object] | None, JSONResponse | None]:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        return None, _error("unsupported_media_type", "Se requiere application/json.", 415)
    body = bytearray()
    async for part in request.stream():
        body.extend(part)
        if len(body) > limit:
            return None, _error("too_large", "La solicitud supera el tamaño permitido.", 413)
    try:
        value = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, _error("invalid_request", "La solicitud no es JSON válido.", 422)
    if not isinstance(value, dict):
        return None, _error("invalid_request", "La solicitud debe ser un objeto JSON.", 422)
    return value, None


def _error(code: str, message: str, status: int, *, retry_after: int | None = None) -> JSONResponse:
    headers = {"Cache-Control": "no-store"}
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    return JSONResponse(
        {"error": {"code": code, "message": message}}, status_code=status, headers=headers
    )


def _response(content: dict[str, object], status: int = 200) -> JSONResponse:
    return JSONResponse(content, status_code=status, headers={"Cache-Control": "no-store"})


def _scope(request: Request) -> str:
    forwarded = request.headers.get("x-vercel-forwarded-for")
    candidate = (
        forwarded.strip() if forwarded else (request.client.host if request.client else "shared")
    )
    try:
        ipaddress.ip_address(candidate)
    except ValueError:
        return "shared"
    return candidate


def _validate_pages(value: object) -> list[DocumentPage]:
    if not isinstance(value, list) or not 1 <= len(value) <= 60:
        raise ValueError("El documento debe contener entre 1 y 60 páginas.")
    pages: list[DocumentPage] = []
    total = 0
    expected = 1
    for item in value:
        if (
            not isinstance(item, dict)
            or type(item.get("page")) is not int
            or item["page"] != expected
        ):
            raise ValueError("Las páginas deben estar numeradas en orden, de 1 a 60.")
        text = item.get("text")
        if not isinstance(text, str):
            raise ValueError("Cada página debe contener texto.")
        total += len(text)
        if total > 160_000:
            raise ValueError("El texto extraído supera el límite permitido.")
        pages.append(DocumentPage(page=expected, text=text))
        expected += 1
    return pages


@app.post("/api/documents")
async def prepare_document(
    request: Request, store: Annotated[RedisDocumentStore, Depends(get_store)]
) -> JSONResponse:
    payload, error = await _read_json(request, _MAX_DOCUMENT_BODY)
    if error:
        return error
    assert payload is not None
    try:
        chunks = chunk_document(_validate_pages(payload.get("pages")))
        if not chunks:
            raise ValueError("El documento no contiene términos indexables.")
        from ..rag.retriever import Bm25Retriever

        Bm25Retriever(chunks)
    except (RuntimeError, ValueError) as exc:
        return _error("invalid_document", str(exc), 422)
    try:
        document_id = await store.prepare(chunks, scope=_scope(request))
    except RateLimitedError as exc:
        return _error(
            "rate_limited", "Se ha alcanzado el límite temporal.", 429, retry_after=exc.retry_after
        )
    except (DemoDisabledError, DocumentStoreError):
        return _error("demo_unavailable", "La demo no está disponible ahora.", 503)
    return _response({"document_session_id": document_id, "expires_in_seconds": 900}, 201)


@app.post("/api/calls")
async def create_call(
    request: Request,
    store: Annotated[RedisDocumentStore, Depends(get_store)],
    settings: Annotated[DemoSettings, Depends(get_demo_settings)],
) -> JSONResponse:
    payload, error = await _read_json(request, _MAX_CALL_BODY)
    if error:
        return error
    assert payload is not None
    document_id = payload.get("document_session_id")
    if (
        not isinstance(document_id, str)
        or len(document_id) != 64
        or any(char not in _ID_CHARS for char in document_id)
    ):
        return _error("invalid_request", "La preparación indicada no es válida.", 422)
    if not settings.livekit_ready or not store.ready:
        return _error("demo_unavailable", "La demo no está disponible ahora.", 503)
    assert (
        settings.livekit_api_key is not None
        and settings.livekit_api_secret is not None
        and settings.livekit_url is not None
    )
    room_name = f"web-doc-{secrets.token_hex(16)}"
    identity = f"visitor-{secrets.token_hex(16)}"
    token = (
        api.AccessToken(
            settings.livekit_api_key.get_secret_value(),
            settings.livekit_api_secret.get_secret_value(),
        )
        .with_identity(identity)
        .with_ttl(timedelta(seconds=60))
        .with_grants(
            api.VideoGrants(
                room_join=True,
                room=room_name,
                can_publish=True,
                can_subscribe=True,
                can_publish_data=False,
                can_update_own_metadata=False,
                can_publish_sources=["microphone"],
            )
        )
        .with_room_config(
            api.RoomConfiguration(
                empty_timeout=30,
                departure_timeout=10,
                agents=[
                    api.RoomAgentDispatch(
                        agent_name=settings.livekit_agent_name,
                        metadata=json.dumps({"v": 1, "mode": "document"}),
                    )
                ],
            )
        )
        .to_jwt()
    )
    try:
        await store.reserve(
            document_id, room_name=room_name, identity=identity, scope=_scope(request)
        )
    except DocumentUnavailableError:
        return _error("document_unavailable", "La preparación ya no está disponible.", 410)
    except RateLimitedError as exc:
        return _error(
            "rate_limited", "Se ha alcanzado el límite temporal.", 429, retry_after=exc.retry_after
        )
    except DemoDisabledError:
        return _error("demo_unavailable", "La demo no está disponible ahora.", 503)
    except DocumentStoreError:
        return _error("demo_unavailable", "La demo no está disponible ahora.", 503)
    _log.info("document_call_authorized", mode="document")
    return _response({"token": token, "url": settings.livekit_url, "max_call_seconds": 240})


app.mount("/", StaticFiles(directory=str(_STATIC_DIR), html=True), name="static")


__all__ = ["app", "get_demo_settings", "get_store"]
