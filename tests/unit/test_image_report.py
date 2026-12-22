"""
Unit tests for report_data_uri: how a stored image is embedded in the session
report (docs/plans/image-support.md §13 step 2). Run from the repo root with
`PYTHONPATH=backend python -m pytest tests/unit -q`.
"""
from __future__ import annotations

import base64
import io

from PIL import Image

from app.services.image_service import REPORT_MAX_SIDE, report_data_uri

PREFIX = "data:image/webp;base64,"


def _encode(img: Image.Image, fmt: str, **kwargs) -> bytes:
    out = io.BytesIO()
    img.save(out, fmt, **kwargs)
    return out.getvalue()


def _decode(uri: str) -> Image.Image:
    assert uri.startswith(PREFIX)
    img = Image.open(io.BytesIO(base64.b64decode(uri[len(PREFIX):])))
    assert img.format == "WEBP"
    img.load()
    return img


def test_palette_png_with_transparency():
    img = Image.new("P", (40, 30), 0)
    img.putpalette([255, 0, 0, 0, 0, 255] + [0] * 762)
    raw = _encode(img, "PNG", transparency=1)
    out = _decode(report_data_uri(raw))
    assert out.size == (40, 30)
    assert out.mode in ("RGB", "RGBA")


def test_animated_gif_uses_the_first_frame():
    red = Image.new("RGB", (20, 20), (255, 0, 0))
    blue = Image.new("RGB", (20, 20), (0, 0, 255))
    raw = _encode(red, "GIF", save_all=True, append_images=[blue], duration=100, loop=0)
    out = _decode(report_data_uri(raw)).convert("RGB")
    r, g, b = out.getpixel((10, 10))
    assert r > 200 and b < 60, (r, g, b)


def test_sixteen_bit_png_is_scaled_not_clipped():
    # Mid-grey in 16 bits must stay mid-grey, not turn almost white.
    img = Image.new("I;16", (16, 16), 32768)
    out = _decode(report_data_uri(_encode(img, "PNG"))).convert("L")
    assert 100 < out.getpixel((8, 8)) < 160


def test_greyscale_with_alpha():
    img = Image.new("LA", (16, 16), (128, 200))
    out = _decode(report_data_uri(_encode(img, "PNG")))
    assert out.mode in ("RGB", "RGBA")


def test_large_image_is_downscaled_keeping_its_shape():
    img = Image.new("RGB", (2000, 1000), (10, 120, 200))
    out = _decode(report_data_uri(_encode(img, "JPEG")))
    assert max(out.size) == REPORT_MAX_SIDE
    assert out.size == (800, 400)


def test_small_image_is_not_enlarged():
    img = Image.new("RGB", (50, 20), (0, 0, 0))
    assert _decode(report_data_uri(_encode(img, "PNG"))).size == (50, 20)


# ---------------------------------------------------------------------------
# The report's embedding loop: the 15 MB cap and images it can't use (§13 step 3)
# ---------------------------------------------------------------------------


def _embed(images: dict[str, bytes], wanted: list[str]) -> dict[str, str]:
    import asyncio

    from app.services import report_service

    return asyncio.run(report_service._embed_images(images, wanted, "session-1"))


def test_embedding_stops_at_the_cap(monkeypatch):
    from app.services import report_service

    raw = _encode(Image.new("RGB", (64, 64), (200, 30, 30)), "PNG")
    one = len(report_data_uri(raw))
    monkeypatch.setattr(report_service, "REPORT_IMAGES_MAX_BYTES", one * 2)
    uris = _embed({"a": raw, "b": raw, "c": raw}, ["a", "b", "c"])
    assert list(uris) == ["a", "b"]  # c would pass the cap, so it is left out


def test_missing_and_unreadable_images_are_left_out_without_error():
    good = _encode(Image.new("RGB", (8, 8)), "PNG")
    uris = _embed({"good": good, "bad": b"not an image"}, ["gone", "bad", "good"])
    assert list(uris) == ["good"]
