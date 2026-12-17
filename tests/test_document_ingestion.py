from __future__ import annotations

from io import BytesIO
from typing import Any

import pytest
from pypdf import PdfReader, PdfWriter

from ops_agent.ingestion import IngestionFailureError, extract_pdf, process_document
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


@pytest.mark.parametrize(
    ("pages", "expected"),
    [(61, "page_limit"), (1, "text_limit")],
)
def test_extraction_limits_have_specific_codes(
    monkeypatch: pytest.MonkeyPatch, pages: int, expected: str
) -> None:
    class Page:
        def extract_text(self) -> str:
            return "x" * (160_001 if pages == 1 else 1)

    class Reader:
        is_encrypted = False

        def __init__(self, _payload: BytesIO, *, strict: bool) -> None:
            self.pages = [Page() for _ in range(pages)]

    monkeypatch.setattr("ops_agent.pdf_extract.PdfReader", Reader)
    with pytest.raises(IngestionFailureError) as failure:
        extract_pdf(b"%PDF-test")
    assert failure.value.code == expected


def test_chunk_limit_is_not_reported_as_invalid_pdf(monkeypatch: pytest.MonkeyPatch) -> None:
    def too_many(_pages: object) -> None:
        raise ValueError("Too many chunks")

    monkeypatch.setattr("ops_agent.pdf_extract.chunk_document", too_many)
    with pytest.raises(IngestionFailureError) as failure:
        extract_pdf((EXAMPLES / "devoluciones.pdf").read_bytes())
    assert failure.value.code == "chunk_limit"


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
        ("entregas-v2.pdf", [(2, "dos intentos"), (3, "24 horas"), (2, "SHP-1042")]),
        ("incidencias-v2.pdf", [(2, "dos fotos"), (3, "dos horas")]),
        ("devoluciones-v2.pdf", [(2, "15 días naturales"), (5, "reembolso")]),
    ],
)
def test_corpus_facts_on_physical_pages(name: str, expected: list[tuple[int, str]]) -> None:
    assert any(key.replace("-v2", "") == name.replace("-v2", "") for key in SAMPLE_TITLES)
    pages = extract_pdf((EXAMPLES / name).read_bytes()).pages
    assert [page.page for page in pages] == list(range(1, 6 if "-v2" in name else 5))
    for physical_page, term in expected:
        assert term in " ".join(pages[physical_page - 1].text.split())


class _FakeStore:
    def __init__(self, pdf: bytes, lease: dict[str, Any] | None) -> None:
        self._pdf = pdf
        self._lease = lease
        self.finished: dict[str, Any] = {}

    async def download(self, _path: str, _max_bytes: int) -> bytes:
        return self._pdf

    async def rpc(self, name: str, **kwargs: object) -> dict[str, Any]:
        if name == "claim_ingestion":
            return self._lease  # type: ignore[return-value]
        if name == "finish_ingestion":
            self.finished = dict(kwargs)
            return {}
        raise AssertionError(name)


class _FakeEmbeddings:
    async def embed(self, texts: list[str], **_kwargs: object) -> list[list[float]]:
        return [[0.1] * 1536 for _ in texts]


@pytest.mark.asyncio
async def test_process_document_claims_and_finishes_ingestion() -> None:
    pdf = (EXAMPLES / "devoluciones.pdf").read_bytes()
    doc_id = "11111111-1111-1111-1111-111111111111"
    lease = {
        "id": doc_id,
        "storage_path": "x/y.pdf",
        "lease_id": "lease-1",
        "size_bytes": len(pdf),
        "sample_sha256": None,
    }
    store = _FakeStore(pdf, lease)
    assert await process_document(store, _FakeEmbeddings(), doc_id)  # type: ignore[arg-type]
    assert store.finished["p_error"] is None
    assert store.finished["p_lease"] == "lease-1"
    assert {page["page"] for page in store.finished["p_pages"]} == {1, 2, 3, 4}


@pytest.mark.asyncio
async def test_process_document_without_lease_does_nothing() -> None:
    store = _FakeStore(b"", None)
    assert not await process_document(store, _FakeEmbeddings(), "doc")  # type: ignore[arg-type]
    assert store.finished == {}


def test_mvp_fixture_pages() -> None:
    from mvp_cases import FACTS, fixture_pdf

    for key, (number, fact) in FACTS.items():
        pages = extract_pdf(fixture_pdf(key)).pages
        assert pages[number - 1].text.strip() == fact
