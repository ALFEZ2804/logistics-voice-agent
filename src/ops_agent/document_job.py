"""Vincula la sesión LiveKit a la reserva y al recuperador de documentos."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from functools import partial
from time import monotonic
from typing import Literal
from uuid import UUID

import httpx
import structlog
from livekit import rtc
from livekit.agents import AgentSession, JobContext, UserInputTranscribedEvent, llm, room_io
from livekit.agents.voice.transcription import TranscriptSynchronizer
from pydantic import BaseModel, ConfigDict, ValidationError

from .config import DocumentSettings
from .document_intent import plan_document_turn
from .document_voice_agent import CITATIONS_TOPIC, DocumentVoiceAgent
from .library_store import SupabaseLibrary
from .logging import get_logger
from .models import DocumentError, EvidenceChunk, Language
from .observability import MetricsReporter
from .rag.embeddings import OpenAIEmbeddings
from .rag.hybrid import HybridRetriever


class ActiveScope(BaseModel):
    private: bool
    remaining: float
    titles: list[str]


class Dispatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    v: Literal[2]
    kind: Literal["documents"]
    call_id: UUID


def _build_audio_input(livekit_url: str | None) -> room_io.AudioInputOptions:
    """Activa Krisp BVC en LiveKit Cloud si el extra `voice` está instalado."""
    if not livekit_url or ".livekit.cloud" not in livekit_url:
        return room_io.AudioInputOptions()
    try:
        from livekit.plugins import noise_cancellation
    except ImportError:
        return room_io.AudioInputOptions()
    return room_io.AudioInputOptions(noise_cancellation=noise_cancellation.BVC())


def _attach_transcript_synchronizer(
    session: AgentSession[None],
) -> TranscriptSynchronizer | None:
    """Sincroniza audio y texto al interrumpir sin emitir transcripciones por lk.transcription."""
    audio_output = session.output.audio
    if audio_output is None or session.output.transcription is not None:
        return None
    synchronizer = TranscriptSynchronizer(
        next_in_chain_audio=audio_output,
        next_in_chain_text=None,
    )
    session.output.audio = synchronizer.audio_output
    session.output.transcription = synchronizer.text_output
    return synchronizer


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

    name = config.livekit_agent_name
    trace = (
        config.document_demo_trace
        and name.startswith("ops-dev-")
        and ctx.job.agent_name == name
        and ctx.room.name.startswith(f"web-docs-{name}-")
    )
    structlog.contextvars.bind_contextvars(call_id=str(dispatch.call_id))
    log = get_logger("ops_agent.documents")
    log.info(
        "document_job_received",
        worker=ctx.worker_id,
        agent=ctx.job.agent_name,
        room=ctx.room.name,
        job=ctx.job.id,
    )
    client = httpx.AsyncClient(timeout=httpx.Timeout(12, connect=3))
    store = SupabaseLibrary(config, client)
    started = monotonic()
    try:
        claim = await store.claim(ctx.room.name, dispatch.call_id)
        if claim is None:
            log.warning("document_claim_missing")
            await client.aclose()
            ctx.shutdown(reason="document claim unavailable")
            return
        async with asyncio.timeout(25):
            await ctx.wait_for_participant(identity=claim.identity)
    except (TimeoutError, DocumentError) as exc:
        log.warning("document_session_unavailable", kind=type(exc).__name__)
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
        model = session.llm
        if not isinstance(model, llm.LLM):
            raise RuntimeError("La sesión documental requiere un LLM de texto.")
    except BaseException:
        await client.aclose()
        raise

    embeddings = (
        OpenAIEmbeddings(config.openai_api_key.get_secret_value(), client)
        if config.openai_api_key
        else None
    )
    retrieve = HybridRetriever(store, embeddings, ctx.room.name, dispatch.call_id).search

    async def overview() -> list[EvidenceChunk]:
        return await store.overview(ctx.room.name, dispatch.call_id)

    async def retrieve_document(
        document_id: UUID, query: str, page: int | None
    ) -> list[EvidenceChunk]:
        return await store.search_document(
            ctx.room.name, dispatch.call_id, document_id, query, page
        )

    async def selected(positions: list[int], query: str, page: int | None) -> list[EvidenceChunk]:
        rows = await store.rpc(
            "selected_matches",
            p_id=str(dispatch.call_id),
            p_room=ctx.room.name,
            p_positions=positions,
            p_query=query,
            p_page=page,
        )
        if not isinstance(rows, list):
            raise DocumentError("provider_unavailable", "Invalid retrieval result", 503)
        try:
            return [EvidenceChunk.model_validate(row) for row in rows]
        except ValidationError as exc:
            raise DocumentError("provider_unavailable", "Invalid evidence", 503) from exc

    async def citations(payload: str) -> None:
        await ctx.room.local_participant.send_text(
            payload, destination_identities=[claim.identity], topic=CITATIONS_TOPIC
        )

    async def close_client(_reason: str = "") -> None:
        await client.aclose()

    ctx.add_shutdown_callback(close_client)
    reporter = MetricsReporter(include_content=trace)
    reporter.attach(session)
    ctx.add_shutdown_callback(reporter.log_summary)

    async def read_scope() -> ActiveScope | None:
        async with asyncio.timeout(2):
            result = await store.rpc(
                "active_call_scope", p_id=str(dispatch.call_id), p_room=ctx.room.name
            )
        return ActiveScope.model_validate(result) if result is not None else None

    def terminate() -> None:
        agent.revoke()
        session.shutdown(drain=False)
        ctx.shutdown(reason="document selection ended")

    async def authorize() -> list[str] | None:
        current = await read_scope()
        if current is None:
            terminate()
            return None
        return current.titles

    agent = DocumentVoiceAgent(
        claim,
        retrieve,
        citations,
        overview,
        retrieve_document,
        classify=partial(plan_document_turn, model),
        authorize=authorize,
        transcript=True,
        select_sources=selected,
        trace=trace,
    )
    session.on("conversation_item_added", agent.on_conversation_item)

    def observe_stt(event: UserInputTranscribedEvent) -> None:
        if event.is_final:
            log.info("document_stt_final", transcript=event.transcript)

    if trace:
        session.on("user_input_transcribed", observe_stt)

    def observe_turn(event: object) -> None:
        item = getattr(event, "item", None)
        if getattr(item, "role", None) == "user":
            log.info(
                "document_user_turn_received",
                message_id=getattr(item, "id", None),
                has_text=bool(getattr(item, "text_content", None)),
            )
        elif getattr(item, "role", None) == "assistant":
            log.info(
                "document_speech_finished",
                interrupted=getattr(item, "interrupted", None),
                response=getattr(item, "text_content", None) if trace else None,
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
        limit = started + 240
        while monotonic() < limit:
            before = monotonic()
            try:
                current = await read_scope()
            except (DocumentError, TimeoutError, ValueError):
                log.warning("document_scope_unavailable")
                session.interrupt(force=True)
                await asyncio.sleep(min(1, max(0, limit - monotonic())))
                continue
            if current is None:
                break
            limit = min(limit, before + current.remaining)
            await asyncio.sleep(max(0, min(2 if current.private else 240, limit - monotonic())))
        terminate()

    await session.start(
        agent,
        room=ctx.room,
        record=False,
        room_options=room_io.RoomOptions(
            participant_identity=claim.identity,
            audio_input=_build_audio_input(config.livekit_url),
            text_input=False,
            text_output=False,
            close_on_disconnect=True,
            delete_room_on_close=True,
        ),
    )

    synchronizer = _attach_transcript_synchronizer(session)
    if synchronizer is not None:

        async def close_synchronizer(_reason: str = "") -> None:
            await synchronizer.aclose()

        ctx.add_shutdown_callback(close_synchronizer)

    timer = asyncio.create_task(deadline())

    async def stop_timer(_reason: str = "") -> None:
        timer.cancel()
        await asyncio.gather(timer, return_exceptions=True)

    ctx.add_shutdown_callback(stop_timer)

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

    if timer.done():
        return
    log.info("document_session_ready", language=claim.language, mode=claim.mode)
    await session.say(agent.greeting, add_to_chat_ctx=False)
