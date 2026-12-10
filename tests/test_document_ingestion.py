from __future__ import annotations

from io import BytesIO

import pytest
from pypdf import PdfReader, PdfWriter

from ops_agent.ingestion import IngestionFailureError, extract_pdf
from ops_agent.sample_corpus import EXAMPLES, SAMPLE_TITLES


def _pdf(writer: PdfWriter) -> bytes:
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def test_invalid_and_blank_pdfs_have_distinct_codes() -> None:
    with pytest.raises(IngestionFailureError) as invalid:
        extract_pdf(b"%PDF-1.4\nbroken")
    assert invalid.value.code == "invalid_pdf"
    writer = PdfWriter()
    writer.add_blank_page(600, 800)
    with pytest.raises(IngestionFailureError) as blank:
        extract_pdf(_pdf(writer))
    assert blank.value.code == "no_text"


def test_encrypted_pdf_rejected_and_blank_page_preserved() -> None:
    writer = PdfWriter()
    writer.add_blank_page(600, 800)
    reader = PdfReader(EXAMPLES / "devoluciones.pdf")
    writer.add_page(reader.pages[1])
    extracted = extract_pdf(_pdf(writer)).pages
    assert extracted[0].page == 1 and not extracted[0].text
    assert extracted[1].page == 2 and "15 dias naturales" in extracted[1].text
    writer.encrypt("test-password")
    with pytest.raises(IngestionFailureError) as encrypted:
        extract_pdf(_pdf(writer))
    assert encrypted.value.code == "encrypted_pdf"


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("entregas.pdf", [(2, "dos intentos"), (3, "24 horas"), (4, "SHP-1042")]),
        ("incidencias.pdf", [(2, "dos fotos"), (3, "dos horas")]),
        ("devoluciones.pdf", [(2, "15 dias naturales")]),
    ],
)
def test_corpus_facts_on_physical_pages(name: str, expected: list[tuple[int, str]]) -> None:
    assert name in SAMPLE_TITLES
    pages = extract_pdf((EXAMPLES / name).read_bytes()).pages
    assert [page.page for page in pages] == [1, 2, 3, 4]
    for physical_page, term in expected:
        assert term in " ".join(pages[physical_page - 1].text.split())
