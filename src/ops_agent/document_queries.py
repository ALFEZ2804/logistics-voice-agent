"""Selecciona referencias a títulos y páginas dentro del catálogo autorizado."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from .models import EvidenceChunk

CatalogIntent = Literal["inventory", "topics", "overview", "recent", "recent_detail"]
_PAGE = re.compile(r"\b(?:pagina|pag|page)\s+\d+")
_ALL_DOCUMENTS = re.compile(
    r"\b(?:todos (?:los|mis) (?:documentos|archivos|pdfs)|"
    r"(?:los|mis) (?:documentos|archivos) que he subido|"
    r"all (?:the |my )?(?:documents|files))\b"
)
_NAMED = re.compile(r"\b(?:llamad[oa]|titulad[oa]|named|called|titled) (.+)$")


def normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return " ".join(
        re.findall(
            r"[^\W_]+", "".join(char for char in decomposed if not unicodedata.combining(char))
        )
    )


@dataclass(frozen=True)
class CatalogSelection:
    excerpts: list[EvidenceChunk]
    missing: bool = False


def select_catalog(
    question: str, intent: CatalogIntent, excerpts: list[EvidenceChunk]
) -> CatalogSelection:
    if not excerpts or intent in ("inventory", "topics"):
        return CatalogSelection(excerpts)
    entries = catalog_entries(excerpts)
    if intent in ("recent", "recent_detail"):
        doc_id = entries[0].document_id
        return CatalogSelection([item for item in excerpts if item.document_id == doc_id])
    value = normalize(question)
    if _ALL_DOCUMENTS.search(value):
        return CatalogSelection(excerpts)
    named = _NAMED.search(value)
    if named:
        target = named[1].removesuffix(" pdf").strip()
        exact = {
            entry.document_id
            for entry in entries
            if normalize(entry.title).removesuffix(" pdf") == target
        }
        if exact:
            return CatalogSelection([item for item in excerpts if item.document_id in exact])
    document_ids = {
        entry.document_id
        for entry in entries
        if _matches_title(value, named[1] if named else None, entry.title)
    }
    if not document_ids:
        return CatalogSelection([] if named else excerpts, missing=named is not None)
    return CatalogSelection([item for item in excerpts if item.document_id in document_ids])


def _matches_title(question: str, target: str | None, title: str) -> bool:
    name = normalize(title)
    if not name:
        return False
    if f" {name} " in f" {question} ":
        return True
    if target is None:
        return False
    target = target.removesuffix(" pdf").strip()
    return bool(target and f" {target} " in f" {name} ")


def catalog_entries(excerpts: Sequence[EvidenceChunk]) -> list[EvidenceChunk]:
    by_document: dict[UUID, EvidenceChunk] = {}
    for item in excerpts:
        by_document.setdefault(item.document_id, item)
    return list(by_document.values())
