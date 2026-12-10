"""Cliente pequeño y tipado para ``text-embedding-3-small``."""

from __future__ import annotations

import asyncio
import math
from collections.abc import Sequence

import httpx

EMBEDDING_MODEL = "text-embedding-3-small"
EMBEDDING_DIMENSIONS = 1536
EMBEDDING_BATCH_SIZE = 64


class EmbeddingError(RuntimeError):
    """La respuesta del proveedor no se puede usar para indexar."""


class OpenAIEmbeddings:
    """Adaptador async reutilizable; no crea un cliente HTTP por lote."""

    def __init__(self, api_key: str, client: httpx.AsyncClient | None = None) -> None:
        self._api_key = api_key
        self._client = client
        self._owns_client = client is None

    async def embed(
        self, texts: Sequence[str], *, request_timeout: float = 15.0
    ) -> list[list[float]]:
        if not texts:
            return []
        client = self._client or httpx.AsyncClient(
            base_url="https://api.openai.com", timeout=request_timeout
        )
        try:
            result: list[list[float]] = []
            for start in range(0, len(texts), EMBEDDING_BATCH_SIZE):
                batch = list(texts[start : start + EMBEDDING_BATCH_SIZE])
                response = await asyncio.wait_for(
                    client.post(
                        "https://api.openai.com/v1/embeddings",
                        headers={"Authorization": f"Bearer {self._api_key}"},
                        json={
                            "model": EMBEDDING_MODEL,
                            "dimensions": EMBEDDING_DIMENSIONS,
                            "input": batch,
                        },
                    ),
                    timeout=request_timeout,
                )
                response.raise_for_status()
                payload = response.json()
                data = payload.get("data") if isinstance(payload, dict) else None
                if not isinstance(data, list) or len(data) != len(batch):
                    raise EmbeddingError("La respuesta de embeddings no coincide con el lote.")
                ordered: dict[int, list[float]] = {}
                for item in data:
                    if not isinstance(item, dict):
                        raise EmbeddingError("El lote contiene un elemento no válido.")
                    index, vector = item.get("index"), item.get("embedding")
                    if type(index) is not int or index in ordered or not 0 <= index < len(batch):
                        raise EmbeddingError("Los índices de embeddings no coinciden con el lote.")
                    if (
                        not isinstance(vector, list)
                        or len(vector) != EMBEDDING_DIMENSIONS
                        or any(
                            type(value) not in (int, float) or not math.isfinite(value)
                            for value in vector
                        )
                    ):
                        raise EmbeddingError("El proveedor devolvió un vector no válido.")
                    ordered[index] = [float(value) for value in vector]
                result.extend(ordered[index] for index in range(len(batch)))
            return result
        except (httpx.HTTPError, TimeoutError, ValueError, OverflowError) as exc:
            raise EmbeddingError("El proveedor de embeddings no está disponible.") from exc
        finally:
            if self._owns_client:
                await client.aclose()


__all__ = ["EMBEDDING_DIMENSIONS", "EMBEDDING_MODEL", "EmbeddingError", "OpenAIEmbeddings"]
