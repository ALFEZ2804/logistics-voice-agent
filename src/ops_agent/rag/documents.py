"""Validación y fragmentado de texto extraído de documentos por página."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .index import Chunk

MAX_CHUNK_CHARS = 1_000
CHUNK_OVERLAP = 150
MAX_DOCUMENT_CHUNKS = 512
_SPACE = re.compile(r"\s+")


@dataclass(frozen=True)
class DocumentPage:
    page: int
    text: str


def _normalize(text: str) -> str:
    return _SPACE.sub(" ", text).strip()


def _windows(text: str) -> list[str]:
    if not text:
        return []
    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + MAX_CHUNK_CHARS, len(text))
        if end < len(text):
            boundary = text.rfind(" ", start, end)
            if boundary > start + CHUNK_OVERLAP:
                end = boundary
        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(text):
            break
        next_start = max(end - CHUNK_OVERLAP, start + 1)
        start = next_start
    return chunks


def chunk_document(pages: list[DocumentPage], *, doc_id: str = "uploaded") -> list[Chunk]:
    """Produce stable, page-preserving chunks without crossing page boundaries."""
    chunks: list[Chunk] = []
    for page in pages:
        normalized = _normalize(page.text)
        for index, text in enumerate(_windows(normalized), start=1):
            chunks.append(
                Chunk(
                    doc_id=doc_id,
                    heading=f"Page {page.page} · chunk {index}",
                    text=text,
                    page=page.page,
                )
            )
    if len(chunks) > MAX_DOCUMENT_CHUNKS:
        raise ValueError("El documento produce demasiados fragmentos.")
    return chunks


__all__ = ["DocumentPage", "chunk_document"]
