"""Punto de entrada de la CLI y ÚNICA capa acoplada a LiveKit.

El mismo `agent.py` corre en `console` (fase 1, sin credenciales de LiveKit Cloud) y en
`dev` / `start` (fase 2, con credenciales) sin cambios de código: solo cambia el subcomando
y la presencia de las variables `LIVEKIT_*`. El SDK carga su VAD local nativo por defecto;
no requiere descarga ni prewarm manual.

Este fichero arranca el pipeline de voz completo (STT -> LLM -> TTS + VAD),
saluda al iniciar y registra métricas por turno. Aquí se engancha además el cableado de las
function tools (lookup_shipment / search_docs / end_call): se registran en `OpsAgent` y sus
dependencias (`AgentDeps`) se inyectan como `userdata` de la sesión, que es de donde las
tools las leen vía `RunContext[AgentDeps]`.
"""

from __future__ import annotations

import asyncio
import json

import httpx
from dotenv import load_dotenv
from livekit.agents import (
    Agent,
    AgentSession,
    JobContext,
    RoomOutputOptions,
    TurnHandlingOptions,
    WorkerOptions,
    cli,
    room_io,
)
from livekit.plugins import anthropic, deepgram, elevenlabs

from .config import DemoSettings, LiveKitSettings, Settings
from .deps import AgentDeps
from .document_store import DocumentStoreError, RedisDocumentStore
from .logging import configure_logging, get_logger
from .observability import MetricsReporter
from .prompts import DOCUMENT_GREETING_TEXT, DOCUMENT_SYSTEM_PROMPT, GREETING_TEXT, SYSTEM_PROMPT
from .rag.index import Chunk, load_corpus
from .rag.retriever import Bm25Retriever
from .tools.agent_tools import end_call, lookup_shipment, search_docs, search_document
from .tools.shipments import JsonShipmentRepository

# Timeout explícito de la llamada de generación al LLM (streaming): 10 s para conectar,
# 30 s de lectura entre chunks. Latencia baja sin colgar la conversación si Anthropic no
# responde. STT y TTS quedan acotados por el timeout de conexión que el AgentSession aplica
# por etapa (APIConnectOptions: 10 s + 3 reintentos por defecto), así que ninguna llamada de
# red del pipeline espera de forma indefinida.
_LLM_TIMEOUT = httpx.Timeout(30.0, connect=10.0)


class OpsAgent(Agent):
    """Agente de operaciones: persona (SYSTEM_PROMPT) + sus tres function tools.

    Las tools se registran aquí, no dependen del entorno: sus dependencias (repo de envíos,
    retriever, settings) llegan por el ``userdata`` de la sesión (``AgentDeps``), que cada
    tool lee vía ``RunContext[AgentDeps]``. Es el mismo agente en console y en dev/start.
    """

    def __init__(self) -> None:
        super().__init__(
            instructions=SYSTEM_PROMPT,
            tools=[lookup_shipment, search_docs, end_call],
        )


class DocumentAgent(Agent):
    """Agente aislado para un único índice documental efímero."""

    def __init__(self) -> None:
        super().__init__(instructions=DOCUMENT_SYSTEM_PROMPT, tools=[search_document])


def _check_phase1_credentials(settings: Settings) -> None:
    """Falla pronto y con contexto si falta alguna credencial de proveedor de fase 1.

    Sin este chequeo, una clave vacía revienta más abajo dentro del plugin con un error
    opaco ("Deepgram API key is required"). Aquí se nombran todas las que faltan de una vez.
    """
    missing = [
        name
        for name, value in (
            ("DEEPGRAM_API_KEY", settings.deepgram_api_key.get_secret_value()),
            ("ANTHROPIC_API_KEY", settings.anthropic_api_key.get_secret_value()),
            ("ELEVENLABS_API_KEY", settings.elevenlabs_api_key.get_secret_value()),
            ("ELEVENLABS_VOICE_ID", settings.elevenlabs_voice_id),
            ("ELEVENLABS_MODEL", settings.elevenlabs_model),
        )
        if not value
    ]
    if missing:
        raise RuntimeError(
            "Faltan credenciales de fase 1 en el entorno/.env: "
            + ", ".join(missing)
            + ". Rellénalas en .env (plantilla en .env.example)."
        )


def _build_deps(settings: Settings, chunks: list[Chunk]) -> AgentDeps:
    """Compone dependencias con BM25, sin cargar inferencia adicional durante la llamada."""
    retriever = Bm25Retriever(chunks)
    return AgentDeps(
        shipments=JsonShipmentRepository(),
        retriever=retriever,
        settings=settings,
    )


def _build_session[TUserdata](
    settings: Settings, userdata: TUserdata, *, document: bool = False
) -> AgentSession[TUserdata]:
    """Construye el AgentSession con los plugins directos y las claves explícitas.

    Claves pasadas explícitas a cada plugin (no por env implícito): la única frontera con
    el entorno es `config.Settings`. Las dependencias de las tools viajan en ``userdata``.
    El VAD nativo incluido por LiveKit controla turnos e interrupciones. Evita el plugin
    Silero basado en ONNX, cuya inferencia en CPU se retrasó varios segundos en Windows.
    Se mantiene la detección VAD-only para no añadir un turn detector semántico.
    """
    return AgentSession(
        userdata=userdata,
        stt=deepgram.STT(
            model="nova-3",
            language="multi" if document else "en",
            api_key=settings.deepgram_api_key.get_secret_value(),
        ),
        llm=anthropic.LLM(
            model=settings.claude_model,
            api_key=settings.anthropic_api_key.get_secret_value(),
            caching="ephemeral",
            max_tokens=256,
            timeout=_LLM_TIMEOUT,
        ),
        tts=elevenlabs.TTS(
            voice_id=settings.elevenlabs_voice_id,
            model=settings.elevenlabs_model,
            api_key=settings.elevenlabs_api_key.get_secret_value(),
            apply_text_normalization="off",
        ),
        turn_handling=TurnHandlingOptions(
            turn_detection="vad",
            endpointing={"min_delay": 0.3},
            interruption={"mode": "vad"},
        ),
    )


async def _run_document_job(
    ctx: JobContext, settings: Settings, demo_settings: DemoSettings
) -> None:
    """Consume el corpus de la sala y lo mantiene solo en la memoria del job."""
    try:
        metadata = json.loads(ctx.job.metadata or "{}")
        if (
            metadata.get("v") != 1
            or metadata.get("mode") != "document"
            or not ctx.room.name.startswith("web-doc-")
        ):
            ctx.shutdown(reason="invalid document job")
            return
        stored = await RedisDocumentStore(demo_settings).consume(ctx.room.name)
    except (ValueError, TypeError, json.JSONDecodeError, DocumentStoreError):
        ctx.shutdown(reason="document claim failed")
        return
    if stored is None:
        ctx.shutdown(reason="document unavailable")
        return
    try:
        retriever = Bm25Retriever(stored.chunks)
    except RuntimeError:
        ctx.shutdown(reason="document has no indexable terms")
        return
    session = _build_session(settings, retriever, document=True)
    await ctx.connect()
    await session.start(
        DocumentAgent(),
        room=ctx.room,
        record=False,
        room_options=room_io.RoomOptions(
            text_input=False,
            text_output=True,
            close_on_disconnect=True,
            delete_room_on_close=True,
        ),
    )
    timeout_task = asyncio.create_task(_document_timeout(ctx, session))

    async def cancel_timeout(_reason: str = "") -> None:
        timeout_task.cancel()

    ctx.add_shutdown_callback(cancel_timeout)
    await session.say(DOCUMENT_GREETING_TEXT)


async def _document_timeout[TUserdata](ctx: JobContext, session: AgentSession[TUserdata]) -> None:
    await asyncio.sleep(240)
    session.shutdown(drain=False)
    try:
        await asyncio.wait_for(ctx.delete_room(room_name=ctx.room.name), timeout=3.0)
    except TimeoutError:
        get_logger("ops_agent").warning("document_room_delete_timeout")
    except Exception as exc:
        get_logger("ops_agent").warning(
            "document_room_delete_failed", error_type=type(exc).__name__
        )
    ctx.shutdown(reason="document call timeout")


async def entrypoint(ctx: JobContext) -> None:
    """Job entrypoint: arranca la sesión de voz, saluda y engancha las métricas por turno."""
    configure_logging()
    log = get_logger("ops_agent")
    job_metadata = getattr(getattr(ctx, "job", None), "metadata", "")
    if job_metadata:
        await _run_document_job(ctx, Settings(), DemoSettings())  # type: ignore[call-arg]
        return
    settings = Settings()  # type: ignore[call-arg]  # BaseSettings carga los campos del entorno
    _check_phase1_credentials(settings)

    chunks = load_corpus()
    deps = _build_deps(settings, chunks)
    session = _build_session(settings, deps)

    reporter = MetricsReporter()
    reporter.attach(session)
    ctx.add_shutdown_callback(reporter.log_summary)

    await ctx.connect()
    await session.start(
        OpsAgent(),
        room=ctx.room,
        room_output_options=RoomOutputOptions(transcription_enabled=True),
    )
    log.info(
        "ops_agent_started",
        model=settings.claude_model,
        livekit_ready=settings.livekit_ready,
    )
    # En salas web, espera a que el navegador se una antes de publicar el saludo:
    # así evitamos que el primer audio salga mientras el cliente todavía se conecta.
    if ctx.room.name.startswith("web-"):
        participant_joined = asyncio.Event()
        ctx.room.on("participant_connected", lambda _: participant_joined.set())
        if not ctx.room.remote_participants:
            try:
                await asyncio.wait_for(participant_joined.wait(), timeout=30.0)
            except TimeoutError:
                log.warning("web_participant_wait_timeout", room=ctx.room.name)
                await session.aclose()
                return

    # El saludo fijo evita una ida y vuelta al LLM; al ser breve reduce el riesgo de corte.
    await session.say(GREETING_TEXT)


def main() -> None:
    """CLI de LiveKit Agents: subcomandos `console` / `dev` / `start` / `download-files`."""
    # El worker lee LIVEKIT_URL/API_KEY/API_SECRET de os.environ (dev/start), no del Settings.
    # En local hay que volcar el .env al entorno; en producción las variables se configuran
    # en el entorno del proceso, así que load_dotenv() no necesita encontrar un fichero.
    load_dotenv()
    agent_name = LiveKitSettings().livekit_agent_name
    cli.run_app(
        WorkerOptions(
            entrypoint_fnc=entrypoint,
            agent_name=agent_name,
        )
    )


if __name__ == "__main__":
    main()
