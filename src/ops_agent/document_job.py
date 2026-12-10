"""Vincula la sesión LiveKit a la reserva y al recuperador de documentos."""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Callable
from time import monotonic
from typing import Literal
from uuid import UUID

import httpx
from livekit import rtc
from livekit.agents import AgentSession, JobContext, room_io
from pydantic import BaseModel, ConfigDict, ValidationError

from .config import DocumentSettings
from .document_voice_agent import CITATIONS_TOPIC, DocumentVoiceAgent
from .library_store import SupabaseLibrary
from .local_document_store import LocalDocumentStore
from .logging import get_logger
from .models import DocumentError, EvidenceChunk, Language
from .observability import MetricsReporter
from .rag.embeddings import OpenAIEmbeddings
from .rag.hybrid import HybridRetriever


class Dispatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    v: Literal[2]
    kind: Literal["documents"]
    call_id: UUID


async def run_document_job(
    ctx: JobContext, session_factory: Callable[[Language], AgentSession[None]]
) -> None:
    config = DocumentSettings()
    if not ctx.room.name.startswith("web-docs-"):
        ctx.shutdown(reason="invalid document room")
        return
    try:
        dispatch = Dispatch.model_validate_json(ctx.job.metadata)
    except ValidationError:
        ctx.shutdown(reason="invalid document dispatch")
        return

    client = httpx.AsyncClient(timeout=httpx.Timeout(12, connect=3))
    store = (
        LocalDocumentStore(config.document_local_db)
        if config.document_local_mode
        else SupabaseLibrary(config, client)
    )
    started = monotonic()
    try:
        claim = await store.claim(ctx.room.name, dispatch.call_id)
        if claim is None:
            await client.aclose()
            ctx.shutdown(reason="document claim unavailable")
            return
        async with asyncio.timeout(25):
            await ctx.wait_for_participant(identity=claim.identity)
    except (TimeoutError, DocumentError, sqlite3.Error):
        await client.aclose()
        ctx.shutdown(reason="document session unavailable")
        return
    except BaseException:
        await client.aclose()
        raise

    try:
        # El idioma forma parte del claim; por eso la sesión (y su voz TTS) se construye
        # después de reclamar la llamada y no en el entrypoint.
        session = session_factory(claim.language)
    except BaseException:
        await client.aclose()
        raise

    if isinstance(store, LocalDocumentStore):
        local_store = store

        async def retrieve_local(query: str) -> list[EvidenceChunk]:
            try:
                return await local_store.search(ctx.room.name, dispatch.call_id, query)
            except sqlite3.Error as exc:
                raise DocumentError(
                    "library_unavailable", "Biblioteca no disponible.", 503
                ) from exc

        async def overview_local() -> list[EvidenceChunk]:
            try:
                return await local_store.overview(ctx.room.name, dispatch.call_id)
            except sqlite3.Error as exc:
                raise DocumentError(
                    "library_unavailable", "Biblioteca no disponible.", 503
                ) from exc

        async def retrieve_document_local(
            document_id: UUID, query: str, page: int | None
        ) -> list[EvidenceChunk]:
            try:
                return await local_store.search_document(
                    ctx.room.name, dispatch.call_id, document_id, query, page
                )
            except sqlite3.Error as exc:
                raise DocumentError(
                    "library_unavailable", "Biblioteca no disponible.", 503
                ) from exc

        retrieve, overview = retrieve_local, overview_local
        retrieve_document = retrieve_document_local
    else:
        embeddings = (
            OpenAIEmbeddings(config.openai_api_key.get_secret_value(), client)
            if config.openai_api_key
            else None
        )
        retrieve = HybridRetriever(store, embeddings, ctx.room.name, dispatch.call_id).search

        async def overview_supabase() -> list[EvidenceChunk]:
            return await store.overview(ctx.room.name, dispatch.call_id)

        overview = overview_supabase

        async def retrieve_document_supabase(
            document_id: UUID, query: str, page: int | None
        ) -> list[EvidenceChunk]:
            return await store.search_document(
                ctx.room.name, dispatch.call_id, document_id, query, page
            )

        retrieve_document = retrieve_document_supabase

    async def citations(payload: str) -> None:
        await ctx.room.local_participant.send_text(
            payload, destination_identities=[claim.identity], topic=CITATIONS_TOPIC
        )

    async def close_client(_reason: str = "") -> None:
        await client.aclose()

    ctx.add_shutdown_callback(close_client)
    reporter = MetricsReporter(include_content=False)
    reporter.attach(session)
    ctx.add_shutdown_callback(reporter.log_summary)
    agent = DocumentVoiceAgent(claim, retrieve, citations, overview, retrieve_document)
    session.on("conversation_item_added", agent.on_conversation_item)
    log = get_logger("ops_agent.documents")

    def observe_turn(event: object) -> None:
        item = getattr(event, "item", None)
        if getattr(item, "role", None) == "user":
            log.info(
                "document_user_turn_received",
                has_text=bool(getattr(item, "text_content", None)),
            )

    session.on("conversation_item_added", observe_turn)

    voice_failed = False
    error_task: asyncio.Task[None] | None = None

    async def close_failed_audio() -> None:
        try:
            async with asyncio.timeout(2):
                await ctx.room.local_participant.send_text(
                    '{"v":1,"error":"audio_unavailable"}',
                    destination_identities=[claim.identity],
                    topic="documents.errors.v1",
                )
        except (RuntimeError, TimeoutError, OSError):
            pass
        finally:
            session.shutdown(drain=False)
            ctx.shutdown(reason="document audio unavailable")

    def on_session_error(event: object) -> None:
        nonlocal voice_failed, error_task
        error = getattr(event, "error", None)
        log.warning(
            "document_session_error",
            kind=getattr(error, "type", "unknown"),
            recoverable=getattr(error, "recoverable", None),
        )
        if (
            voice_failed
            or getattr(error, "type", None) != "tts_error"
            or getattr(error, "recoverable", True)
        ):
            return
        voice_failed = True
        error_task = asyncio.create_task(close_failed_audio())

    session.on("error", on_session_error)

    async def deadline() -> None:
        await asyncio.sleep(max(0, 240 - (monotonic() - started)))
        session.shutdown(drain=False)
        ctx.shutdown(reason="document call timeout")

    timer = asyncio.create_task(deadline())

    async def stop_timer(_reason: str = "") -> None:
        timer.cancel()

    ctx.add_shutdown_callback(stop_timer)
    await session.start(
        agent,
        room=ctx.room,
        record=False,
        room_options=room_io.RoomOptions(
            participant_identity=claim.identity,
            text_input=False,
            text_output=False,
            close_on_disconnect=True,
            delete_room_on_close=True,
        ),
    )

    # El navegador publica el micrófono justo después de conectar. Si el agente
    # saluda en ese mismo instante, el SFU confirma la suscripción de la pista de
    # audio antes de que el cliente termine de renegociar y el saludo se pierde.
    # Esperamos a que el micrófono del visitante esté suscrito; si no aparece,
    # saludamos igualmente pasados unos segundos.
    subscribe_deadline = asyncio.get_running_loop().time() + 5
    while asyncio.get_running_loop().time() < subscribe_deadline:
        participant = ctx.room.remote_participants.get(claim.identity)
        if participant is not None and any(
            publication.kind == rtc.TrackKind.KIND_AUDIO and publication.subscribed
            for publication in participant.track_publications.values()
        ):
            break
        await asyncio.sleep(0.05)

    await session.say(agent.greeting, add_to_chat_ctx=False)
