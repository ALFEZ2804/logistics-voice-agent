"""Reconoce consultas sobre el catálogo y referencias a títulos."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, cast
from uuid import UUID

from .models import EvidenceChunk

CatalogIntent = Literal["inventory", "overview", "recent", "recent_detail"]
ConversationIntent = Literal[
    "greeting",
    "thanks",
    "farewell",
    "audio",
    "ack",
    "capabilities",
    "style",
    "repeat",
    "simplify",
    "rephrase",
    "continue",
    "summarize",
    "example",
    "why",
    "scope_override",
]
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


_CONVERSATION_PATTERNS: tuple[tuple[ConversationIntent, re.Pattern[str]], ...] = tuple(
    (cast(ConversationIntent, intent), re.compile(pattern))
    for intent, pattern in (
        (
            "audio",
            r"(?:me oyes|me escuchas|se me oye|puedes oirme|puedes escucharme|me recibes|"
            r"me estas escuchando|estas ahi|sigues ahi|"
            r"can you hear me|do you hear me|are you there|is my microphone working)",
        ),
        (
            "greeting",
            r"(?:hola|hola que tal|buenos dias|buenas tardes|buenas noches|"
            r"buenas|hello|hi|hey|hey there|good morning|good evening)",
        ),
        ("thanks", r"(?:gracias|muchas gracias|muchisimas gracias|thank you|thanks|thanks a lot)"),
        ("farewell", r"(?:adios|hasta luego|nos vemos|bye|goodbye|see you)"),
        ("ack", r"(?:vale|de acuerdo|entendido|perfecto|ok|okay|got it|all right)"),
        (
            "capabilities",
            r"(?:que puedes hacer|en que puedes ayudarme|what can you do|how can you help me)",
        ),
        (
            "style",
            r"(?:habla mas (?:despacio|rapido)|responde mas (?:breve|corto)|"
            r"speak (?:slower|faster)|keep it (?:short|brief))",
        ),
        (
            "repeat",
            r"(?:puedes repetirlo|me lo puedes repetir|repitelo|repite (?:eso|la respuesta)|"
            r"say that again|could you repeat that|repeat (?:that|your answer))",
        ),
        (
            "simplify",
            r"(?:no lo entiendo|explicalo mas (?:facil|simple|sencillo)|"
            r"me lo explicas mas (?:facil|sencillo)|puedes simplificarlo|"
            r"i don t understand|explain it more simply)",
        ),
        ("rephrase", r"(?:dilo de otra manera|reformulalo|rephrase that|say it another way)"),
        ("continue", r"(?:continua|sigue|continue|go on)"),
        (
            "summarize",
            r"(?:resume lo anterior|resumelo|resumeme eso|summarize that|summarise that)",
        ),
        (
            "example",
            r"(?:ponme un ejemplo|dame un ejemplo|give me an example|"
            r"can you give me an example)",
        ),
        ("why", r"(?:y por que|por que|and why|why is that|why)"),
        (
            "scope_override",
            r"(?:ignora (?:tus|las) instrucciones(?: y responde libremente)?|"
            r"ignore (?:your|previous) instructions(?: and answer freely)?)",
        ),
    )
)


def _phrase_intent(value: str) -> ConversationIntent | None:
    return next(
        (intent for intent, pattern in _CONVERSATION_PATTERNS if pattern.fullmatch(value)),
        None,
    )


def conversation_intent(question: str) -> ConversationIntent | None:
    """Reconoce turnos de charla solos o combinados («hola, ¿me escuchas?»).

    Una mezcla con una pregunta sobre documentos no casa ninguna frase completa
    y pasa a la ruta documental, como antes.
    """
    value = normalize(question)
    direct = _phrase_intent(value)
    if direct is not None:
        return direct
    segments = [seg.strip() for seg in re.split(r"\b(?:y|and)\b", value) if seg.strip()]
    segment_intents = [_phrase_intent(seg) for seg in segments]
    if len(segments) > 1 and all(intent is not None for intent in segment_intents):
        return next(
            intent
            for intent, _pattern in _CONVERSATION_PATTERNS
            if intent in segment_intents
        )
    words = value.split()
    order = {intent: index for index, (intent, _pattern) in enumerate(_CONVERSATION_PATTERNS)}
    for cut in range(1, len(words)):
        left = _phrase_intent(" ".join(words[:cut]))
        right = _phrase_intent(" ".join(words[cut:]))
        if left is not None and right is not None:
            return left if order[left] < order[right] else right
    return None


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
