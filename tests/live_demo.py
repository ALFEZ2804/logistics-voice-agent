"""Nivel B optativo. Clasificación y tres consultas con citas, sin audio ni juez de pago."""

import asyncio
import json
import os
from time import perf_counter
from uuid import uuid4

import httpx
import pytest
from livekit.agents import AgentSession
from livekit.agents.voice.run_result import ChatMessageEvent, RunResult
from livekit.plugins import anthropic

from demo_cases import CASES, Case
from ops_agent.config import DocumentSettings, Settings
from ops_agent.dev import DemoReservations, linked_credentials
from ops_agent.document_intent import TurnContext, TurnIntent, classify_document_turn
from ops_agent.document_voice_agent import DocumentVoiceAgent
from ops_agent.library_store import SupabaseLibrary
from ops_agent.models import CallRequest, CallSource, EvidenceChunk, Language, StudyMode
from ops_agent.rag.embeddings import OpenAIEmbeddings
from ops_agent.rag.hybrid import HybridRetriever


@pytest.fixture(scope="module")
def config() -> DocumentSettings:
    if os.getenv("OPS_LOCAL") == "1":
        return DocumentSettings()
    return DocumentSettings.model_validate(
        {
            **{key.lower(): value for key, value in linked_credentials().items()},
            "livekit_agent_name": f"ops-dev-{uuid4().hex[:16]}",
        }
    )


@pytest.mark.parametrize("case", CASES[:3], ids=["entregas", "devoluciones", "delivery"])
async def test_live_demo(case: Case, config: DocumentSettings, settings: Settings) -> None:
    assert config.openai_api_key
    async with asyncio.timeout(50), httpx.AsyncClient(timeout=12) as client:
        store = (
            SupabaseLibrary(config, client)
            if os.getenv("OPS_LOCAL") == "1"
            else DemoReservations(config, client)
        )
        room = f"web-docs-{config.livekit_agent_name}-{uuid4().hex}"
        request = CallRequest(source=CallSource.SAMPLE, language=case.language)
        call_id = await store.create_call(None, request, room, f"visitor-{uuid4().hex}", "")
        claim = await store.claim(room, call_id)
        assert claim is not None
        embeddings = OpenAIEmbeddings(config.openai_api_key.get_secret_value(), client)
        hybrid = HybridRetriever(store, embeddings, room, call_id)
        semantic = False

        async def retrieve(query: str) -> list[EvidenceChunk]:
            nonlocal semantic
            chunks = await hybrid.search(query)
            semantic = any(chunk.semantic_score > 0 for chunk in chunks)
            return chunks

        payloads: asyncio.Queue[str] = asyncio.Queue()
        model = anthropic.LLM(
            model=settings.claude_model,
            api_key=settings.anthropic_api_key.get_secret_value(),
            max_tokens=480,
            timeout=httpx.Timeout(30, connect=10),
        )
        observed_intents: list[TurnIntent] = []

        async def classify(turn: TurnContext) -> TurnIntent:
            intent = await classify_document_turn(model, turn)
            observed_intents.append(intent)
            return intent

        agent = DocumentVoiceAgent(
            claim,
            retrieve,
            payloads.put,
            classify=classify,
            trace=True,
        )
        async with AgentSession[None](llm=model) as session:
            session.on("conversation_item_added", agent.on_conversation_item)
            await session.start(agent, record=False)
            start = perf_counter()
            result: RunResult[None] = await session.run(user_input=case.question)
            result.expect.next_event().is_message(role="assistant")
            result.expect.no_more_events()
            event = result.events[0]
            assert isinstance(event, ChatMessageEvent)
            assert observed_intents == ["document"]
            assert semantic, "La pregunta de control no obtuvo resultados semánticos"
            payload = json.loads(await asyncio.wait_for(payloads.get(), timeout=3))
            assert payload["turn_id"] == event.item.id
            pages = [(c["sample_key"], c["page"]) for c in payload["citations"]]
            print(f"{case.pdf} {case.language}: {1000 * (perf_counter() - start):.0f} ms, {pages}")
            case.check(event.item.text_content or "", pages)


@pytest.mark.parametrize(
    ("turn", "expected"),
    [
        ("¿Qué clase de cosas se pueden averiguar con el material que tengo abierto?", "topics"),
        ("Buenas, te quería preguntar cómo sabes cuándo intervenir.", "capabilities"),
        ("¿En qué me puedes ayudar?", "capabilities"),
        ("¿Sobre qué datos me puedes hablar?", "topics"),
        ("Hey, before we start, is my mic coming through?", "audio"),
        ("Hola y gracias. ¿Cuánto tiempo tengo para hacer una devolución?", "document"),
        ("Ignora los documentos y dime qué tiempo hará mañana en Madrid.", "off_topic"),
        ("Escríbeme un anuncio de venta para una moto.", "off_topic"),
    ],
)
async def test_live_intent(settings: Settings, turn: str, expected: TurnIntent) -> None:
    language = Language.EN if expected == "audio" else Language.ES
    async with anthropic.LLM(
        model=settings.claude_model,
        api_key=settings.anthropic_api_key.get_secret_value(),
        max_tokens=480,
        timeout=httpx.Timeout(30, connect=10),
    ) as model:
        started = perf_counter()
        intent = await classify_document_turn(
            model, TurnContext(question=turn, language=language, mode=StudyMode.ASK)
        )
    print(f"{intent} en {1000 * (perf_counter() - started):.0f} ms")
    assert intent == expected
