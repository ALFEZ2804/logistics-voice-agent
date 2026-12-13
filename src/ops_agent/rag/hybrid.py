"""Recuperación por reserva, con degradación a la rama léxica."""

from time import perf_counter
from uuid import UUID

from ..library_store import SupabaseLibrary
from ..logging import get_logger
from ..models import DocumentError, EvidenceChunk
from .embeddings import EmbeddingError, OpenAIEmbeddings


class HybridRetriever:
    def __init__(
        self,
        store: SupabaseLibrary,
        embeddings: OpenAIEmbeddings | None,
        room: str,
        call_id: UUID,
    ) -> None:
        self._store = store
        self._embeddings = embeddings
        self._room = room
        self._call_id = call_id

    async def search(self, query: str) -> list[EvidenceChunk]:
        started = perf_counter()
        vector = None
        if self._embeddings is not None:
            try:
                vector = (await self._embeddings.embed([query], request_timeout=5))[0]
            except EmbeddingError:
                get_logger("ops_agent.documents").warning("document_embeddings_unavailable")
        searching = perf_counter()
        results = await self._store.search(self._room, self._call_id, query, vector)
        get_logger("ops_agent.documents").info(
            "retrieval_stages",
            embedding_ms=round((searching - started) * 1000),
            sql_ms=round((perf_counter() - searching) * 1000),
            semantic=vector is not None,
        )
        if not results and vector is None and self._embeddings is not None:
            raise DocumentError("provider_unavailable", "Búsqueda semántica no disponible.", 503)
        return results
