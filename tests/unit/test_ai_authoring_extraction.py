"""Source extraction limits (spec D3): text, markdown, PDFs, hostile inputs."""

from __future__ import annotations

import io

import pytest
from pypdf import PdfWriter

from app.common.exceptions import PayloadTooLargeError
from app.services.ai_authoring.errors import InvalidSourceError
from app.services.ai_authoring.extraction import clean_text, extract_text

from ._ai_helpers import SOURCE

LIMITS = {"max_chars": 5000, "max_pdf_pages": 3}


def make_pdf(text: str) -> bytes:
    """A minimal one-page PDF with real extractable text, built by hand."""
    lines = [text[i : i + 80] for i in range(0, len(text), 80)]
    stream = (
        "BT /F1 11 Tf 40 760 Td 14 TL "
        + " ".join(
            f"({ln.replace(chr(92), '').replace('(', '').replace(')', '')}) Tj T*"
            for ln in lines
        )
        + " ET"
    )
    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for n, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


def blank_pdf(pages: int, password: str | None = None) -> bytes:
    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(612, 792)
    if password:
        w.encrypt(password)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def test_txt_and_md_are_decoded_and_cleaned():
    raw = (
        "﻿# Title\r\n\r\n\r\n\r\nSome   spaced\ttext with\x07 control chars. "
        + "word " * 20
    ).encode()
    for name in ("notes.txt", "NOTES.MD", "a.markdown"):
        out = extract_text(name, raw, **LIMITS)
        assert out.startswith("# Title\n\nSome spaced text with control chars.")
        assert "\x07" not in out and "\r" not in out and "\n\n\n" not in out


def test_bad_utf8_and_binary_are_rejected():
    with pytest.raises(InvalidSourceError, match="UTF-8"):
        extract_text("a.txt", b"\xff\xfe\xfa" * 40, **LIMITS)
    with pytest.raises(InvalidSourceError, match="binary"):
        extract_text("a.txt", b"text\x00" * 40, **LIMITS)


def test_wrong_extension_is_rejected_even_if_content_is_text():
    for name in ("a.exe", "a.doc", "a.ppt", "a", "a.txt.exe", ""):
        with pytest.raises(InvalidSourceError, match="Unsupported"):
            extract_text(name, SOURCE.encode(), **LIMITS)


def test_length_limits():
    with pytest.raises(InvalidSourceError, match="too short"):
        clean_text("tiny", max_chars=100)
    with pytest.raises(PayloadTooLargeError, match="too long"):
        clean_text("x " * 200, max_chars=100)
    assert len(clean_text(SOURCE, max_chars=len(SOURCE))) == len(SOURCE)


def test_pdf_text_is_extracted():
    out = extract_text(
        "reef.pdf", make_pdf(SOURCE[:400]), max_chars=5000, max_pdf_pages=3
    )
    assert "Great Barrier Reef" in out and "Queensland" in out


def test_encrypted_pdf_is_rejected():
    with pytest.raises(InvalidSourceError, match="encrypted"):
        extract_text("x.pdf", blank_pdf(1, "secret"), **LIMITS)


def test_image_only_pdf_is_rejected_with_ocr_hint():
    with pytest.raises(InvalidSourceError, match="OCR"):
        extract_text("scan.pdf", blank_pdf(2), **LIMITS)


def test_too_many_pages_is_rejected_before_extraction():
    with pytest.raises(PayloadTooLargeError, match="pages"):
        extract_text("big.pdf", blank_pdf(4), **LIMITS)


def test_corrupt_and_fake_pdfs_are_rejected():
    with pytest.raises(InvalidSourceError):
        extract_text("x.pdf", b"not a pdf at all" * 10, **LIMITS)
    with pytest.raises(InvalidSourceError):
        extract_text("x.pdf", b"%PDF-1.4\n garbage garbage garbage", **LIMITS)


# --- Office files (.pptx / .docx) ---------------------------------------------------------------

import zipfile  # noqa: E402

A = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
PRES = "ppt/presentation.xml"


def make_zip(parts: dict[str, bytes | str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, body in parts.items():
            z.writestr(name, body)
    return buf.getvalue()


def slide(*paras: str) -> str:
    runs = "".join(f"<a:p><a:r><a:t>{p}</a:t></a:r></a:p>" for p in paras)
    return f'<p:sld xmlns:p="urn:p" {A}><p:cSld><p:spTree>{runs}</p:spTree></p:cSld></p:sld>'


def make_pptx(*slides: str, names: list[str] | None = None) -> bytes:
    names = names or [f"ppt/slides/slide{i + 1}.xml" for i in range(len(slides))]
    return make_zip({PRES: "<p/>", **dict(zip(names, slides, strict=True))})


def make_docx(*paras: str, table: bool = False) -> bytes:
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paras)
    if table:
        body += "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Cell value one</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
    return make_zip(
        {"word/document.xml": f"<w:document {W}><w:body>{body}</w:body></w:document>"}
    )


def test_pptx_text_comes_out_in_slide_order_not_name_order():
    # slide10 sorts before slide2 as a string; it must come last.
    names = [f"ppt/slides/slide{n}.xml" for n in (10, 2, 1)]
    data = make_pptx(
        slide("Tenth slide: the final recap of the reef lecture notes."),
        slide("Second slide: coral bleaching is caused by warm water."),
        slide("First slide: the Great Barrier Reef is the largest coral reef."),
        names=names,
    )
    text = extract_text("lecture.pptx", data, **LIMITS)
    assert (
        text.index("First slide")
        < text.index("Second slide")
        < text.index("Tenth slide")
    )
    assert "coral bleaching" in text


def test_pptx_slide_limit_and_no_text():
    many = make_pptx(
        *[slide(f"Slide {i} has enough words to count as text here.") for i in range(4)]
    )
    with pytest.raises(PayloadTooLargeError, match="4 slides"):
        extract_text("a.pptx", many, **LIMITS)  # limit is 3
    with pytest.raises(InvalidSourceError, match="No text"):
        extract_text("a.pptx", make_pptx(slide("hi")), **LIMITS)
    with pytest.raises(InvalidSourceError, match="PowerPoint"):
        extract_text("a.pptx", make_zip({"other.txt": "x"}), **LIMITS)


def test_docx_paragraphs_and_tables():
    data = make_docx(
        "The Great Barrier Reef is the world's largest coral reef system.",
        "Rising ocean temperatures cause coral bleaching.",
        table=True,
    )
    text = extract_text("notes.DOCX", data, **LIMITS)
    assert (
        "largest coral reef system.\nRising ocean" in text and "Cell value one" in text
    )
    with pytest.raises(InvalidSourceError, match="Word document"):
        extract_text("a.docx", make_zip({"x.xml": "<a/>"}), **LIMITS)
    with pytest.raises(InvalidSourceError, match="No text"):
        extract_text("a.docx", make_docx("tiny"), **LIMITS)


@pytest.mark.parametrize("name", ["a.pptx", "a.docx"])
def test_office_files_that_are_not_zips_are_rejected(name):
    for data in (b"\xd0\xcf\x11\xe0 legacy or encrypted", b"PK\x03\x04 truncated", b""):
        with pytest.raises(InvalidSourceError):
            extract_text(name, data, **LIMITS)


def test_office_xml_with_entities_is_refused():
    evil = (
        '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY a "aaaaaaaaaaaaaaaaaaaaaaaa">]>'
        f"<w:document {W}><w:body><w:p><w:r><w:t>&a;&a;&a;&a;</w:t></w:r></w:p></w:body></w:document>"
    )
    with pytest.raises(InvalidSourceError, match="could not be read"):
        extract_text("a.docx", make_zip({"word/document.xml": evil}), **LIMITS)


def test_office_zip_bomb_is_bounded():
    # 25 MB of one repeated byte deflates to a few KB but must not be unpacked whole.
    bomb = f"<w:document {W}><w:body><w:p><w:r><w:t>".encode() + b"a" * (
        25 * 1024 * 1024
    )
    data = make_zip({"word/document.xml": bomb})
    assert len(data) < 200_000
    with pytest.raises(PayloadTooLargeError, match="unpacked"):
        extract_text("a.docx", data, **LIMITS)


def test_office_text_still_goes_through_the_character_limit():
    long_para = "Reef facts keep coming and coming. " * 400
    with pytest.raises(PayloadTooLargeError, match="too long"):
        extract_text("a.docx", make_docx(long_para), **LIMITS)
