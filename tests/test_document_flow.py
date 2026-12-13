from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio

from ops_agent.config import DocumentSettings
from ops_agent.rag.documents import DocumentPage, chunk_document
from ops_agent.web.server import app, get_document_settings


@pytest.mark.asyncio
async def test_complete_only_enqueues_even_with_embeddings_key(client: httpx.AsyncClient) -> None:
    from unittest.mock import AsyncMock
    from uuid import uuid4

    from pydantic import SecretStr

    from ops_agent.library_store import SupabaseLibrary
    from ops_agent.web.server import get_backend

    owner = uuid4()
    document = uuid4()
    store = AsyncMock(spec=SupabaseLibrary)
    store.authenticate.return_value = owner
    store.complete.return_value = {"id": str(document), "status": "queued"}
    app.dependency_overrides[get_backend] = lambda: store
    app.dependency_overrides[get_document_settings] = lambda: DocumentSettings(
        _env_file=None,  # type: ignore[call-arg]
        document_uploads_enabled=True,
        openai_api_key=SecretStr("test-key"),
    )
    response = await client.post(f"/api/documents/{document}/complete")
    assert response.status_code == 202
    assert response.json()["status"] == "queued"
    store.complete.assert_awaited_once_with(owner, document, uploads_enabled=True)
    store.rpc.assert_not_awaited()


def test_document_chunks_keep_pages_and_overlap() -> None:
    chunks = chunk_document(
        [DocumentPage(page=1, text="alpha " * 400), DocumentPage(page=2, text="beta")]
    )
    assert chunks and {chunk.page for chunk in chunks} == {1, 2}
    assert all(len(chunk.text) <= 1000 for chunk in chunks)
    assert all("beta" not in chunk.text for chunk in chunks if chunk.page == 1)


def test_long_word_after_a_space_does_not_exhaust_chunk_limit() -> None:
    chunks = chunk_document([DocumentPage(page=1, text="Guía " + "x" * 4800)])
    assert 4 < len(chunks) < 10
    assert all(len(chunk.text) <= 1000 for chunk in chunks)


@pytest_asyncio.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    settings = DocumentSettings(
        _env_file=None,
        document_uploads_enabled=False,
        document_calls_enabled=False,
    )  # type: ignore[call-arg]
    app.dependency_overrides[get_document_settings] = lambda: settings
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as value:
        yield value
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_old_document_body_is_rejected(client: httpx.AsyncClient) -> None:
    response = await client.post("/api/documents", json={"pages": [{"page": 1, "text": "old"}]})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "uploads_disabled"


@pytest.mark.asyncio
async def test_public_sample_manifest_does_not_require_private_library(
    client: httpx.AsyncClient,
) -> None:
    response = await client.get("/api/sample")
    assert response.status_code == 200
    body = response.json()
    assert len(body["documents"]) == 3
    assert len(body["questions"]) == 3
    assert body["sample_available"] is False
    assert body["sample_error_code"] == "sample_store_unavailable"

    config = (await client.get("/api/config")).json()
    assert config["library_available"] is False
    assert config["uploads_enabled"] is False
    assert config["calls_error_code"] == "calls_disabled"

    library = await client.get("/api/documents")
    assert library.status_code == 503
    assert library.json()["error"]["code"] == "library_unavailable"


@pytest.mark.asyncio
async def test_upload_limits_are_served_from_backend(client: httpx.AsyncClient) -> None:
    limits = (await client.get("/api/config")).json()["upload_limits"]
    assert limits == {
        "max_pdf_bytes": 10 * 1024 * 1024,
        "max_pdf_pages": 60,
        "max_extracted_chars": 160_000,
        "max_document_chunks": 512,
    }


@pytest.mark.asyncio
async def test_new_call_contract_validates_before_infrastructure(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api/calls",
        json={"source": "sample", "document_ids": None, "mode": "ask", "language": "es"},
    )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "calls_disabled"


@pytest.mark.asyncio
async def test_legacy_token_and_callback_routes_are_closed(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/token")).status_code == 404
    assert (await client.post("/api/callback", json={})).status_code in {404, 405}
