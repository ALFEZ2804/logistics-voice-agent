"""Recuperación por reserva, con degradación a la rama léxica."""

from uuid import UUID

from ..library_store import SupabaseLibrary
from ..logging import get_logger
from ..models import EvidenceChunk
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
        vector = None
        if self._embeddings is not None:
            try:
                vector = (await self._embeddings.embed([query], request_timeout=5))[0]
            except EmbeddingError:
                get_logger("ops_agent.documents").warning("document_embeddings_unavailable")
        return await self._store.search(self._room, self._call_id, query, vector)
