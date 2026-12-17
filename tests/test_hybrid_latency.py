import asyncio
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from ops_agent.library_store import SupabaseLibrary
from ops_agent.rag import hybrid
from ops_agent.rag.embeddings import EmbeddingError, OpenAIEmbeddings


@pytest.mark.asyncio
async def test_fast_query_never_duplicates() -> None:
    provider = AsyncMock(spec=OpenAIEmbeddings)
    provider.embed.return_value = [[0.5]]
    store = AsyncMock(spec=SupabaseLibrary)
    store.search.return_value = []
    await hybrid.HybridRetriever(store, provider, "room", uuid4()).search("fast")
    provider.embed.assert_awaited_once()


@pytest.mark.asyncio
async def test_timeout_keeps_lexical_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hybrid, "_HEDGE_DELAY", 0)
    monkeypatch.setattr(hybrid, "_EMBED_TIMEOUT", 0.05)
    provider = AsyncMock(spec=OpenAIEmbeddings)
    store = AsyncMock(spec=SupabaseLibrary)
    store.search.return_value = [object()]
    call = uuid4()

    async def stalled(texts: list[str], *, request_timeout: float) -> list[list[float]]:
        await asyncio.sleep(10)
        raise AssertionError

    provider.embed.side_effect = stalled
    async with asyncio.timeout(1):
        await hybrid.HybridRetriever(store, provider, "room", call).search("slow")
    store.search.assert_awaited_once_with("room", call, "slow", None)
    assert provider.embed.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_first", [False, True])
async def test_slow_query_uses_first_success_once_per_call(
    monkeypatch: pytest.MonkeyPatch, fail_first: bool
) -> None:
    monkeypatch.setattr(hybrid, "_HEDGE_DELAY", 0)
    provider = AsyncMock(spec=OpenAIEmbeddings)
    store = AsyncMock(spec=SupabaseLibrary)
    store.search.return_value = []
    call = uuid4()
    retriever = hybrid.HybridRetriever(store, provider, "room", call)
    released = asyncio.Event()
    stopped = asyncio.Event()

    async def embed(texts: list[str], *, request_timeout: float) -> list[list[float]]:
        assert texts == ["same query"]
        if provider.embed.await_count == 1:
            try:
                await released.wait()
                if fail_first:
                    raise EmbeddingError("first")
                await asyncio.Event().wait()
            finally:
                stopped.set()
        released.set()
        if fail_first:
            await stopped.wait()
        return [[0.5]]

    provider.embed.side_effect = embed
    async with asyncio.timeout(1):
        await retriever.search("same query")
    assert stopped.is_set()
    store.search.assert_awaited_once_with("room", call, "same query", [0.5])
    await retriever.search("same query")
    assert provider.embed.await_count == 3


@pytest.mark.asyncio
async def test_interruption_stops_both_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hybrid, "_HEDGE_DELAY", 0)
    provider = AsyncMock(spec=OpenAIEmbeddings)
    store = AsyncMock(spec=SupabaseLibrary)
    started = asyncio.Event()
    stopped = []

    async def embed(texts: list[str], *, request_timeout: float) -> list[list[float]]:
        if provider.embed.await_count == 2:
            started.set()
        try:
            await asyncio.Event().wait()
            raise AssertionError
        finally:
            stopped.append(True)

    provider.embed.side_effect = embed
    retriever = hybrid.HybridRetriever(store, provider, "room", uuid4())
    task = asyncio.create_task(retriever.search("question"))
    await asyncio.wait_for(started.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(stopped) == 2
    store.search.assert_not_awaited()
