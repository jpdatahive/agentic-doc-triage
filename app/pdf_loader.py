"""Real PDF ingestion using pdfplumber with SHA-256 hashing."""

from __future__ import annotations

import hashlib
import io
from pathlib import Path

import pdfplumber


def _format_table(table: list[list[str | None]]) -> str:
    """Format a pdfplumber extracted table as pipe-delimited rows."""
    lines: list[str] = []
    for row in table:
        if not row:
            continue
        cells = [(cell or "").replace("\n", " ").strip() for cell in row]
        if any(cells):
            lines.append(" | ".join(cells))
    return "\n".join(lines)


def load_pdf(path_or_bytes: Path | str | bytes) -> tuple[str, str]:
    """Extract text and formatted tables from a PDF and compute its SHA-256 hash.

    Returns ``(raw_text, file_hash)``.
    - Scanned / image-only PDFs with no extractable text return ``("", file_hash)``
      without raising so downstream validation routes them via ``MISSING_*``.
    - Corrupted or non-PDF inputs raise ``ValueError``.
    """
    if isinstance(path_or_bytes, (str, Path)):
        pdf_path = Path(path_or_bytes)
        if not pdf_path.exists():
            raise FileNotFoundError(f"PDF file not found: {pdf_path}")
        raw_bytes = pdf_path.read_bytes()
    elif isinstance(path_or_bytes, (bytes, bytearray)):
        raw_bytes = bytes(path_or_bytes)
    else:
        raise ValueError(f"Unsupported PDF input type: {type(path_or_bytes).__name__}")

    if not raw_bytes or not raw_bytes.lstrip().startswith(b"%PDF"):
        raise ValueError("Invalid PDF file: missing %PDF header.")

    file_hash = hashlib.sha256(raw_bytes).hexdigest()

    pages_text: list[str] = []
    try:
        with pdfplumber.open(io.BytesIO(raw_bytes)) as pdf:
            for page in pdf.pages:
                text = (page.extract_text() or "").strip()
                tables = page.extract_tables() or []
                formatted_tables = [
                    _format_table(tbl) for tbl in tables if tbl and _format_table(tbl)
                ]

                parts: list[str] = []
                if text:
                    parts.append(text)
                for tbl_str in formatted_tables:
                    parts.append(f"[TABLE]\n{tbl_str}\n[/TABLE]")

                if parts:
                    pages_text.append("\n\n".join(parts))
    except Exception as exc:
        raise ValueError(f"Failed to parse PDF file: {exc}") from exc

    return "\n\n".join(pages_text).strip(), file_hash
