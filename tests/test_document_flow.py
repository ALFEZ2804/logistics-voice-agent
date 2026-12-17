from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio

from ops_agent.config import DocumentSettings
from ops_agent.rag.documents import DocumentPage, chunk_document
from ops_agent.web.server import app, get_document_settings


@pytest.mark.asyncio
@pytest.mark.parametrize("vercel", [False, True])
async def test_complete_scoped_ingestion(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, vercel: bool
) -> None:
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
    monkeypatch.setenv("VERCEL_ENV", "production" if vercel else "development")
    monkeypatch.setattr(app.state, "http_client", client, raising=False)
    store.rpc.return_value = None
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
    if vercel:
        store.rpc.assert_awaited_once_with("claim_ingestion", p_only=[str(document)])
        store.rpc.reset_mock()
        store.list_documents.return_value = [
            {"id": str(document), "status": "processing"},
            {"id": str(uuid4()), "status": "ready"},
        ]
        assert (await client.get("/api/documents")).status_code == 200
        store.list_documents.assert_awaited_once_with(owner)
        store.rpc.assert_awaited_once_with("claim_ingestion", p_only=[str(document)])
    else:
        store.rpc.assert_not_awaited()


async def test_cleanup_auth(client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import AsyncMock

    from ops_agent.web.server import get_backend

    store = AsyncMock()
    row = {"id": "test", "storage_path": "test.pdf"}
    store.rpc.side_effect = [[row] * 100, [row]]
    app.dependency_overrides[get_backend] = lambda: store
    monkeypatch.setenv("VERCEL_ENV", "production")
    monkeypatch.setenv("CRON_SECRET", "test")
    assert (await client.get("/api/maintenance")).status_code == 401
    store.rpc.assert_not_awaited()
    response = await client.get("/api/maintenance", headers={"Authorization": "Bearer test"})
    assert response.status_code == 200
    assert store.rpc.await_count == 2
    store.rpc.assert_awaited_with("cleanup_documents")
    assert store.remove.await_count == 101


async def test_linked_preview_only_relays_workspace_requests() -> None:
    from fastapi import FastAPI

    from ops_agent.web.server import _linked_preview

    preview = FastAPI()
    preview.add_api_route("/api/{path:path}", _linked_preview, methods=["GET", "POST", "DELETE"])
    seen = []

    def upstream(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "logistics-voice-agent.vercel.app"
        assert not request.url.query
        assert "cookie" not in request.headers and "x-vercel-id" not in request.headers
        seen.append((request.method, request.url.path, request.headers.get("authorization")))
        return httpx.Response(200, json={"library_available": True})

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as remote,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=preview), base_url="http://test"
        ) as web,
    ):
        preview.state.http_client = remote
        web.headers.update({"Authorization": "Bearer test", "Cookie": "a=b", "X-Vercel-Id": "x"})
        assert (await web.get("/api/config?q=test")).json()["linked_preview"]
        assert (await web.post("/api/calls", json={"source": "library"})).status_code == 200
        assert (await web.get("/api/documents")).status_code == 200
        assert (await web.get("/api/maintenance")).status_code == 404
        assert (await web.delete("/api/documents/not-a-uuid")).status_code == 404
        assert (await web.post("/api/sample")).status_code == 404
    assert seen == [
        ("GET", "/api/config", None),
        ("POST", "/api/calls", "Bearer test"),
        ("GET", "/api/documents", "Bearer test"),
    ]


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
async def test_public_preview_only_relays_logistics(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    def upstream(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "logistics-voice-agent.vercel.app"
        assert not request.url.query
        assert "authorization" not in request.headers and "cookie" not in request.headers
        if request.url.path == "/api/config":
            return httpx.Response(
                200, json={"sample_calls_enabled": True, "library_available": True}
            )
        if request.url.path == "/api/sample":
            return httpx.Response(200, json={"sample_available": True})
        assert request.url.path == "/api/calls"
        assert json.loads(request.content) == {"source": "sample", "mode": "ask", "language": "es"}
        return httpx.Response(201, json={"token": "synthetic"})

    monkeypatch.setenv("DOCUMENT_PUBLIC_DEMO_PREVIEW", "1")
    monkeypatch.setenv("VERCEL_ENV", "production")
    assert not (await client.get("/api/config")).json()["sample_calls_enabled"]
    monkeypatch.setenv("VERCEL_ENV", "preview")
    client.headers.update({"Authorization": "Bearer test", "Cookie": "example=test"})
    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as remote:
        monkeypatch.setattr(app.state, "http_client", remote, raising=False)
        config = (await client.get("/api/config")).json()
        assert config["sample_calls_enabled"] and not config["library_available"]
        assert not config["uploads_enabled"] and not config["calls_enabled"]
        assert (await client.get("/api/sample?ignored=yes")).json()["sample_available"]
        assert (await client.get("/api/documents")).status_code == 403
        assert (await client.post("/api/calls", json={"source": "library"})).status_code == 403
        result = await client.post("/api/calls", json={"source": "sample", "language": "es"})
        assert result.status_code == 201 and result.json() == {"token": "synthetic"}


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
