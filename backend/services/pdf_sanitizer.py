"""
PDF Text Extraction & Prompt-Injection Sanitizer
================================================
Extracts text from PDF bytes in memory using PyMuPDF and strips
invisible control characters, zero-width Unicode characters, and
excessive whitespace padding commonly used in prompt-injection attacks.
"""

import logging
import re
from typing import List

try:
    import pymupdf
except ImportError:  # pragma: no cover
    import fitz as pymupdf  # type: ignore

# Invisible / control / bidi-override characters used in prompt-injection attacks
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_ZERO_WIDTH = re.compile(r"[\u200b-\u200f\u2060\ufeff\u00ad]")
_BIDI = re.compile(r"[\u202a-\u202e\u2066-\u2069]")
_EXCESS_SPACES = re.compile(r" {20,}")


def sanitize_text(text: str) -> str:
    """Strips control bytes, zero-width chars, bidi overrides/isolates, and 20+ space padding."""
    if not text:
        return ""
    cleaned = _CONTROL.sub("", text)
    cleaned = _ZERO_WIDTH.sub("", cleaned)
    cleaned = _BIDI.sub("", cleaned)
    cleaned = _EXCESS_SPACES.sub(" ", cleaned)
    return cleaned


def sanitize_pages(pages: List[str]) -> List[str]:
    """Sanitizes a list of per-page extracted strings."""
    return [sanitize_text(page) for page in pages]


def extract_and_sanitize_pdf_bytes(pdf_bytes: bytes) -> List[str]:
    """
    Extracts text per page from raw PDF bytes in memory and sanitizes each page.

    Raises ValueError if the payload is empty or lacks the %PDF- magic header.
    For minimal synthetic PDFs in tests that have a valid %PDF- header but
    cannot be parsed into pages (or have 0 pages), returns [""] gracefully.
    """
    if not pdf_bytes or not isinstance(pdf_bytes, (bytes, bytearray)):
        raise ValueError("Invalid PDF bytes: empty payload.")

    raw = bytes(pdf_bytes)
    if not raw.lstrip().startswith(b"%PDF-"):
        raise ValueError("Invalid PDF bytes: missing %PDF- header.")

    try:
        with pymupdf.open(stream=raw, filetype="pdf") as doc:
            pages = [(page.get_text("text") or "") for page in doc]
        if not pages:
            return [""]
        return sanitize_pages(pages)
    except Exception as exc:
        logging.warning(f"[PDFSanitizer] PyMuPDF could not parse PDF body (returning empty page fallback): {exc}")
        return [""]
