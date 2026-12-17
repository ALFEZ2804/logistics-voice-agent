"""Identidad y preguntas del corpus de ejemplo compartidas por API e ingesta."""

import os
from pathlib import Path

EXAMPLES = Path(__file__).parent / "web" / "static" / "examples"
SAMPLE_TITLES = {
    "entregas.pdf": "Rutas del Prado · Entregas y reprogramación",
    "incidencias.pdf": "Rutas del Prado · Incidencias y escalado",
    "devoluciones.pdf": "Rutas del Prado · Devoluciones",
}
if os.getenv("DOCUMENT_SAMPLE_VERSION", "v1").strip() == "v2":
    SAMPLE_TITLES = {key.replace(".pdf", "-v2.pdf"): title for key, title in SAMPLE_TITLES.items()}

SAMPLE_QUESTIONS = [
    "How many delivery attempts does Rutas del Prado make?",
    "What documents are required for incident INC-DAN-02, and how quickly is it escalated?",
    "What is the deadline for requesting a return?",
]


def sample_manifest() -> dict[str, object]:
    return {
        "title": "Fictional logistics sample",
        "documents": [{"sample_key": key, "title": title} for key, title in SAMPLE_TITLES.items()],
        "questions": SAMPLE_QUESTIONS,
    }
