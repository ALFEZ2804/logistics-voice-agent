import asyncio
import json
from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from livekit.agents import Agent, ConversationItemAddedEvent, ModelSettings, llm

from mvp_cases import FACTS, TURNS, fixture_pdf
from ops_agent.document_intent import IntentResult, TurnContext
from ops_agent.document_voice_agent import DocumentVoiceAgent
from ops_agent.models import CallClaim, DocumentError, EvidenceChunk, Language, StudyMode
from ops_agent.pdf_extract import extract_pdf


async def forbidden(query: str) -> list[EvidenceChunk]:
    raise AssertionError("Unexpected global retrieval")


@pytest.mark.asyncio
async def test_degraded_search_distinguishes_empty_from_service_failure() -> None:
    from unittest.mock import AsyncMock

    from ops_agent.library_store import SupabaseLibrary
    from ops_agent.rag.embeddings import EmbeddingError, OpenAIEmbeddings
    from ops_agent.rag.hybrid import HybridRetriever

    store = AsyncMock(spec=SupabaseLibrary)
    embeddings = AsyncMock(spec=OpenAIEmbeddings)
    embeddings.embed.side_effect = EmbeddingError("test")
    retriever = HybridRetriever(store, embeddings, "room", uuid4())
    store.search.return_value = []
    with pytest.raises(DocumentError, match="semántica"):
        await retriever.search("plazo")
    store.search.return_value = [
        EvidenceChunk(id="one", document_id=uuid4(), title="A", page=2, text="15 días")
    ]
    assert (await retriever.search("plazo"))[0].page == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("language", [Language.ES, Language.EN])
async def test_scripted_library_session(
    language: Language, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ejecuta el adaptador y la memoria con proveedor y ranking deterministas."""
    events: asyncio.Queue[str] = asyncio.Queue()
    chunks = []
    for key, (page, _) in FACTS.items():
        source = extract_pdf(fixture_pdf(key)).pages[page - 1]
        chunks.append(
            EvidenceChunk(id=key, document_id=uuid4(), title=key, page=page, text=source.text)
        )
    spanish = language == Language.ES
    expected_pages = [[], [], [], [2, 3, 4], [2, 3, 4], [2], [2], [2, 3], [4], [4], [], []]
    question_index = 0

    async def authorize() -> list[str]:
        return list(FACTS)

    async def overview() -> list[EvidenceChunk]:
        return chunks

    async def plan(turn: TurnContext) -> IntentResult:
        route, es, en = TURNS[question_index]
        assert turn.question == (es if spanish else en)
        if route == "followup":
            assert turn.previous_question == "plazo"
        positions = {5: [1], 6: [1], 7: [1, 2], 8: [3], 11: [3]}.get(question_index, [])
        return IntentResult.model_validate(
            {"intent": route, "sources": positions, "query": "plazo" if route == "compare" else ""}
        )

    async def select(positions: list[int], query: str, page: int | None) -> list[EvidenceChunk]:
        if question_index == 11:
            assert page == 4
            raise DocumentError("provider_unavailable", "temporary", 503)
        return [chunks[i - 1] for i in positions]

    async def retrieve(query: str) -> list[EvidenceChunk]:
        assert question_index == 10
        return []

    async def generate(agent: Agent, ctx: llm.ChatContext, *args: object) -> AsyncIterator[str]:
        last = ctx.items[-1]
        assert isinstance(last, llm.ChatMessage)
        payload = json.loads(last.text_content or "")
        evidence = payload["evidence"]
        if payload["study_step"] == "compare":
            yield json.dumps(
                {"parts": [{"answer": e["text"], "citation_ids": [e["id"]]} for e in evidence]}
            )
        else:
            yield json.dumps(
                {
                    "answer": " ".join(e["text"] for e in evidence),
                    "citation_ids": [e["id"] for e in evidence],
                }
            )

    monkeypatch.setattr(Agent.default, "llm_node", staticmethod(generate))
    agent = DocumentVoiceAgent(
        CallClaim(identity="visitor", mode=StudyMode.ASK, language=language),
        retrieve,
        events.put,
        overview,
        classify=plan,
        authorize=authorize,
        select_sources=select,
    )
    history = llm.ChatContext()
    for question_index, (_, es, en) in enumerate(TURNS):
        history.add_message(role="user", content=es if spanish else en)
        text = "".join([p async for p in agent.llm_node(history, [], ModelSettings())]).strip()
        assert text
        if question_index == 10:
            assert ("No encuentro" if spanish else "can't find") in text
        if question_index == 11:
            assert ("no puedo consultar" if spanish else "can't consult") in text
        item = history.add_message(role="assistant", content=text)
        agent.on_conversation_item(ConversationItemAddedEvent(item=item))
        event = json.loads(await asyncio.wait_for(events.get(), 2))
        assert [c["page"] for c in event["citations"]] == expected_pages[question_index]


async def ask(agent: DocumentVoiceAgent, text: str) -> str:
    chat = llm.ChatContext()
    chat.add_message(role="user", content=text)
    return "".join([p async for p in agent.llm_node(chat, [], ModelSettings())])


@pytest.mark.asyncio
@pytest.mark.parametrize("language", [Language.ES, Language.EN])
async def test_social_reply_and_transcript(language: Language) -> None:
    messages: asyncio.Queue[str] = asyncio.Queue()
    reply = "Te oigo, seguimos." if language == Language.ES else "I hear you, let's continue."

    async def plan(turn: TurnContext) -> IntentResult:
        return IntentResult(intent="audio", reply=reply)

    agent = DocumentVoiceAgent(
        CallClaim(identity="visitor", mode=StudyMode.ASK, language=language),
        forbidden,
        messages.put,
        classify=plan,
        transcript=True,
    )
    question = "¿Me oyes?" if language == Language.ES else "Can you hear me?"
    agent.on_conversation_item(
        ConversationItemAddedEvent(item=llm.ChatMessage(role="user", content=[question]))
    )
    assert await ask(agent, question) == reply
    agent.on_conversation_item(
        ConversationItemAddedEvent(item=llm.ChatMessage(role="assistant", content=[reply]))
    )
    async with asyncio.timeout(2):
        events = [json.loads(await messages.get()) for _ in range(2)]
    assert [(e["sequence"], e["text"], e["citations"]) for e in events] == [
        (1, question, []),
        (2, reply, []),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["missing", "complete", "failed", "uncited", "swapped"])
async def test_comparison_and_revocation(case: str, monkeypatch: pytest.MonkeyPatch) -> None:
    messages: asyncio.Queue[str] = asyncio.Queue()
    active = True
    answer = "«A», 15 días naturales. «B», 10 días hábiles."

    async def authorize() -> list[str] | None:
        return ["A", "B"] if active else None

    async def plan(turn: TurnContext) -> IntentResult:
        assert active
        return IntentResult(intent="compare", query="plazo", sources=[1, 2])

    async def selected(positions: list[int], query: str, page: int | None) -> list[EvidenceChunk]:
        assert positions == [1, 2] and query == "plazo"
        if case == "failed":
            raise DocumentError("unavailable", "unavailable", 503)
        docs = [
            EvidenceChunk(id="a", document_id=uuid4(), title="A", page=2, text="15 días naturales"),
            EvidenceChunk(id="b", document_id=uuid4(), title="B", page=3, text="10 días hábiles"),
        ]
        return docs[:1] if case == "missing" else docs

    async def generate(*args: object) -> AsyncIterator[str]:
        assert case in {"complete", "uncited", "swapped"}
        parts = [
            {"answer": "15 días naturales.", "citation_ids": ["E1"]},
            {"answer": "10 días hábiles.", "citation_ids": ["E2"]},
        ]
        if case == "swapped":
            parts[0]["answer"], parts[1]["answer"] = parts[1]["answer"], parts[0]["answer"]
        if case == "uncited":
            parts.pop()
        yield json.dumps({"parts": parts})

    monkeypatch.setattr(Agent.default, "llm_node", staticmethod(generate))
    agent = DocumentVoiceAgent(
        CallClaim(identity="visitor", mode=StudyMode.ASK, language=Language.ES),
        forbidden,
        messages.put,
        classify=plan,
        authorize=authorize,
        select_sources=selected,
    )
    result = await ask(agent, "Compara A y B")
    if case == "complete":
        assert result == answer
        agent.on_conversation_item(
            ConversationItemAddedEvent(item=llm.ChatMessage(role="assistant", content=[result]))
        )
        payload = json.loads(await asyncio.wait_for(messages.get(), 2))
        assert [x["page"] for x in payload["citations"]] == [2, 3]
        active = False
        assert await ask(agent, "Repite") == ""
    else:
        assert {
            "failed": "no puedo consultar",
            "missing": "evidencia en B",
            "uncited": "verificar",
            "swapped": "verificar",
        }[case] in result
