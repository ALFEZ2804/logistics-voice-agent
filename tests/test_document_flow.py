from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from pydantic import SecretStr

from ops_agent.config import DemoSettings
from ops_agent.rag.documents import DocumentPage, chunk_document
from ops_agent.rag.index import Chunk
from ops_agent.web.server import app, get_demo_settings, get_store


def test_document_chunks_keep_pages_and_overlap() -> None:
    chunks = chunk_document(
        [DocumentPage(page=1, text="alpha " * 400), DocumentPage(page=2, text="beta")]
    )
    assert chunks
    assert {chunk.page for chunk in chunks} == {1, 2}
    assert all(len(chunk.text) <= 1000 for chunk in chunks)
    assert all("beta" not in chunk.text for chunk in chunks if chunk.page == 1)


class FakeStore:
    ready = True

    async def prepare(self, chunks: list[Chunk], *, scope: str) -> str:
        assert chunks and scope
        return "a" * 64

    async def reserve(self, document_id: str, *, room_name: str, identity: str, scope: str) -> None:
        assert (
            document_id == "a" * 64
            and room_name.startswith("web-doc-")
            and identity.startswith("visitor-")
        )


@pytest_asyncio.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    store = FakeStore()
    settings = DemoSettings(
        _env_file=None,  # type: ignore[call-arg]
        livekit_url="wss://example.livekit.cloud",
        livekit_api_key=SecretStr("key"),
        livekit_api_secret=SecretStr("secret"),
        upstash_redis_rest_url="https://example.upstash.io",
        upstash_redis_rest_token=SecretStr("token"),
    )
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_demo_settings] = lambda: settings
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as value:
        yield value
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_document_and_call_contract(client: httpx.AsyncClient) -> None:
    prepared = await client.post(
        "/api/documents",
        json={"pages": [{"page": 1, "text": "La entrega se realiza en días laborables."}]},
    )
    assert prepared.status_code == 201
    document_id = prepared.json()["document_session_id"]
    call = await client.post("/api/calls", json={"document_session_id": document_id})
    assert call.status_code == 200
    assert call.json()["max_call_seconds"] == 240
    assert "token" in call.json()


@pytest.mark.asyncio
async def test_legacy_token_and_callback_routes_are_closed(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/token")).status_code == 404
    assert (await client.post("/api/callback", json={})).status_code in {404, 405}
