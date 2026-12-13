from __future__ import annotations

import json
from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import pytest
from livekit.agents import Agent, ConversationItemAddedEvent, ModelSettings, llm

from document_test_routes import intents
from ops_agent.document_intent import TurnIntent
from ops_agent.document_queries import select_catalog
from ops_agent.document_voice_agent import DocumentVoiceAgent
from ops_agent.models import CallClaim, DocumentError, EvidenceChunk, Language, StudyMode


def _library() -> list[EvidenceChunk]:
    return [
        EvidenceChunk(
            id="g",
            document_id=uuid4(),
            title="Gastos de viaje",
            page=2,
            text="El reembolso de gastos de viaje se solicita en diez días.",
        ),
        EvidenceChunk(
            id="d",
            document_id=uuid4(),
            title="Devoluciones",
            page=4,
            text="El plazo para devoluciones de pedidos es de quince días.",
        ),
    ]


@pytest.mark.parametrize(
    ("language", "question", "intent", "expected", "route"),
    [
        (
            "es",
            "¿Qué documentos tienes disponibles?",
            "inventory",
            {"Gastos de viaje", "Devoluciones"},
            None,
        ),
        (
            "es",
            "¿Sobre qué datos me puedes hablar?",
            "topics",
            {"Gastos de viaje", "Devoluciones"},
            "topics",
        ),
        (
            "es",
            "Dime de qué van los documentos que he subido",
            "overview",
            {"Gastos de viaje", "Devoluciones"},
            "overview",
        ),
        (
            "es",
            "Hazme un resumen de todos los documentos",
            "overview",
            {"Gastos de viaje", "Devoluciones"},
            "overview",
        ),
        (
            "es",
            "Resume el documento llamado Gastos de viaje",
            "overview",
            {"Gastos de viaje"},
            "overview",
        ),
        (
            "es",
            "Dime de qué va el archivo que acabo de subir",
            "recent",
            {"Gastos de viaje"},
            "recent",
        ),
        ("es", "Resume el documento llamado Horarios", "overview", set(), None),
        (
            "en",
            "What documents do you have available?",
            "inventory",
            {"Gastos de viaje", "Devoluciones"},
            None,
        ),
        (
            "en",
            "Summarize the document called Devoluciones",
            "overview",
            {"Devoluciones"},
            "overview",
        ),
    ],
)
async def test_catalog_questions_follow_authorized_scope(
    monkeypatch: pytest.MonkeyPatch,
    language: str,
    question: str,
    intent: TurnIntent,
    expected: set[str],
    route: str | None,
) -> None:
    called = False

    async def overview() -> list[EvidenceChunk]:
        return _library()

    async def retrieve(query: str) -> list[EvidenceChunk]:
        raise AssertionError("El catálogo no necesita consulta por similitud.")

    async def send(payload: str) -> None:
        return None

    async def generate(
        agent: Agent,
        context: llm.ChatContext,
        tools: list[llm.Tool],
        settings: ModelSettings,
    ) -> AsyncIterator[str]:
        nonlocal called
        called = True
        assert route is not None
        message = context.items[-1]
        assert isinstance(message, llm.ChatMessage)
        input_data = json.loads(message.text_content or "")
        evidence = input_data["evidence"]
        assert input_data["study_step"] == route
        assert {item["title"] for item in evidence} == expected
        instructions = agent.instructions
        assert isinstance(instructions, str)
        assert f"Idioma seleccionado: {language}" in instructions
        answer = ", ".join(sorted(expected))
        if route == "topics":
            assert "reembolso" in evidence[0]["text"] and "plazo" in evidence[1]["text"]
            answer = "Gastos de viaje explica reembolsos y Devoluciones explica plazos."
        yield json.dumps(
            {
                "answer": answer,
                "citation_ids": [item["id"] for item in evidence],
            }
        )

    monkeypatch.setattr(Agent.default, "llm_node", staticmethod(generate))
    agent = DocumentVoiceAgent(
        CallClaim(identity="visitor", mode=StudyMode.ASK, language=Language(language)),
        retrieve,
        send,
        overview,
        classify=intents(intent),
    )
    context = llm.ChatContext()
    context.add_message(role="user", content=question)
    spoken = "".join([text async for text in agent.llm_node(context, [], ModelSettings())])
    assert called == (route is not None)
    assert {title for title in ("Gastos de viaje", "Devoluciones") if title in spoken} == expected
    if question == "¿Sobre qué datos me puedes hablar?":
        assert "reembolsos" in spoken and "plazos" in spoken


def test_available_topics_does_not_match_generic_words_as_file_titles() -> None:
    first, second = _library()
    excerpts = [first.model_copy(update={"title": "Datos"}), second]
    question = "¿Sobre qué datos me puedes hablar?"
    assert select_catalog(question, "topics", excerpts).excerpts == excerpts


async def test_followup_comparison_and_insufficient_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries: list[str] = []
    model_calls = 0

    async def retrieve(query: str) -> list[EvidenceChunk]:
        queries.append(query)
        if "refrigerados" in query:
            return []
        return _library() if "devoluciones" in query else _library()[:1]

    async def send(payload: str) -> None:
        return None

    async def generate(
        agent: Agent,
        context: llm.ChatContext,
        tools: list[llm.Tool],
        settings: ModelSettings,
    ) -> AsyncIterator[str]:
        nonlocal model_calls
        model_calls += 1
        message = context.items[-1]
        assert isinstance(message, llm.ChatMessage)
        evidence = json.loads(message.text_content or "")["evidence"]
        answer = (
            "Diez días para gastos y quince días para devoluciones."
            if len(evidence) == 2
            else "Diez días."
        )
        payload = {"answer": answer, "citation_ids": [item["id"] for item in evidence]}
        yield json.dumps(payload) + "\n"

    monkeypatch.setattr(Agent.default, "llm_node", staticmethod(generate))
    agent = DocumentVoiceAgent(
        CallClaim(identity="visitor", mode=StudyMode.ASK, language=Language.ES),
        retrieve,
        send,
        classify=intents("document", "followup", "document"),
    )
    context = llm.ChatContext()

    async def turn(question: str) -> str:
        context.add_message(role="user", content=question)
        answer = "".join([text async for text in agent.llm_node(context, [], ModelSettings())])
        context.add_message(role="assistant", content=answer)
        message = context.items[-1]
        assert isinstance(message, llm.ChatMessage)
        agent.on_conversation_item(ConversationItemAddedEvent(item=message))
        return answer.strip()

    assert await turn("¿Qué plazo tengo para reembolsar gastos?") == "Diez días."
    assert "quince días" in await turn("¿Y para las devoluciones?")
    assert "reembolsar gastos" in queries[1] and "devoluciones" in queries[1]
    answer = await turn("¿Qué temperaturas se usan en envíos refrigerados internacionales?")
    assert "No encuentro" in answer and model_calls == 2


async def test_recent_detail_ignores_another_document_and_does_not_fall_back_to_a_summary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    latest, other = _library()

    async def overview() -> list[EvidenceChunk]:
        return [latest, other]

    async def retrieve(query: str) -> list[EvidenceChunk]:
        return [other]

    async def retrieve_document(
        document_id: UUID, query: str, page: int | None
    ) -> list[EvidenceChunk]:
        assert document_id == latest.document_id and page is None
        return [latest]

    async def send(payload: str) -> None:
        return None

    async def generate(
        agent: Agent,
        context: llm.ChatContext,
        tools: list[llm.Tool],
        settings: ModelSettings,
    ) -> AsyncIterator[str]:
        message = context.items[-1]
        assert isinstance(message, llm.ChatMessage)
        payload = json.loads(message.text_content or "")
        assert payload["study_step"] == "recent_detail"
        assert [item["title"] for item in payload["evidence"]] == [latest.title]
        yield '{"answer":"No aparece la contraseña.","citation_ids":[]}'

    monkeypatch.setattr(Agent.default, "llm_node", staticmethod(generate))
    agent = DocumentVoiceAgent(
        CallClaim(identity="visitor", mode=StudyMode.ASK, language=Language.ES),
        retrieve,
        send,
        overview,
        retrieve_document,
        classify=intents("recent_detail"),
    )
    context = llm.ChatContext()
    context.add_message(
        role="user", content="¿Qué contraseña hay en el archivo que acabo de subir?"
    )
    assert [text async for text in agent.llm_node(context, [], ModelSettings())] == [
        "No encuentro esa información en los documentos seleccionados."
    ]


async def test_catalog_outage_is_distinct_from_empty_library() -> None:
    async def overview() -> list[EvidenceChunk]:
        raise DocumentError("library_unavailable", "Unavailable", 503)

    async def retrieve(query: str) -> list[EvidenceChunk]:
        return []

    async def send(payload: str) -> None:
        return None

    agent = DocumentVoiceAgent(
        CallClaim(identity="visitor", mode=StudyMode.ASK, language=Language.ES),
        retrieve,
        send,
        overview,
        classify=intents("inventory"),
    )
    context = llm.ChatContext()
    context.add_message(role="user", content="¿Qué documentos tienes disponibles?")
    assert [text async for text in agent.llm_node(context, [], ModelSettings())] == [
        "Ahora mismo no puedo consultar los documentos. Puedes volver a intentarlo."
    ]


def test_named_title_and_all_documents_do_not_overlap() -> None:
    items = _library()
    items[0] = items[0].model_copy(update={"title": "Gastos"})
    items[1] = items[1].model_copy(update={"title": "Política de gastos"})
    selected = select_catalog("Resume el documento llamado Política de gastos", "overview", items)
    assert [item.title for item in selected.excerpts] == ["Política de gastos"]

    items[0] = items[0].model_copy(update={"title": "Documentos"})
    selected = select_catalog("Resume todos los documentos", "overview", items)
    assert len(selected.excerpts) == 2
