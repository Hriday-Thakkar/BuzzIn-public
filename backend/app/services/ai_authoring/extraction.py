"""
Source text extraction (spec D3): .txt / .md / .pdf / .pptx / .docx bytes (or pasted text)
-> clean text.

No network access. Limits are enforced here; the router maps these errors to 413/422.
"""

from __future__ import annotations

import io
import re
import unicodedata
import zipfile
from xml.etree import ElementTree as ET

from ...common.exceptions import PayloadTooLargeError
from .errors import InvalidSourceError

MIN_INPUT_CHARS = 50
TEXT_EXTENSIONS = (".txt", ".md", ".markdown")
SUPPORTED_MESSAGE = "Upload a .pdf, .pptx, .docx, .md or .txt file."
# An Office file is a zip of XML: bound what we are willing to unpack.
MAX_ZIP_ENTRIES = 5000
MAX_XML_BYTES = 20 * 1024 * 1024  # one XML part, uncompressed
MAX_TOTAL_XML_BYTES = 60 * 1024 * 1024  # everything we read from one file

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f​-‏  ﻿]")
_SPACES = re.compile(r"[^\S\n]+")
_BLANK_LINES = re.compile(r"\n{3,}")


def clean_text(raw: str, *, max_chars: int) -> str:
    """Strip control characters, normalise whitespace, enforce the length limits."""
    text = raw.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    text = _CONTROL.sub("", text)
    text = unicodedata.normalize("NFC", text)
    text = _SPACES.sub(" ", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    text = _BLANK_LINES.sub("\n\n", text).strip()
    if len(text) < MIN_INPUT_CHARS:
        raise InvalidSourceError(
            f"The source text is too short. Provide at least {MIN_INPUT_CHARS} characters."
        )
    if len(text) > max_chars:
        raise PayloadTooLargeError(
            f"The source text is too long ({len(text):,} characters; the limit is "
            f"{max_chars:,}). Shorten it or split it into parts."
        )
    return text


def _decode_text_file(data: bytes) -> str:
    if b"\x00" in data:
        raise InvalidSourceError(
            f"That file looks binary, not text. {SUPPORTED_MESSAGE}"
        )
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise InvalidSourceError(
            "The file is not valid UTF-8 text. Save it as UTF-8 and try again."
        ) from None


def _extract_pdf(data: bytes, *, max_pages: int) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    if not data.startswith(b"%PDF-"):
        raise InvalidSourceError("That file is not a valid PDF.")
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise InvalidSourceError(
                "That PDF is encrypted or password protected. Remove the protection "
                "and upload it again."
            )
        pages = len(reader.pages)
        if pages > max_pages:
            raise PayloadTooLargeError(
                f"That PDF has {pages} pages; the limit is {max_pages}. "
                "Upload fewer pages."
            )
        parts = [(page.extract_text() or "") for page in reader.pages]
    except (InvalidSourceError, PayloadTooLargeError):
        raise
    except (PyPdfError, ValueError, KeyError, TypeError, OSError, RecursionError):
        raise InvalidSourceError("That PDF could not be read.") from None
    text = "\n\n".join(parts)
    if len(text.strip()) < MIN_INPUT_CHARS:
        raise InvalidSourceError(
            "No text could be extracted from that PDF. It may be a scan or images only; "
            "OCR is not supported. Paste the text instead."
        )
    return text


_A_NS = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_SLIDE = re.compile(r"^ppt/slides/slide(\d+)\.xml$")


def _open_zip(data: bytes, what: str) -> zipfile.ZipFile:
    if not data.startswith(b"PK"):
        raise InvalidSourceError(
            f"That file is not a valid {what} file (old .ppt/.doc files and "
            "password-protected files are not supported)."
        )
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, ValueError, OSError):
        raise InvalidSourceError(f"That {what} file could not be read.") from None
    if len(archive.infolist()) > MAX_ZIP_ENTRIES:
        raise InvalidSourceError(f"That {what} file has too many parts.")
    return archive


def _read_xml(archive: zipfile.ZipFile, name: str, budget: list[int]) -> ET.Element:
    """One XML part of an Office file, parsed. The read is bounded (the zip header's size
    can lie), and a DOCTYPE/ENTITY declaration is refused so no entity tricks are parsed."""
    try:
        with archive.open(name) as part:
            raw = part.read(MAX_XML_BYTES + 1)
    except (KeyError, zipfile.BadZipFile, RuntimeError, OSError, ValueError):
        raise InvalidSourceError("That file could not be read.") from None
    budget[0] += len(raw)
    if len(raw) > MAX_XML_BYTES or budget[0] > MAX_TOTAL_XML_BYTES:
        raise PayloadTooLargeError("That file is too large once unpacked.")
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        raise InvalidSourceError("That file could not be read.")
    try:
        return ET.fromstring(raw)
    except (ET.ParseError, ValueError, RecursionError):
        raise InvalidSourceError("That file could not be read.") from None


def _paragraphs(root: ET.Element, ns: str, para: str, text: str) -> list[str]:
    out = []
    for p in root.iter(f"{ns}{para}"):
        line = "".join(t.text or "" for t in p.iter(f"{ns}{text}"))
        if line.strip():
            out.append(line)
    return out


def _extract_pptx(data: bytes, *, max_slides: int) -> str:
    """Text of every slide, in slide order (titles, text boxes, tables). Speaker notes,
    images and charts are not read."""
    archive = _open_zip(data, ".pptx")
    with archive:
        slides = sorted(
            (int(m.group(1)), n) for n in archive.namelist() if (m := _SLIDE.match(n))
        )
        if not slides:
            raise InvalidSourceError(
                "That file does not look like a PowerPoint (.pptx)."
            )
        if len(slides) > max_slides:
            raise PayloadTooLargeError(
                f"That presentation has {len(slides)} slides; the limit is {max_slides}. "
                "Upload fewer slides."
            )
        budget = [0]
        parts = []
        for _, name in slides:
            root = _read_xml(archive, name, budget)
            parts.append("\n".join(_paragraphs(root, _A_NS, "p", "t")))
    text = "\n\n".join(p for p in parts if p)
    if len(text.strip()) < MIN_INPUT_CHARS:
        raise InvalidSourceError(
            "No text could be found in that presentation. Slides made only of images "
            "are not supported; paste the text instead."
        )
    return text


def _extract_docx(data: bytes) -> str:
    """Body text of a Word document (paragraphs, tables, headings). Headers, footers,
    comments, text boxes and images are not read."""
    archive = _open_zip(data, ".docx")
    with archive:
        if "word/document.xml" not in archive.namelist():
            raise InvalidSourceError(
                "That file does not look like a Word document (.docx)."
            )
        root = _read_xml(archive, "word/document.xml", [0])
    text = "\n".join(_paragraphs(root, _W_NS, "p", "t"))
    if len(text.strip()) < MIN_INPUT_CHARS:
        raise InvalidSourceError("No text could be found in that document.")
    return text


def extract_text(
    filename: str, data: bytes, *, max_chars: int, max_pdf_pages: int
) -> str:
    """Clean text from an uploaded file's bytes. The caller has already enforced the
    byte-size limit. Blocking (PDF parsing): call it in a worker thread."""
    name = (filename or "").lower()
    if name.endswith(".pdf"):
        raw = _extract_pdf(data, max_pages=max_pdf_pages)
    elif name.endswith(".pptx"):
        raw = _extract_pptx(data, max_slides=max_pdf_pages)
    elif name.endswith(".docx"):
        raw = _extract_docx(data)
    elif name.endswith(TEXT_EXTENSIONS):
        raw = _decode_text_file(data)
    else:
        raise InvalidSourceError(f"Unsupported file type. {SUPPORTED_MESSAGE}")
    return clean_text(raw, max_chars=max_chars)
