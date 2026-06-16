"""Hand-written single-page PDFs with a real text layer for pipeline tests.

pypdf cannot author text PDFs, so we emit minimal valid PDF syntax directly: one
page, Helvetica, one text-showing operator per line. ``pypdf.PdfReader`` extracts the
lines back verbatim (asserted in ``test_fixture.py``), which is exactly what the
pipeline's quote-verification depends on.
"""
from __future__ import annotations

import io

from pypdf import PdfReader


def make_pdf(lines: list[str]) -> bytes:
    """Build a one-page PDF whose text layer is ``lines`` (one per visual row)."""
    parts = ["BT", "/F1 12 Tf", "72 720 Td"]
    for i, line in enumerate(lines):
        escaped = line.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
        if i:
            parts.append("0 -16 Td")
        parts.append(f"({escaped}) Tj")
    parts.append("ET")
    content = "\n".join(parts).encode("latin-1")

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]

    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n")
    offsets: list[int] = []
    for i, body in enumerate(objects, start=1):
        offsets.append(buf.tell())
        buf.write(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    xref_pos = buf.tell()
    size = len(objects) + 1
    buf.write(f"xref\n0 {size}\n".encode())
    buf.write(b"0000000000 65535 f \n")
    for off in offsets:
        buf.write(f"{off:010d} 00000 n \n".encode())
    buf.write(b"trailer\n<< /Size " + str(size).encode() + b" /Root 1 0 R >>\n")
    buf.write(b"startxref\n" + str(xref_pos).encode() + b"\n%%EOF")
    return buf.getvalue()


def empty_pdf() -> bytes:
    """A valid single blank page with no text-showing operators (empty text layer)."""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>",
    ]
    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n")
    offsets: list[int] = []
    for i, body in enumerate(objects, start=1):
        offsets.append(buf.tell())
        buf.write(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    xref_pos = buf.tell()
    size = len(objects) + 1
    buf.write(f"xref\n0 {size}\n".encode())
    buf.write(b"0000000000 65535 f \n")
    for off in offsets:
        buf.write(f"{off:010d} 00000 n \n".encode())
    buf.write(b"trailer\n<< /Size " + str(size).encode() + b" /Root 1 0 R >>\n")
    buf.write(b"startxref\n" + str(xref_pos).encode() + b"\n%%EOF")
    return buf.getvalue()


def extract_text(pdf_bytes: bytes) -> str:
    """Concatenate the text layer of every page (test convenience)."""
    reader = PdfReader(io.BytesIO(pdf_bytes))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


# A canonical factsheet-ish text layer reused across pipeline tests. The numbers here
# match the queued ReturnsGrid/identity fixtures so quote verification passes.
ATLAS_LINES = [
    "Atlas Global Opportunities Fund Ltd",
    "Class A  USD  Strategy: Global Macro",
    "Management Fee 1.75%   Incentive Fee 20%",
    "Jan 2026: 1.24%   Feb 2026: (0.50)%   YTD 0.73%",
]
ATLAS_PDF = make_pdf(ATLAS_LINES)
