"""Hechos de la página 2 de los PDF ficticios, compartidos por las pruebas A y B."""

import re
from dataclasses import dataclass

from ops_agent.models import Language
from ops_agent.sample_corpus import SAMPLE_TITLES

DELIVERIES, INCIDENTS, RETURNS = SAMPLE_TITLES


@dataclass(frozen=True)
class Case:
    question: str
    language: Language
    pdf: str
    fact: str
    scripted: str

    def check(self, spoken: str, pages: list[tuple[str, int]]) -> None:
        assert re.search(self.fact, spoken, re.I), spoken
        assert not re.search(
            r"no encuentro|can't find|no puedo consultar|no he podido completar|couldn't complete",
            spoken,
            re.I,
        ), spoken
        assert (self.pdf, 2) in pages, pages


ATTEMPTS = r"\b(dos|2) intentos\b"
DEADLINE = r"\b(15|quince) días naturales\b.*entrega"
CASES = (
    Case(
        "¿Cuántos intentos de entrega se realizan?",
        Language.ES,
        DELIVERIES,
        ATTEMPTS,
        "Se realizan dos intentos de entrega.",
    ),
    Case(
        "Hola, ¿cuál es el plazo de devolución?",
        Language.ES,
        RETURNS,
        DEADLINE,
        "Son 15 días naturales desde la entrega.",
    ),
    Case(
        "How many delivery attempts does Rutas del Prado make?",
        Language.EN,
        DELIVERIES,
        r"\b(two|2) (delivery )?attempts\b",
        "They make two delivery attempts.",
    ),
    Case(
        "¿Cuántas veces intentan entregar mi paquete?",
        Language.ES,
        DELIVERIES,
        ATTEMPTS,
        "Hay dos intentos de entrega.",
    ),
    Case(
        "¿Cuántas fotos exige INC-DAN-02?",
        Language.ES,
        INCIDENTS,
        r"\b(dos|2) fotos\b",
        "Se requieren dos fotos.",
    ),
    Case(
        "When can I request a return?",
        Language.EN,
        RETURNS,
        r"\b(15|fifteen) calendar days\b.*delivery",
        "Within 15 calendar days of delivery.",
    ),
)
