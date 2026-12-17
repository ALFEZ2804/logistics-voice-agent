"""Recuperación por reserva, con degradación a la rama léxica."""

import asyncio
from time import perf_counter
from uuid import UUID

from ..library_store import SupabaseLibrary
from ..logging import get_logger
from ..models import DocumentError, EvidenceChunk
from .embeddings import EmbeddingError, OpenAIEmbeddings

_HEDGE_DELAY = 0.65
_EMBED_TIMEOUT = 5.0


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
        self._hedge_used = False

    async def _vector(self, provider: OpenAIEmbeddings, query: str) -> list[float]:
        # Una sola petición adicional por llamada. Ambas usan la misma consulta
        # del planificador y comparten el plazo original de búsqueda semántica.
        if self._hedge_used:
            return (await provider.embed([query], request_timeout=_EMBED_TIMEOUT))[0]
        first = asyncio.create_task(provider.embed([query], request_timeout=_EMBED_TIMEOUT))
        tasks = [first]
        try:
            async with asyncio.timeout(_EMBED_TIMEOUT):
                done, _ = await asyncio.wait(tasks, timeout=_HEDGE_DELAY)
                if done or self._hedge_used:
                    return (await first)[0]
                self._hedge_used = True
                backup = provider.embed([query], request_timeout=_EMBED_TIMEOUT)
                tasks.append(asyncio.create_task(backup))
                pending = set(tasks)
                while pending:
                    done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        try:
                            vector = task.result()[0]
                        except EmbeddingError:
                            continue
                        get_logger("ops_agent.documents").info(
                            "embedding_race", secondary_won=task is not first
                        )
                        return vector
                raise EmbeddingError("Ambas consultas semánticas fallaron.")
        except TimeoutError as exc:
            raise EmbeddingError("Tiempo de búsqueda semántica agotado.") from exc
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def search(self, query: str) -> list[EvidenceChunk]:
        started = perf_counter()
        vector = None
        if self._embeddings is not None:
            try:
                vector = await self._vector(self._embeddings, query)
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
