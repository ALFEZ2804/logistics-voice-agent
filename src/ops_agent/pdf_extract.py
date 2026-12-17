"""Extracción de PDF en un proceso aislado de FastAPI y Supabase."""

from __future__ import annotations

import asyncio
import io
import json
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from .rag.documents import DocumentPage, chunk_document

MAX_PDF_BYTES = 10 * 1024 * 1024
MAX_PDF_PAGES = 60
MAX_EXTRACTED_CHARS = 160_000
_SOURCE_ROOT = str(Path(__file__).resolve().parents[1])


class IngestionFailureError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ExtractedDocument:
    pages: list[DocumentPage]


def extract_pdf(payload: bytes) -> ExtractedDocument:
    """Extrae texto seleccionable en un hilo/proceso separado por el llamador."""
    if len(payload) > MAX_PDF_BYTES:
        raise IngestionFailureError("document_too_large", "El PDF supera 10 MiB.")
    if not payload.startswith(b"%PDF-"):
        raise IngestionFailureError("invalid_pdf", "El archivo no es un PDF válido.")
    try:
        reader = PdfReader(io.BytesIO(payload), strict=True)
        if reader.is_encrypted:
            raise IngestionFailureError("encrypted_pdf", "Los PDF cifrados no están admitidos.")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise IngestionFailureError("page_limit", "El PDF supera las 60 páginas.")
        pages: list[DocumentPage] = []
        total = 0
        for number, page in enumerate(reader.pages, start=1):
            text = page.extract_text() or ""
            total += len(text)
            if total > MAX_EXTRACTED_CHARS:
                raise IngestionFailureError(
                    "text_limit", "El texto extraído supera los 160 000 caracteres."
                )
            pages.append(DocumentPage(page=number, text=text))
        if not any(page.text.strip() for page in pages):
            raise IngestionFailureError("no_text", "El PDF no contiene texto seleccionable.")
        try:
            chunks = chunk_document(pages)
        except ValueError as exc:
            raise IngestionFailureError(
                "chunk_limit", "El PDF produce más de 512 fragmentos de texto."
            ) from exc
        if not chunks:
            raise IngestionFailureError("no_text", "El PDF no contiene texto seleccionable.")
        return ExtractedDocument(pages)
    except (
        PyPdfError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        RecursionError,
        OSError,
    ) as exc:
        raise IngestionFailureError("invalid_pdf", "No se pudo leer el PDF.") from exc


async def extract_in_subprocess(pdf: bytes) -> ExtractedDocument:
    # Los límites también aplican a PDF que se expanden mucho al descomprimirse.
    # Vercel añade rutas al intérprete que no hereda el subproceso.
    paths = [_SOURCE_ROOT, *sys.path]
    keep = ("PATH", "SYSTEMROOT", "LD_LIBRARY_PATH")
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "ops_agent.pdf_extract",
        env={
            **{k: os.environ[k] for k in keep if k in os.environ},
            "PYTHONPATH": os.pathsep.join(paths),
            "PYTHONUTF8": "1",
        },
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(pdf), timeout=20)
    except TimeoutError as exc:
        raise IngestionFailureError(
            "processing_timeout", "La extracción del PDF ha superado el tiempo disponible."
        ) from exc
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    if process.returncode:
        raise IngestionFailureError("ingestion_unavailable", "El extractor no está disponible.")
    result = json.loads(output)
    if "error" in result:
        raise IngestionFailureError(result["error"], result["message"])
    return ExtractedDocument([DocumentPage(**page) for page in result["pages"]])


def _extract_main() -> None:
    try:
        extracted = extract_pdf(sys.stdin.buffer.read(MAX_PDF_BYTES + 1))
    except IngestionFailureError as exc:
        print(json.dumps({"error": exc.code, "message": str(exc)}))
    else:
        print(json.dumps({"pages": [asdict(page) for page in extracted.pages]}))


if __name__ == "__main__":
    _extract_main()
