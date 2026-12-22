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
import os
import sys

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
)
from livekit.agents.types import NOT_GIVEN
from livekit.plugins import anthropic, deepgram, elevenlabs

from .config import DEFAULT_LIVEKIT_AGENT_NAME, LiveKitSettings, Settings
from .deps import AgentDeps
from .document_job import run_document_job
from .logging import configure_logging, get_logger
from .models import Language
from .observability import MetricsReporter
from .prompts import GREETING_TEXT, SYSTEM_PROMPT
from .rag.index import Chunk, load_corpus
from .rag.retriever import Bm25Retriever
from .tools.agent_tools import end_call, lookup_shipment, search_docs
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


# Perfil vocal estable para evitar saltos de timbre/prosodia entre frases en streaming.
_VOICE_SETTINGS = elevenlabs.VoiceSettings(
    stability=0.70,
    similarity_boost=0.80,
    style=0.0,
    use_speaker_boost=True,
)


def _build_session[TUserdata](
    settings: Settings,
    userdata: TUserdata,
    *,
    document: bool = False,
    language: Language | None = None,
) -> AgentSession[TUserdata]:
    """Construye el AgentSession con los plugins directos y las claves explícitas.

    Claves pasadas explícitas a cada plugin (no por env implícito): la única frontera con
    el entorno es `config.Settings`. Las dependencias de las tools viajan en ``userdata``.
    El VAD nativo incluido por LiveKit controla turnos e interrupciones. Evita el plugin
    Silero basado en ONNX, cuya inferencia en CPU se retrasó varios segundos en Windows.
    Se mantiene la detección VAD-only para no añadir un turn detector semántico.

    En llamadas documentales la voz se elige por idioma: una voz española para español y
    la voz configurada para inglés. Así el modo español no suena a inglés leyendo español.
    """
    voice = settings.voice_for(language if document else None)
    normalize_es = document and language == Language.ES
    return AgentSession(
        userdata=userdata,
        stt=deepgram.STT(
            model="nova-3",
            # Idioma forzado por la llamada, como en la configuración auditada que
            # completaba varios turnos por sesión: detect_language=True lo rechaza
            # el plugin en streaming y "multi" dejaba de finalizar turnos tras el
            # primero (ambos verificados en logs de producción). La UI elige el idioma.
            language=voice.stt_language,
            api_key=settings.deepgram_api_key.get_secret_value(),
        ),
        llm=anthropic.LLM(
            model=settings.claude_model,
            api_key=settings.anthropic_api_key.get_secret_value(),
            caching=NOT_GIVEN if document else "ephemeral",
            max_tokens=480 if document else 256,
            timeout=_LLM_TIMEOUT,
        ),
        tts=elevenlabs.TTS(
            voice_id=voice.voice_id,
            model=voice.model,
            encoding="pcm_24000",
            voice_settings=_VOICE_SETTINGS,
            language=voice.tts_language or NOT_GIVEN,
            api_key=settings.elevenlabs_api_key.get_secret_value(),
            # auto_mode=True sintetiza por frase completa sin cortes arbitrarios por longitud
            # de caracteres (chunk_length_schedule introducía silencios internos de 0.5-1.1 s
            # cuando DocumentVoiceAgent emite frases validadas de forma escalonada).
            auto_mode=True,
            apply_text_normalization="on" if normalize_es else "off",
            # Las citas se asocian al texto original, no a las cifras verbalizadas.
            preferred_alignment="original" if normalize_es else NOT_GIVEN,
            enable_logging=not document,
        ),
        turn_handling=TurnHandlingOptions(
            turn_detection="vad",
            # 0.65 s evita cortar preguntas de varios incisos en pausas breves al respirar.
            endpointing={"min_delay": 0.65},
            # Exigir >= 2 palabras y 0.75 s evita que el eco residual de altavoces o un ruido
            # breve pause el audio (sin resume_false_interruption no hay microcortes de 1 s).
            interruption={
                "mode": "vad",
                "min_duration": 0.75,
                "min_words": 2,
                "false_interruption_timeout": None,
                "resume_false_interruption": False,
            },
            preemptive_generation={"enabled": not document},
        ),
    )


async def entrypoint(ctx: JobContext) -> None:
    """Job entrypoint: arranca la sesión de voz, saluda y engancha las métricas por turno."""
    configure_logging()
    log = get_logger("ops_agent")
    job_metadata = getattr(getattr(ctx, "job", None), "metadata", "")
    settings = Settings()  # type: ignore[call-arg]  # BaseSettings carga los campos del entorno
    _check_phase1_credentials(settings)
    if (
        job_metadata
        or ctx.room.name.startswith("web-doc-")
        or ctx.room.name.startswith("web-docs-")
    ):
        configure_logging(json_logs=True, level=settings.log_level, documents=True)
        await run_document_job(
            ctx,
            lambda language: _build_session(settings, None, document=True, language=language),
        )
        return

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
    if os.getenv("OPS_LOCAL") == "1":
        from .config import DocumentSettings

        DocumentSettings()
    else:
        load_dotenv()
    settings = LiveKitSettings()
    options = WorkerOptions(entrypoint_fnc=entrypoint, agent_name=settings.livekit_agent_name)
    if "dev" in sys.argv:
        if (
            settings.livekit_agent_name.strip() == DEFAULT_LIVEKIT_AGENT_NAME
            or os.environ.get("LIVEKIT_AGENT_NAME_OVERRIDE")
        ):
            raise SystemExit(
                "Dispatch reservado al hosting. Usa python -m ops_agent.dev "
                "o configura un LIVEKIT_AGENT_NAME exclusivo de desarrollo."
            )
        # En `dev` el pool arranca con 0 procesos calientes: el primer job paga el arranque
        # completo y en una máquina cargada supera el timeout del navegador. En `start`
        # (producción) se mantiene el valor por defecto del SDK.
        options.num_idle_processes = 1
    cli.run_app(options)


if __name__ == "__main__":
    main()
