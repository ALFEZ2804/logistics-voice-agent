"""Identidad y preguntas del corpus de ejemplo compartidas por API e ingesta."""

from pathlib import Path

EXAMPLES = Path(__file__).parent / "web" / "static" / "examples"
SAMPLE_TITLES = {
    "entregas.pdf": "Rutas del Prado · Entregas y reprogramación",
    "incidencias.pdf": "Rutas del Prado · Incidencias y escalado",
    "devoluciones.pdf": "Rutas del Prado · Devoluciones",
}
SAMPLE_QUESTIONS = [
    "¿Cuántos intentos de entrega hace Rutas del Prado?",
    "¿Qué documentación exige la incidencia INC-DAN-02 y en cuánto tiempo se escala?",
    "¿Cuál es el plazo para solicitar una devolución?",
]


def sample_manifest() -> dict[str, object]:
    return {
        "title": "Ejemplo de logística ficticia",
        "documents": [{"sample_key": key, "title": title} for key, title in SAMPLE_TITLES.items()],
        "questions": SAMPLE_QUESTIONS,
    }
