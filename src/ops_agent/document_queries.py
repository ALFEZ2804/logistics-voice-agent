"""Reconoce consultas sobre el catálogo y referencias a títulos."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from .models import EvidenceChunk

CatalogIntent = Literal["inventory", "overview", "recent", "recent_detail"]
_PAGE = re.compile(r"\b(?:pagina|pag|page)\s+\d+")
_ALL_DOCUMENTS = re.compile(
    r"\b(?:todos (?:los|mis) (?:documentos|archivos|pdfs)|"
    r"(?:los|mis) (?:documentos|archivos) que he subido|"
    r"all (?:the |my )?(?:documents|files))\b"
)
_INVENTORY = re.compile(
    r"\b(?:(?:que|cuales|cuantos) (?:documentos|archivos|pdfs) "
    r"(?:(?:tienes|tenemos|hay|tengo|he subido)(?: disponibles)?|disponibles)"
    r"|(?:cuantos) (?:documentos|archivos|pdfs)"
    r"|(?:lista|listame|enumera) (?:los |mis )?(?:documentos|archivos|pdfs)"
    r"|(?:what|which|how many) (?:documents|files)(?: do you have| are available)"
    r"|list (?:the |my )?(?:documents|files))\b"
)
_OVERVIEW = re.compile(
    r"\b(?:resum\w*|summari\w*|overview|de que (?:van|va|tratan|trata|hablan|habla)"
    r"|sobre que (?:van|va|trata|tratan)|que contiene(?:n)? (?:los|mis|el|este|ese) "
    r"(?:documentos?|archivos?|pdfs?)"
    r"|hablame de (?:los|mis|el) (?:documentos|archivos|documento|archivo)"
    r"|what (?:are|is) .{1,100} about|what (?:do|does) .{1,100} (?:cover|contain))\b"
)
_RECENT = re.compile(
    r"\b(?:acabo de subir|recien subido|ultimo (?:documento|archivo|pdf)"
    r"|just uploaded|most recent (?:document|file)|latest (?:document|file))\b"
)
_NAMED = re.compile(r"\b(?:llamad[oa]|titulad[oa]|named|called|titled) (.+)$")
_FOLLOWUP = re.compile(
    r"^(?:y\b|and\b|entonces\b|cuanto\b|cuando\b|que hay de\b|"
    r"what about\b|how about\b|what if\b|how (?:many|long)\b)"
    r"|\b(?:lo de antes|que te pregunte antes|the earlier (?:one|question)|"
    r"(?:ese|este) (?:documento|archivo)|that (?:document|file|policy))\b"
)


def normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return " ".join(
        re.findall(
            r"[^\W_]+", "".join(char for char in decomposed if not unicodedata.combining(char))
        )
    )


def catalog_intent(question: str) -> CatalogIntent | None:
    value = normalize(question)
    if _PAGE.search(value) and not _RECENT.search(value):
        return None
    if _OVERVIEW.search(value):
        return "recent" if _RECENT.search(value) else "overview"
    if _INVENTORY.search(value):
        return "inventory"
    if _RECENT.search(value):
        return "recent_detail"
    return None


def contextual_query(question: str, previous: str) -> str:
    if previous and len(question.split()) <= 14 and _FOLLOWUP.search(normalize(question)):
        return f"{previous[:650]} {question}"
    return question


@dataclass(frozen=True)
class CatalogSelection:
    excerpts: list[EvidenceChunk]
    missing: bool = False


def select_catalog(
    question: str, intent: CatalogIntent, excerpts: list[EvidenceChunk]
) -> CatalogSelection:
    if not excerpts or intent == "inventory":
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
