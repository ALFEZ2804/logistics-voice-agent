"""Contratos compartidos por la API documental y el proceso de ingesta."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class DocumentStatus(StrEnum):
    AWAITING_UPLOAD = "awaiting_upload"
    QUEUED = "queued"
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"
    DELETING = "deleting"


class CallSource(StrEnum):
    SAMPLE = "sample"
    LIBRARY = "library"


class StudyMode(StrEnum):
    ASK = "ask"
    TUTOR = "tutor"
    EXAM = "exam"


class Language(StrEnum):
    ES = "es"
    EN = "en"


class DocumentError(RuntimeError):
    def __init__(
        self, code: str, message: str, status: int, *, retry_after: int | None = None
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.retry_after = retry_after


class DocumentReservation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: UUID
    title: str = Field(min_length=1, max_length=120)
    size_bytes: int = Field(gt=0, le=10 * 1024 * 1024, strict=True)


class CallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: CallSource
    document_ids: list[UUID] | None = None
    mode: StudyMode = StudyMode.ASK
    language: Language = Language.ES

    @model_validator(mode="after")
    def valid_selection(self) -> CallRequest:
        if self.mode != StudyMode.ASK:
            raise ValueError("Solo se admiten consultas documentales.")
        ids = self.document_ids
        if ids is not None and (
            self.source == CallSource.SAMPLE or not 1 <= len(ids) <= 20 or len(set(ids)) != len(ids)
        ):
            raise ValueError("Selecciona entre uno y veinte documentos distintos de tu biblioteca.")
        return self


class CallClaim(BaseModel):
    identity: str
    mode: StudyMode
    language: Language


class DocumentSummary(BaseModel):
    id: UUID
    title: str
    status: DocumentStatus
    error_code: str | None = None
    created_at: datetime
    expires_at: datetime | None = None


class Citation(BaseModel):
    id: str
    title: str
    document_id: UUID
    page: int = Field(ge=1)


class EvidenceChunk(BaseModel):
    id: str
    title: str
    document_id: UUID
    page: int = Field(ge=1)
    text: str
    sample_key: str | None = None
    lexical_score: float = 0.0
    semantic_score: float = 0.0


__all__ = [
    "CallRequest",
    "CallSource",
    "Citation",
    "DocumentReservation",
    "DocumentStatus",
    "DocumentSummary",
    "EvidenceChunk",
    "Language",
    "StudyMode",
]
