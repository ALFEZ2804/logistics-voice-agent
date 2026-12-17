from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from unittest.mock import Mock

import pytest
from livekit.agents import APIConnectOptions, llm
from pydantic import ValidationError

from ops_agent import document_intent
from ops_agent.document_intent import TurnContext, classify_document_turn
from ops_agent.models import Language, StudyMode

_TURN = TurnContext(
    question="¿Al cabo de cuánto tiempo?",
    language=Language.ES,
    mode=StudyMode.ASK,
    previous_question="¿Se puede pedir una devolución?",
)


@pytest.mark.parametrize(
    ("parts", "expected"),
    [
        (('{"intent":"', 'followup"}'), "followup"),
        (('```json\n{"intent":"topics"}\n', "```"), "topics"),
        (('```json\n{"intent":"topics"}\n``` fuera del bloque',), None),
        (('{"intent":"invent"}',), None),
        (('{"intent":"ack","answer":"Hecho"}',), None),
        (("Saluda a la persona",), None),
    ],
)
async def test_router_only_consumes_a_valid_intent(
    parts: tuple[str, ...],
    expected: str | None,
) -> None:
    @asynccontextmanager
    async def chat(
        *,
        chat_ctx: llm.ChatContext,
        tools: list[object],
        conn_options: APIConnectOptions,
    ) -> AsyncIterator[AsyncIterator[llm.ChatChunk]]:
        system, user = chat_ctx.items
        assert isinstance(system, llm.ChatMessage) and system.role == "system"
        assert isinstance(user, llm.ChatMessage) and user.role == "user"
        assert json.loads(user.text_content or "")["previous_question"] == _TURN.previous_question
        assert json.loads(user.text_content or "")["query_languages"] == ["Spanish", "English"]
        assert not tools and conn_options.max_retry == 0

        async def chunks() -> AsyncIterator[llm.ChatChunk]:
            for content in parts:
                yield llm.ChatChunk(id="chunk", delta=llm.ChoiceDelta(content=content))

        yield chunks()

    model = Mock(spec=llm.LLM)
    model.chat.side_effect = chat
    if expected is None:
        with pytest.raises(ValidationError):
            await classify_document_turn(model, _TURN)
    else:
        assert await classify_document_turn(model, _TURN) == expected


async def test_invalid_plan_retries_once_without_replaying_bad_output() -> None:
    responses = iter(['{"intent":"bad-output"}', '{"intent":"document","query":"fotos photos"}'])

    @asynccontextmanager
    async def chat(
        *, chat_ctx: llm.ChatContext, **kwargs: object
    ) -> AsyncIterator[AsyncIterator[llm.ChatChunk]]:
        assert "bad-output" not in str(chat_ctx.items)

        async def chunks() -> AsyncIterator[llm.ChatChunk]:
            yield llm.ChatChunk(
                id="mock", delta=llm.ChoiceDelta(role="assistant", content=next(responses))
            )

        yield chunks()

    model = Mock(spec=llm.LLM)
    model.chat.side_effect = chat
    assert await classify_document_turn(model, _TURN) == "document"
    assert model.chat.call_count == 2


async def test_router_closes_stream_on_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(document_intent, "_TIMEOUT", 0.02)
    released = asyncio.Event()

    @asynccontextmanager
    async def chat(**kwargs: object) -> AsyncIterator[AsyncIterator[llm.ChatChunk]]:
        async def chunks() -> AsyncIterator[llm.ChatChunk]:
            await asyncio.Event().wait()
            yield llm.ChatChunk(id="unused")

        try:
            yield chunks()
        finally:
            released.set()

    model = Mock(spec=llm.LLM)
    model.chat.side_effect = chat
    with pytest.raises(TimeoutError):
        await classify_document_turn(model, _TURN)
    assert released.is_set()
