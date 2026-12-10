"""Genera PDFs de texto seleccionable sin depender de un autor de PDF remoto."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).parent
OUT = Path(__file__).parents[2] / "src" / "ops_agent" / "web" / "static" / "examples"


def pdf_for(title: str, pages: list[str], destination: Path) -> None:
    objects: list[bytes] = []
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    page_refs = " ".join(f"{4 + i * 2} 0 R" for i in range(len(pages))).encode()
    objects.append(
        b"<< /Type /Pages /Kids [" + page_refs + b"] /Count " + str(len(pages)).encode() + b" >>"
    )
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for index, text in enumerate(pages, start=1):
        page_obj = 4 + (index - 1) * 2
        content_obj = page_obj + 1
        page = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_obj} 0 R >>"
        )
        objects.append(page.encode())
        lines = [
            title,
            "Version 1.0 - 9 de diciembre de 2026",
            f"Pagina {index}",
            *re.findall(r".{1,86}(?:\s|$)", text),
        ]
        commands = [b"BT", b"/F1 12 Tf", b"72 740 Td"]
        for line in lines:
            safe = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            commands.append(f"({safe}) Tj".encode())
            commands.append(b"0 -24 Td")
        commands.append(b"ET")
        stream = b"\n".join(commands)
        objects.append(
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"
        )
    body = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, obj in enumerate(objects, start=1):
        offsets.append(len(body))
        body.extend(f"{number} 0 obj\n".encode())
        body.extend(obj)
        body.extend(b"\nendobj\n")
    xref = len(body)
    body.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    body.extend(b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets[1:]))
    body.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(body)


def main() -> None:
    for source in ROOT.glob("*.md"):
        if source.name == "README.md":
            continue
        text = source.read_text(encoding="utf-8")
        parts = re.split(r"(?=Pagina [1-4]:)", text)
        pages = [part.strip() for part in parts if part.strip() and not part.startswith("#")]
        while len(pages) < 4:
            pages.append("Contenido de prueba.")
        pdf_for(source.stem.replace("-", " ").title(), pages[:4], OUT / f"{source.stem}.pdf")


if __name__ == "__main__":
    main()
