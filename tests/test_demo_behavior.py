from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from livekit.agents import Agent, ConversationItemAddedEvent, ModelSettings, llm
from pypdf import PdfReader

from demo_cases import CASES, DELIVERIES, Case
from document_test_routes import intents
from ops_agent.document_voice_agent import DocumentVoiceAgent
from ops_agent.models import CallClaim, EvidenceChunk, Language, StudyMode
from ops_agent.sample_corpus import EXAMPLES, SAMPLE_TITLES


def page(pdf: str) -> EvidenceChunk:
    return EvidenceChunk(
        id="source",
        document_id=uuid4(),
        title=SAMPLE_TITLES[pdf],
        sample_key=pdf,
        page=2,
        text=PdfReader(EXAMPLES / pdf).pages[1].extract_text(),
    )


async def turn(agent: DocumentVoiceAgent, question: str) -> str:
    context = llm.ChatContext()
    context.add_message(role="user", content=question)
    reply = "".join([s async for s in agent.llm_node(context, [], ModelSettings())]).strip()
    item = llm.ChatMessage(role="assistant", content=[reply])
    agent.on_conversation_item(ConversationItemAddedEvent(item=item))
    await asyncio.sleep(0)
    return reply


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.question)
async def test_demo_fact_and_repeat(monkeypatch: pytest.MonkeyPatch, case: Case) -> None:
    source = page(case.pdf)
    calls: list[str] = []
    citations: list[list[tuple[str, int]]] = []

    async def retrieve(query: str) -> list[EvidenceChunk]:
        calls.append(query)
        return [source]

    async def send(payload: str) -> None:
        citations.append([(c["sample_key"], c["page"]) for c in json.loads(payload)["citations"]])

    async def generate(*args: object) -> AsyncIterator[str]:
        line = json.dumps({"answer": case.scripted, "citation_ids": ["E1"]})
        yield f"```json\n{line}\n```" if case.language == Language.ES else line

    monkeypatch.setattr(Agent.default, "llm_node", staticmethod(generate))
    agent = DocumentVoiceAgent(
        CallClaim(identity="demo", mode=StudyMode.ASK, language=case.language),
        retrieve,
        send,
        classify=intents("document", "repeat"),
    )
    answer = await turn(agent, case.question)
    case.check(answer, citations[0])
    repeat = "¿Puedes repetirlo?" if case.language == Language.ES else "Could you repeat that?"
    assert await turn(agent, repeat) == answer
    assert calls == [case.question]
    assert citations == [[(case.pdf, 2)]] * 2


@pytest.mark.parametrize("evidence", [False, True])
async def test_unknown_fact_abstains(monkeypatch: pytest.MonkeyPatch, evidence: bool) -> None:
    async def retrieve(query: str) -> list[EvidenceChunk]:
        return [page(DELIVERIES)] if evidence else []

    async def generate(*args: object) -> AsyncIterator[str]:
        assert evidence
        yield '{"answer":"No encuentro el precio.","citation_ids":[]}\n'

    sent: list[str] = []

    async def send(payload: str) -> None:
        sent.append(payload)

    monkeypatch.setattr(Agent.default, "llm_node", staticmethod(generate))
    agent = DocumentVoiceAgent(
        CallClaim(identity="demo", mode=StudyMode.ASK, language=Language.ES),
        retrieve,
        send,
        classify=intents("document"),
    )
    answer = await turn(agent, "¿Cuánto cuesta entregar un piano en Tokio?")
    assert answer.startswith("No encuentro")
    assert json.loads(sent[0])["citations"] == []


@pytest.mark.parametrize(
    "mode,steps", [(StudyMode.TUTOR, ["hint", "solution"]), (StudyMode.EXAM, ["question", "grade"])]
)
async def test_study_steps(
    monkeypatch: pytest.MonkeyPatch, mode: StudyMode, steps: list[str]
) -> None:
    seen: list[str] = []

    async def retrieve(query: str) -> list[EvidenceChunk]:
        return [page(DELIVERIES)]

    async def generate(agent: Agent, ctx: llm.ChatContext, *args: object) -> AsyncIterator[str]:
        item = ctx.items[-1]
        assert isinstance(item, llm.ChatMessage)
        seen.append(json.loads(item.text_content or "")["study_step"])
        text = "¿Qué ocurre si falla el primer intento?" if len(seen) == 1 else "Hay dos intentos."
        yield json.dumps({"answer": text, "citation_ids": ["E1"]})

    async def send(payload: str) -> None:
        assert json.loads(payload)["citations"][0]["page"] == 2

    monkeypatch.setattr(Agent.default, "llm_node", staticmethod(generate))
    agent = DocumentVoiceAgent(
        CallClaim(identity="demo", mode=mode, language=Language.ES),
        retrieve,
        send,
        classify=intents("document", "solution" if mode == StudyMode.TUTOR else "document"),
    )
    assert "?" in await turn(agent, "Intentos de entrega")
    followup = "Dime la solución" if mode == StudyMode.TUTOR else "Hay otro intento"
    assert "dos intentos" in await turn(agent, followup)
    assert seen == steps


async def test_ambiguous_repeat_needs_previous_answer() -> None:
    async def retrieve(query: str) -> list[EvidenceChunk]:
        raise AssertionError("Sin antecedente no hay consulta que repetir")

    async def send(payload: str) -> None:
        assert json.loads(payload)["citations"] == []

    agent = DocumentVoiceAgent(
        CallClaim(identity="demo", mode=StudyMode.ASK, language=Language.ES),
        retrieve,
        send,
        classify=intents("repeat"),
    )
    assert "Aún no tengo" in await turn(agent, "¿Puedes repetirlo?")


def test_score_rejects_false_abstention_and_wrong_page() -> None:
    case = CASES[0]
    with pytest.raises(AssertionError):
        case.check("No encuentro ese dato.", [(case.pdf, 2)])
    with pytest.raises(AssertionError):
        case.check(case.scripted, [(case.pdf, 1)])
