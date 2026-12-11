from __future__ import annotations

import asyncio
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from livekit import api
from pydantic import SecretStr

from ops_agent import local_document_store as local_store_module
from ops_agent.config import DocumentSettings
from ops_agent.local_document_store import LocalDocumentStore
from ops_agent.models import CallRequest, CallSource, Language, StudyMode
from ops_agent.rag.index import Chunk
from ops_agent.rag.retriever import EmbeddingRetriever, RetrievedChunk
from ops_agent.sample_corpus import EXAMPLES
from ops_agent.web.server import app, get_document_settings


@pytest.mark.asyncio
async def test_upload_to_claim_search_and_delete(tmp_path: Path) -> None:
    key, secret = "local-test", "x" * 40
    settings = DocumentSettings(
        _env_file=None,  # type: ignore[call-arg]
        document_local_mode=True,
        document_calls_enabled=True,
        document_uploads_enabled=True,
        document_local_db=str(tmp_path / "test.sqlite3"),
        livekit_url="wss://test.invalid",
        livekit_api_key=SecretStr(key),
        livekit_api_secret=SecretStr(secret),
    )
    app.dependency_overrides[get_document_settings] = lambda: settings
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 40201)),
            base_url="http://127.0.0.1:8000",
        ) as client:
            config = (await client.get("/api/config")).json()
            assert config["library_available"] is True
            assert config["uploads_enabled"] is True
            assert config["calls_enabled"] is True
            assert config["sample_calls_enabled"] is True
            samples = await client.get("/api/sample")
            assert samples.status_code == 200 and len(samples.json()["documents"]) == 3
            assert samples.json()["sample_available"] is True

            pdf = (EXAMPLES / "devoluciones.pdf").read_bytes()
            doc_id = str(uuid4())
            item = {"id": doc_id, "title": "Copia de pruebas", "size_bytes": len(pdf)}
            reserve = await client.post("/api/documents", json=item)
            assert reserve.status_code == 201
            upload_path = reserve.json()["upload"]["path"]
            headers = {"Content-Type": "application/pdf"}
            upload = await client.post(upload_path, content=pdf, headers=headers)
            assert upload.status_code == 201, upload.text
            assert upload.json()["status"] == "ready"
            second = await client.post("/api/documents", json=item)
            assert "upload" not in second.json()
            assert (await client.get("/api/documents")).json()["documents"][0]["id"] == doc_id
            signed = await client.get(f"/api/documents/{doc_id}/file")
            assert (await client.get(signed.json()["url"])).content == pdf

            body = {"source": "library", "document_ids": [doc_id], "mode": "exam", "language": "en"}
            call = await client.post("/api/calls", json=body)
            assert call.status_code == 201, call.text
            assert (
                await client.post("/api/calls", json={**body, "document_ids": []})
            ).status_code == 422
            assert (
                await client.post(
                    "/api/calls",
                    json={
                        **body,
                        "document_ids": [doc_id, str(uuid4())],
                    },
                )
            ).status_code == 404
            claims = api.TokenVerifier(key, secret).verify(call.json()["token"])
            assert claims.video is not None
            room = claims.video.room
            assert not claims.video.can_publish_data
            assert claims.video.can_publish_sources == ["microphone"]
            worker = LocalDocumentStore(settings.document_local_db)
            call_id = UUID(call.json()["call_id"])
            both_claims = await asyncio.gather(
                worker.claim(room, call_id),
                worker.claim(room, call_id),
            )
            accepted = [item for item in both_claims if item is not None]
            assert len(accepted) == 1
            assert accepted[0].identity == claims.identity and accepted[0].mode == "exam"
            evidence = await worker.search(room, call_id, "plazo devolución")
            assert any(row.page == 2 and "15 dias" in row.text for row in evidence)
            assert all(str(row.document_id) == doc_id for row in evidence)
            overview = await worker.overview(room, call_id)
            assert [chunk.page for chunk in overview] == [1, 2, 4]
            assert overview[0].title == "Copia de pruebas"
            assert overview[0].page == 1 and overview[0].text
            assert str(overview[0].document_id) == doc_id
            scoped = await worker.search_document(
                room, call_id, UUID(doc_id), "plazo devolución", 2
            )
            assert scoped and all(item.page == 2 for item in scoped)
            assert any("15 dias" in item.text for item in scoped)
            assert (await client.delete(f"/api/documents/{doc_id}")).status_code == 202
            assert await worker.search(room, call_id, "plazo devolución") == []
            assert await worker.overview(room, call_id) == []
            assert (await client.get(signed.json()["url"])).status_code == 404
            assert (
                await client.get("/api/documents", headers={"Origin": "https://other.invalid"})
            ).status_code == 403
    finally:
        app.dependency_overrides.clear()


class _FakeEmbeddingRetriever:
    """Sustituto determinista: devuelve el chunk de devoluciones p.2 ante la pregunta EN."""

    min_score = 0.20

    def __init__(self, chunks: list[Chunk]) -> None:
        self._chunks = chunks

    def search(self, query: str, k: int = 3) -> list[RetrievedChunk]:
        if "deadline" in query.lower() and "return" in query.lower():
            hits = [
                RetrievedChunk(doc_id=c.doc_id, text=c.text, score=0.9, page=c.page)
                for c in self._chunks
                if c.page == 2 and "devolucion" in c.text.lower()
            ]
            return hits[:k]
        return []


class _BrokenEmbeddingRetriever:
    min_score = 0.20

    def __init__(self, chunks: list[Chunk]) -> None:
        raise RuntimeError("modelo no disponible en este entorno de prueba")


async def _claimed_sample_store(tmp_path: Path) -> tuple[LocalDocumentStore, UUID]:
    store = LocalDocumentStore(str(tmp_path / "sample.sqlite3"))
    call_id = await store.create_call(
        None,
        CallRequest(source=CallSource.SAMPLE, mode=StudyMode.ASK, language=Language.EN),
        "room-fallback-test",
        "visitor",
    )
    assert await store.claim("room-fallback-test", call_id) is not None
    return store, call_id


@pytest.mark.asyncio
async def test_search_falls_back_to_embeddings_when_bm25_misses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(local_store_module, "EmbeddingRetriever", _FakeEmbeddingRetriever)
    store, call_id = await _claimed_sample_store(tmp_path)
    hits = await store.search(
        "room-fallback-test", call_id, "What is the deadline for requesting a return?"
    )
    assert hits, "sin solape léxico debe rescatar la búsqueda semántica"
    assert any(
        hit.sample_key == "devoluciones.pdf" and hit.page == 2 and hit.semantic_score > 0
        for hit in hits
    )


@pytest.mark.asyncio
async def test_search_abstains_when_embedding_model_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(local_store_module, "EmbeddingRetriever", _BrokenEmbeddingRetriever)
    store, call_id = await _claimed_sample_store(tmp_path)
    assert (
        await store.search(
            "room-fallback-test", call_id, "What is the deadline for requesting a return?"
        )
        == []
    )


@pytest.mark.asyncio
async def test_sample_search_cross_language_with_real_model(tmp_path: Path) -> None:
    try:
        EmbeddingRetriever([Chunk(doc_id="probe", heading="h", text="contenido de prueba")])
    except Exception as exc:  # modelo no descargado/sin red: CI no debe pagar la descarga
        pytest.skip(f"modelo de embeddings no disponible offline: {exc}")
    store, call_id = await _claimed_sample_store(tmp_path)
    english = await store.search(
        "room-fallback-test", call_id, "What is the deadline for requesting a return?"
    )
    assert any(hit.sample_key == "devoluciones.pdf" and hit.page == 2 for hit in english)
    assert (
        await store.search("room-fallback-test", call_id, "What is the capital of France?") == []
    )
    spanish = await store.search(
        "room-fallback-test", call_id, "¿Cuál es el plazo para solicitar una devolución?"
    )
    assert spanish and spanish[0].page == 2 and spanish[0].lexical_score > 0
