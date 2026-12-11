"""Almacén de desarrollo para dos procesos en el mismo equipo."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4, uuid5

from .models import (
    CallClaim,
    CallRequest,
    CallSource,
    DocumentError,
    DocumentReservation,
    EvidenceChunk,
)
from .pdf_extract import extract_in_subprocess, extract_pdf
from .rag.documents import DocumentPage, chunk_document
from .rag.index import Chunk
from .rag.retriever import Bm25Retriever, EmbeddingRetriever, RetrievedChunk, select_relevant
from .sample_corpus import EXAMPLES, SAMPLE_TITLES, sample_manifest

LOCAL_OWNER = UUID(int=1)
_NAMESPACE = UUID("7c6d91c4-a5fd-4c62-9df5-8ac3dfce7d00")


class LocalDocumentStore:
    def __init__(self, path: str) -> None:
        self.path = Path(path)
        # Cache del retriever semántico por hash del corpus serializado: web y worker son
        # procesos distintos y cada uno construye (y descarga) el modelo una sola vez.
        self._embedding_cache: dict[str, EmbeddingRetriever | None] = {}

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=5)
        connection.row_factory = sqlite3.Row
        try:
            connection.executescript(
                """
                create table if not exists documents (
                    id text primary key, owner_id text, sample_key text unique,
                    title text not null, size_bytes integer not null, status text not null,
                    pdf blob, chunks text, created_at text not null, expires_at text
                );
                create table if not exists calls (
                    id text primary key, room_name text unique not null, identity text not null,
                    mode text not null, language text not null, document_ids text not null,
                    claim_by text not null, expires_at text
                );
                """
            )
            with connection:
                connection.execute("begin immediate")
                now = datetime.now(UTC).isoformat()
                connection.execute("delete from documents where expires_at <= ?", (now,))
                connection.execute(
                    "delete from calls where coalesce(expires_at, claim_by) <= ?", (now,)
                )
                yield connection
        finally:
            connection.close()

    async def sample(self) -> dict[str, object]:
        await asyncio.to_thread(self._ensure_samples)
        return sample_manifest()

    def _ensure_samples(self) -> None:
        with self._transaction() as db:
            for key, title in SAMPLE_TITLES.items():
                doc_id = str(uuid5(_NAMESPACE, key))
                pdf = (EXAMPLES / key).read_bytes()
                chunks = _serialized_chunks(doc_id, extract_pdf(pdf).pages)
                db.execute(
                    "insert into documents values (?, null, ?, ?, ?, 'ready', null, ?, ?, null) "
                    "on conflict(sample_key) do update set chunks = excluded.chunks "
                    "where documents.chunks <> excluded.chunks",
                    (doc_id, key, title, len(pdf), chunks, datetime.now(UTC).isoformat()),
                )

    async def reserve(self, owner: UUID, item: DocumentReservation) -> dict[str, object]:
        return await asyncio.to_thread(self._reserve, str(owner), item)

    def _reserve(self, owner: str, item: DocumentReservation) -> dict[str, object]:
        doc_id = str(item.id)
        with self._transaction() as db:
            row = db.execute("select * from documents where id = ?", (doc_id,)).fetchone()
            if row is not None:
                if row["owner_id"] != owner:
                    raise _missing()
                if (row["title"], row["size_bytes"]) != (item.title, item.size_bytes):
                    raise DocumentError(
                        "reservation_conflict", "La reserva tiene otros datos.", 409
                    )
                status = str(row["status"])
            else:
                count = db.execute(
                    "select count(*) from documents where owner_id = ?", (owner,)
                ).fetchone()[0]
                if count >= 20:
                    raise DocumentError("library_full", "La biblioteca admite hasta 20 PDFs.", 409)
                now = datetime.now(UTC)
                status = "awaiting_upload"
                db.execute(
                    "insert into documents values (?, ?, null, ?, ?, ?, null, null, ?, ?)",
                    (
                        doc_id,
                        owner,
                        item.title,
                        item.size_bytes,
                        status,
                        now.isoformat(),
                        (now + timedelta(hours=2)).isoformat(),
                    ),
                )
        result: dict[str, object] = {"id": doc_id, "status": status}
        if status == "awaiting_upload":
            result["upload"] = {"path": f"/api/documents/{doc_id}/upload", "token": "local"}
        return result

    async def upload(self, owner: UUID, doc_id: UUID, pdf: bytes) -> dict[str, str]:
        row = await asyncio.to_thread(self._document, str(owner), str(doc_id))
        if row["size_bytes"] != len(pdf):
            raise DocumentError("size_mismatch", "El tamaño no coincide con la reserva.", 409)
        if row["status"] == "awaiting_upload":
            extracted = await extract_in_subprocess(pdf)
            chunks = _serialized_chunks(str(doc_id), extracted.pages)
            await asyncio.to_thread(self._complete, str(owner), str(doc_id), pdf, chunks)
        return {"id": str(doc_id), "status": "ready"}

    def _complete(self, owner: str, doc_id: str, pdf: bytes, chunks: str) -> None:
        with self._transaction() as db:
            row = self._owned(db, owner, doc_id)
            if row["status"] == "awaiting_upload":
                db.execute(
                    "update documents set status = 'ready', pdf = ?, chunks = ?, expires_at = ? "
                    "where id = ?",
                    (pdf, chunks, (datetime.now(UTC) + timedelta(days=30)).isoformat(), doc_id),
                )

    def _owned(self, db: sqlite3.Connection, owner: str, doc_id: str) -> sqlite3.Row:
        row = db.execute(
            "select * from documents where id = ? and owner_id = ?", (doc_id, owner)
        ).fetchone()
        if not isinstance(row, sqlite3.Row):
            raise _missing()
        return row

    def _document(self, owner: str, doc_id: str) -> sqlite3.Row:
        with self._transaction() as db:
            return self._owned(db, owner, doc_id)

    async def list_documents(self, owner: UUID) -> list[dict[str, object]]:
        return await asyncio.to_thread(self._list, str(owner))

    def _list(self, owner: str) -> list[dict[str, object]]:
        with self._transaction() as db:
            rows = db.execute(
                "select id, title, status, created_at, expires_at, null as error_code "
                "from documents where owner_id = ? order by created_at desc, id",
                (owner,),
            ).fetchall()
            return [dict(row) for row in rows]

    async def get_document(self, owner: UUID, doc_id: UUID) -> dict[str, object]:
        row = await asyncio.to_thread(self._document, str(owner), str(doc_id))
        return {key: row[key] for key in ("id", "title", "status", "created_at", "expires_at")}

    async def delete(self, owner: UUID, doc_id: UUID) -> None:
        await asyncio.to_thread(self._delete, str(owner), str(doc_id))

    def _delete(self, owner: str, doc_id: str) -> None:
        with self._transaction() as db:
            self._owned(db, owner, doc_id)
            db.execute("delete from documents where id = ? and owner_id = ?", (doc_id, owner))

    async def file(self, owner: UUID, doc_id: UUID) -> bytes:
        row = await asyncio.to_thread(self._document, str(owner), str(doc_id))
        if row["status"] != "ready":
            raise _missing()
        return bytes(row["pdf"])

    async def create_call(
        self, owner: UUID | None, request: CallRequest, room_name: str, identity: str
    ) -> UUID:
        if request.source == CallSource.SAMPLE:
            await asyncio.to_thread(self._ensure_samples)
        return await asyncio.to_thread(self._reserve_call, owner, request, room_name, identity)

    def _reserve_call(
        self, owner: UUID | None, request: CallRequest, room_name: str, identity: str
    ) -> UUID:
        call_id = uuid4()
        with self._transaction() as db:
            if request.source == CallSource.SAMPLE:
                ids = [str(uuid5(_NAMESPACE, key)) for key in SAMPLE_TITLES]
            elif request.document_ids is not None:
                ids = [str(doc_id) for doc_id in request.document_ids]
                for doc_id in ids:
                    if self._owned(db, str(owner), doc_id)["status"] != "ready":
                        raise _not_ready()
            else:
                rows = db.execute(
                    "select id from documents where owner_id = ? and status = 'ready'",
                    (str(owner),),
                )
                ids = [row["id"] for row in rows]
            if not ids:
                raise _not_ready()
            db.execute(
                "insert into calls values (?, ?, ?, ?, ?, ?, ?, null)",
                (
                    str(call_id),
                    room_name,
                    identity,
                    request.mode,
                    request.language,
                    json.dumps(ids),
                    (datetime.now(UTC) + timedelta(seconds=60)).isoformat(),
                ),
            )
        return call_id

    async def claim(self, room_name: str, call_id: UUID) -> CallClaim | None:
        return await asyncio.to_thread(self._claim, room_name, str(call_id))

    def _claim(self, room_name: str, call_id: str) -> CallClaim | None:
        with self._transaction() as db:
            row = db.execute(
                "update calls set expires_at = ? where id = ? and room_name = ? "
                "and expires_at is null returning identity, mode, language",
                ((datetime.now(UTC) + timedelta(seconds=240)).isoformat(), call_id, room_name),
            ).fetchone()
            return CallClaim.model_validate(dict(row)) if row else None

    async def search(self, room_name: str, call_id: UUID, query: str) -> list[EvidenceChunk]:
        return await asyncio.to_thread(self._search, room_name, str(call_id), query)

    async def search_document(
        self, room_name: str, call_id: UUID, document_id: UUID, query: str, page: int | None
    ) -> list[EvidenceChunk]:
        if page is not None:
            return await asyncio.to_thread(
                self._search_page, room_name, str(call_id), document_id, page
            )
        return await asyncio.to_thread(
            self._search, room_name, str(call_id), query, str(document_id)
        )

    def _search_page(
        self, room_name: str, call_id: str, document_id: UUID, page: int
    ) -> list[EvidenceChunk]:
        with self._transaction() as db:
            row = db.execute(
                "select d.title, d.sample_key, d.chunks from calls c "
                "join json_each(c.document_ids) j join documents d on d.id = j.value "
                "where c.id = ? and c.room_name = ? and c.expires_at is not null "
                "and d.id = ? and d.status = 'ready'",
                (call_id, room_name, str(document_id)),
            ).fetchone()
        if row is None:
            return []
        return [
            EvidenceChunk(
                id=f"E{index}",
                title=row["title"],
                document_id=document_id,
                page=page,
                text=item["text"],
                sample_key=row["sample_key"],
            )
            for index, item in enumerate(json.loads(row["chunks"] or "[]"), 1)
            if item.get("page") == page
        ][:5]

    async def overview(self, room_name: str, call_id: UUID) -> list[EvidenceChunk]:
        """Inicio, mitad y final con texto, por documento y de más reciente a más antiguo."""
        return await asyncio.to_thread(self._overview, room_name, str(call_id))

    def _overview(self, room_name: str, call_id: str) -> list[EvidenceChunk]:
        with self._transaction() as db:
            rows = db.execute(
                "select d.id, d.title, d.sample_key, d.chunks from calls c "
                "join json_each(c.document_ids) j join documents d on d.id = j.value "
                "where c.id = ? and c.room_name = ? and c.expires_at is not null "
                "and d.status = 'ready' order by d.expires_at desc, d.created_at desc, d.id",
                (call_id, room_name),
            ).fetchall()
        evidence: list[EvidenceChunk] = []
        for row in rows:
            pages: dict[int, str] = {}
            for item in json.loads(row["chunks"] or "[]"):
                pages.setdefault(item.get("page") or 1, str(item["text"])[:900])
            if not pages:
                continue
            indices = sorted(pages)
            for position in sorted({0, (len(indices) - 1) // 2, len(indices) - 1}):
                page = indices[position]
                evidence.append(
                    EvidenceChunk(
                        id=f"E{len(evidence) + 1}",
                        title=row["title"],
                        document_id=UUID(row["id"]),
                        page=page,
                        text=pages[page],
                        sample_key=row["sample_key"],
                    )
                )
        return evidence

    def _search(
        self, room_name: str, call_id: str, query: str, document_id: str | None = None
    ) -> list[EvidenceChunk]:
        with self._transaction() as db:
            rows = db.execute(
                "select d.id, d.title, d.sample_key, d.chunks from calls c "
                "join json_each(c.document_ids) j join documents d on d.id = j.value "
                "where c.id = ? and c.room_name = ? and c.expires_at is not null "
                "and d.status = 'ready' and (? is null or d.id = ?)",
                (call_id, room_name, document_id, document_id),
            ).fetchall()
        chunks = [Chunk(**item) for row in rows for item in json.loads(row["chunks"])]
        if not chunks:
            return []
        index = {row["id"]: row for row in rows}
        ranked, semantic = self._rank(chunks, query)
        counts: dict[tuple[str, int], int] = {}
        evidence: list[EvidenceChunk] = []
        for item in ranked:
            page = item.page or 1
            key = (item.doc_id, page)
            if counts.get(key, 0) >= 2:
                continue
            counts[key] = counts.get(key, 0) + 1
            doc = index[item.doc_id]
            evidence.append(
                EvidenceChunk(
                    id=f"E{len(evidence) + 1}",
                    title=doc["title"],
                    document_id=UUID(item.doc_id),
                    page=page,
                    text=item.text,
                    sample_key=doc["sample_key"],
                    lexical_score=0.0 if semantic else item.score,
                    semantic_score=item.score if semantic else 0.0,
                )
            )
            if len(evidence) == 5:
                break
        return evidence

    def _rank(self, chunks: list[Chunk], query: str) -> tuple[list[RetrievedChunk], bool]:
        """BM25 primero; si no hay solape léxico, embeddings multilingües (cross-language).

        El segundo booleano marca si los scores son semánticos (coseno) o léxicos (BM25).
        Cualquier fallo del modelo opcional se traduce en abstención, nunca en error del turno.
        """
        try:
            ranked = select_relevant(Bm25Retriever(chunks), query, 12)
        except RuntimeError:
            ranked = []
        if ranked:
            return ranked, False
        retriever = self._cached_embedding_retriever(chunks)
        if retriever is None:
            return [], False
        try:
            return select_relevant(retriever, query, 12), True
        except RuntimeError:
            return [], False

    def _cached_embedding_retriever(self, chunks: list[Chunk]) -> EmbeddingRetriever | None:
        key = hashlib.sha256(
            "\x1e".join(
                f"{chunk.doc_id}\x1f{chunk.page}\x1f{chunk.heading}\x1f{chunk.text}"
                for chunk in chunks
            ).encode()
        ).hexdigest()
        if key not in self._embedding_cache:
            try:
                self._embedding_cache[key] = EmbeddingRetriever(chunks)
            except Exception:  # modelo opcional ausente/sin red: cachear el fallo, abstener
                self._embedding_cache[key] = None
        return self._embedding_cache[key]


def _serialized_chunks(doc_id: str, pages: list[DocumentPage]) -> str:
    return json.dumps([asdict(chunk) for chunk in chunk_document(pages, doc_id=doc_id)])


def _missing() -> DocumentError:
    return DocumentError("document_not_found", "No se encuentra el documento.", 404)


def _not_ready() -> DocumentError:
    return DocumentError("documents_not_ready", "No hay documentos listos en la selección.", 409)
