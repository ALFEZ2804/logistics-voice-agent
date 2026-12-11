"""Extracción segura de PDFs y punto de entrada del worker de ingesta."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
from time import monotonic

import httpx
from pydantic import BaseModel

from .config import DocumentSettings
from .library_store import SupabaseLibrary
from .logging import get_logger
from .models import DocumentError
from .pdf_extract import MAX_PDF_BYTES, IngestionFailureError, extract_in_subprocess
from .pdf_extract import ExtractedDocument as ExtractedDocument
from .pdf_extract import extract_pdf as extract_pdf
from .rag.documents import chunk_document
from .rag.embeddings import EmbeddingError, OpenAIEmbeddings
from .sample_corpus import EXAMPLES, SAMPLE_TITLES


class Lease(BaseModel):
    id: str
    storage_path: str
    lease_id: str
    size_bytes: int
    sample_sha256: str | None = None


_log = get_logger("ops_agent.ingestion")


async def _ingest(store: SupabaseLibrary, embeddings: OpenAIEmbeddings, lease: Lease) -> None:
    pages: list[dict[str, object]] = []
    error: str | None = None
    try:
        # Reserve time for the transaction that publishes the attempt.
        async with asyncio.timeout(75):
            pdf = await store.download(lease.storage_path, MAX_PDF_BYTES)
            if len(pdf) != lease.size_bytes or (
                lease.sample_sha256 and hashlib.sha256(pdf).hexdigest() != lease.sample_sha256
            ):
                raise IngestionFailureError("invalid_pdf", "El archivo no coincide con la reserva.")
            try:
                extracted = await extract_in_subprocess(pdf)
            except IngestionFailureError as exc:
                if exc.code != "invalid_pdf":
                    raise
                # En runtimes serverless (Vercel) el spawn del subproceso puede no estar
                # disponible y se traduce en invalid_pdf; la extracción en hilo reproduce
                # el mismo error si el PDF es realmente inválido. Los límites de tamaño
                # ya se aplicaron sobre el payload descargado.
                extracted = await asyncio.to_thread(extract_pdf, pdf)
            chunks = chunk_document(extracted.pages, doc_id=lease.id)
            vectors = await embeddings.embed([chunk.text for chunk in chunks])
            by_page: dict[int, list[dict[str, object]]] = {}
            for chunk, vector in zip(chunks, vectors, strict=True):
                group = by_page.setdefault(chunk.page or 1, [])
                group.append(
                    {
                        "ordinal": len(group) + 1,
                        "content": chunk.text,
                        "embedding": json.dumps(vector, separators=(",", ":")),
                    }
                )
            pages = [
                {"page": page.page, "chunks": by_page.get(page.page, [])}
                for page in extracted.pages
            ]
    except IngestionFailureError as exc:
        error = exc.code
    except DocumentError as exc:
        error = exc.code if exc.status == 422 else "provider_unavailable"
    except TimeoutError:
        error = "processing_timeout"
    except (EmbeddingError, OSError):
        error = "provider_unavailable"
    await store.rpc(
        "finish_ingestion", p_id=lease.id, p_lease=lease.lease_id, p_pages=pages, p_error=error
    )
    if error is not None:
        _log.warning("ingestion_attempt_failed", code=error)


async def process_document(
    store: SupabaseLibrary, embeddings: OpenAIEmbeddings, document_id: str
) -> bool:
    """Procesa un documento ya subido reclamando su lease; False si no estaba en cola.

    Lo usa la web para ingestar en la propia petición de subida (sin worker externo)
    y el worker en segundo plano como respaldo cuando no hay lease disponible.
    """
    lease = await store.rpc("claim_ingestion", p_only=[document_id])
    if lease is None:
        return False
    await _ingest(store, embeddings, Lease.model_validate(lease))
    return True


async def run_worker(store: SupabaseLibrary, embeddings: OpenAIEmbeddings) -> None:
    next_cleanup = 0.0
    while True:
        try:
            if monotonic() >= next_cleanup:
                next_cleanup = monotonic() + 60
                for row in await store.rpc("cleanup_documents"):
                    try:
                        await store.remove(row["id"], row["storage_path"])
                    except DocumentError:
                        _log.warning("storage_cleanup_unavailable")
            lease = await store.rpc("claim_ingestion", p_only=None)
            if lease is not None:
                await _ingest(store, embeddings, Lease.model_validate(lease))
                continue
        except DocumentError:
            _log.warning("ingestion_backend_unavailable")
        await asyncio.sleep(2)


async def seed_sample(store: SupabaseLibrary, embeddings: OpenAIEmbeddings) -> None:
    from uuid import NAMESPACE_URL, uuid5

    ids = []
    for key, title in SAMPLE_TITLES.items():
        pdf = await asyncio.to_thread((EXAMPLES / key).read_bytes)
        digest = hashlib.sha256(pdf).hexdigest()
        await store.put_sample(f"samples/logistica-v1/{key}", pdf)
        row = await store.rpc(
            "queue_sample",
            p_id=str(uuid5(NAMESPACE_URL, f"samples/logistica-v1/{key}")),
            p_key=key,
            p_title=title,
            p_hash=digest,
            p_size=len(pdf),
        )
        if row["status"] != "ready":
            ids.append(row["id"])
    for _ in ids:
        lease = await store.rpc("claim_ingestion", p_only=ids)
        if lease is None:
            break
        await _ingest(store, embeddings, Lease.model_validate(lease))
    await store.sample()


async def _run_command(command: str, settings: DocumentSettings) -> None:
    if not settings.supabase_url or not settings.supabase_secret_key or not settings.openai_api_key:
        raise SystemExit("Ingesta requiere SUPABASE_URL, SUPABASE_SECRET_KEY y OPENAI_API_KEY.")
    async with httpx.AsyncClient(timeout=httpx.Timeout(15, connect=5)) as client:
        store = SupabaseLibrary(settings, client)
        embeddings = OpenAIEmbeddings(settings.openai_api_key.get_secret_value(), client)
        if command == "seed-sample":
            await seed_sample(store, embeddings)
        else:
            await run_worker(store, embeddings)


def main() -> None:
    parser = argparse.ArgumentParser(prog="ops-agent-ingest")
    parser.add_argument("command", choices=("run", "seed-sample"))
    args = parser.parse_args()
    try:
        asyncio.run(_run_command(args.command, DocumentSettings()))
    except DocumentError as exc:
        raise SystemExit(str(exc)) from None


__all__ = ["ExtractedDocument", "IngestionFailureError", "extract_pdf", "main", "process_document"]

if __name__ == "__main__":
    main()
