"""Genera PDFs de texto seleccionable sin depender de un autor de PDF remoto."""

from __future__ import annotations

import textwrap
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
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    for index, text in enumerate(pages, start=1):
        page_obj = 4 + (index - 1) * 2
        content_obj = page_obj + 1
        page = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_obj} 0 R >>"
        )
        objects.append(page.encode())
        heading, first, second, note = text.split("\n\n")
        label, example = note.split(" | ")
        commands = [
            b"0.09 0.1 0.12 rg 0 680 612 112 re f",
            b"1 0.48 0.14 rg 0 675 612 5 re f",
            b"1 0.96 0.91 rg 50 114 512 174 re f",
            b"1 0.48 0.14 rg 50 114 4 174 re f",
        ]

        def line(value: str, x: int, y: int, size: int, color: str = "0.12 0.14 0.17") -> None:
            safe = value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            commands.append(f"{color} rg BT /F1 {size} Tf {x} {y} Td ({safe}) Tj ET".encode("cp1252"))

        line("RUTAS DEL PRADO    /    OPERACIONES", 50, 752, 11, "1 0.65 0.37")
        line(title, 50, 706, 26, "1 1 1")
        line(f"{index:02}   /   {len(pages):02}", 510, 752, 11, "1 1 1")
        line(heading, 50, 618, 23)
        y = 565
        for paragraph in (first, second):
            for row in textwrap.wrap(paragraph, width=76):
                line(row, 50, y, 13)
                y -= 21
            y -= 18
        if y < 285:
            raise ValueError(heading)
        line(label.upper(), 72, 254, 11, "0.6 0.24 0.05")
        for offset, row in enumerate(textwrap.wrap(example, width=72)):
            if offset >= 6:
                raise ValueError(label)
            line(row, 72, 225 - offset * 19, 12)
        line("GUÍA INTERNA   /   EMPRESA FICTICIA   ·   EDICIÓN  2.0", 50, 58, 10, "0.34 0.36 0.4")
        line(f"Pág. {index}", 517, 58, 10)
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
        title, *pages = text.strip().split("\n\n## ")
        pdf_for(title.removeprefix("# "), pages, OUT / f"{source.stem}-v2.pdf")


if __name__ == "__main__":
    main()
