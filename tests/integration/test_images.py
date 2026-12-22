"""
Integration tests for T8 MR A: course image library, image references in
questions, update re-validation, and bundle v2 export/import
(docs/plans/image-support.md §18, "MR A").

Test images are generated in-test with Pillow. One test deletes an image row
directly (to make a dangling reference); like test_migration_course_scoping.py
it connects to MySQL as root on localhost:3306 (set MYSQL_HOST to override, e.g.
when running inside the compose network).
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import pathlib
import uuid

import httpx
import pytest
from PIL import Image, ImageCms

from .conftest import _admin_headers, create_guest_tokens, create_room

_REPO_ROOT = pathlib.Path(__file__).parent.parent.parent
_SAMPLE_GAMES = sorted((_REPO_ROOT / "sample_games").glob("*.json"))
_TIMEOUT = 30.0


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _encode(img: Image.Image, fmt: str, **kwargs) -> bytes:
    buf = io.BytesIO()
    img.save(buf, fmt, **kwargs)
    return buf.getvalue()


def _png(w: int = 40, h: int = 30, color: str = "red") -> bytes:
    return _encode(Image.new("RGB", (w, h), color), "PNG")


def _gps_exif(orientation: int | None = None) -> Image.Exif:
    exif = Image.Exif()
    exif[0x8825] = {1: "N", 2: (43.0, 4.0, 0.0)}  # GPS IFD
    if orientation is not None:
        exif[0x0112] = orientation
    return exif


def _new_course(base_url: str, admin_token: str) -> int:
    r = httpx.post(
        f"{base_url}/api/admin/courses",
        json={"name": f"Image Test Course {uuid.uuid4().hex[:8]}", "semester": "Test"},
        headers=_admin_headers(admin_token),
        timeout=_TIMEOUT,
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _upload(base_url, headers, course_id, raw, name="image.png"):
    return httpx.post(
        f"{base_url}/api/game/courses/{course_id}/images",
        files={"file": (name, raw, "application/octet-stream")},
        headers=headers,
        timeout=_TIMEOUT,
    )


def _upload_ok(base_url, headers, course_id, raw=None, name="image.png") -> dict:
    r = _upload(base_url, headers, course_id, raw if raw is not None else _png(), name)
    assert r.status_code == 201, r.text
    return r.json()


def _served(base_url: str, image: dict) -> Image.Image:
    r = httpx.get(f"{base_url}{image['url']}", timeout=_TIMEOUT)
    assert r.status_code == 200, r.text
    return Image.open(io.BytesIO(r.content))


def _new_game(base_url, headers, course_id) -> int:
    r = httpx.post(
        f"{base_url}/api/game/games",
        json={"course_id": course_id, "title": f"Image Game {uuid.uuid4().hex[:6]}"},
        headers=headers,
        timeout=_TIMEOUT,
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _mc(config: dict, **overrides) -> dict:
    return {
        "type": "multiple_choice",
        "grading_type": "ACCURACY",
        "prompt": "Which one?",
        "config": {"options": ["A", "B"], **config},
        "answer_data": {"answer_points": [1, 0]},
        **overrides,
    }


def _add_question(base_url, headers, game_id, body):
    return httpx.post(
        f"{base_url}/api/game/games/{game_id}/questions",
        json=body,
        headers=headers,
        timeout=_TIMEOUT,
    )


def _images_in(base_url, headers, course_id) -> list[dict]:
    r = httpx.get(
        f"{base_url}/api/game/courses/{course_id}/images",
        headers=headers,
        timeout=_TIMEOUT,
    )
    assert r.status_code == 200, r.text
    return r.json()


def _games_in(base_url, headers, course_id) -> list[dict]:
    r = httpx.get(
        f"{base_url}/api/game/courses/{course_id}/games",
        headers=headers,
        timeout=_TIMEOUT,
    )
    assert r.status_code == 200, r.text
    return r.json()


def _import(base_url, headers, course_id, bundle=None, raw=None):
    data = raw if raw is not None else json.dumps(bundle).encode()
    return httpx.post(
        f"{base_url}/api/game/games/import",
        params={"course_id": course_id},
        files={"file": ("game.json", data, "application/json")},
        headers=headers,
        timeout=_TIMEOUT,
    )


def _close_room(base_url: str, admin_token: str, room_code: str) -> None:
    """
    Delete a room's session, which also clears its Redis keys. Deleting the game
    (the fixtures' teardown) doesn't clear Redis, so an open LOBBY room would keep
    counting toward MAX_ROOMS for its 90-minute TTL.
    """
    headers = _admin_headers(admin_token)
    r = httpx.get(f"{base_url}/api/game/rooms/{room_code}", headers=headers, timeout=_TIMEOUT)
    if r.status_code == 200:
        httpx.delete(
            f"{base_url}/api/game/sessions/{r.json()['session_id']}",
            headers=headers,
            timeout=_TIMEOUT,
        )


def _delete_image_row(image_id: str) -> None:
    """Delete an image row behind the API's back (simulates a dangling reference)."""
    import sqlalchemy as sa
    from sqlalchemy.ext.asyncio import create_async_engine

    password = os.environ["MYSQL_ROOT_PASSWORD"]
    host = os.environ.get("MYSQL_HOST", "localhost")

    async def run() -> None:
        engine = create_async_engine(
            f"mysql+asyncmy://root:{password}@{host}:3306/buzzer"
        )
        async with engine.begin() as conn:
            await conn.execute(
                sa.text("DELETE FROM images WHERE id = :id"), {"id": image_id}
            )
        await engine.dispose()

    asyncio.run(run())


@pytest.fixture()
def admin(admin_token) -> dict:
    return _admin_headers(admin_token)


@pytest.fixture()
def course(base_url, admin_token) -> int:
    return _new_course(base_url, admin_token)


# ---------------------------------------------------------------------------
# Upload pipeline
# ---------------------------------------------------------------------------


def test_upload_reports_png_and_jpeg_dimensions(base_url, admin, course):
    png = _upload_ok(base_url, admin, course, _png(400, 300))
    assert (png["width"], png["height"], png["content_type"]) == (400, 300, "image/png")
    jpeg = _upload_ok(
        base_url, admin, course, _encode(Image.new("RGB", (120, 80)), "JPEG"), "a.jpg"
    )
    assert (jpeg["width"], jpeg["height"]) == (120, 80)
    assert jpeg["content_type"] == "image/jpeg"
    assert png["reference_count"] == 0
    assert png["url"] == f"/api/images/{png['id']}"


def test_large_image_is_stored_at_1600px(base_url, admin, course):
    image = _upload_ok(base_url, admin, course, _png(3200, 1000))
    assert (image["width"], image["height"]) == (1600, 500)
    assert _served(base_url, image).size == (1600, 500)


def test_24mp_phone_photo_is_accepted_and_stored_small(base_url, admin, course):
    w, h = 5712, 4284
    gradient = Image.linear_gradient("L").resize((w, h)).convert("RGB")
    photo = Image.blend(gradient, Image.effect_noise((w, h), 8).convert("RGB"), 0.15)
    raw = _encode(photo, "JPEG", quality=90)
    image = _upload_ok(base_url, admin, course, raw, "phone.jpg")
    assert max(image["width"], image["height"]) == 1600
    assert image["size_bytes"] < 2 * 1024 * 1024


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
def test_gps_exif_and_icc_profile_are_stripped(base_url, admin, course, fmt):
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    raw = _encode(
        Image.new("RGB", (64, 48), "green"), fmt, exif=_gps_exif().tobytes(), icc_profile=icc
    )
    assert 0x8825 in Image.open(io.BytesIO(raw)).getexif()  # the input really has GPS
    stored = _served(base_url, _upload_ok(base_url, admin, course, raw, f"x.{fmt}"))
    assert 0x8825 not in stored.getexif()
    assert "icc_profile" not in stored.info


def test_filename_is_reduced_to_its_basename(base_url, admin, course):
    assert _upload_ok(base_url, admin, course, _png(), "C:\\fakepath\\cat.png")["filename"] == "cat.png"
    # A name that is empty after the basename split falls back to "image". (A
    # literally empty filename isn't sent as a file part by multipart clients.)
    assert _upload_ok(base_url, admin, course, _png(), "C:\\fakepath\\")["filename"] == "image"


@pytest.mark.parametrize("extended", [False, True], ids=["simple", "vp8x"])
def test_lossless_webp_stays_lossless(base_url, admin, course, extended):
    kwargs = {"lossless": True}
    if extended:  # an ICC profile forces the extended (VP8X-first) layout
        kwargs["icc_profile"] = ImageCms.ImageCmsProfile(
            ImageCms.createProfile("sRGB")
        ).tobytes()
    raw = _encode(Image.new("RGBA", (60, 60), (1, 2, 3, 100)), "WEBP", **kwargs)
    assert raw[12:16] == (b"VP8X" if extended else b"VP8L")
    image = _upload_ok(base_url, admin, course, raw, "a.webp")
    served = httpx.get(f"{base_url}{image['url']}", timeout=_TIMEOUT).content
    assert b"VP8L" in served


def test_sixteen_bit_grey_keeps_its_tone_and_bilevel_is_accepted(base_url, admin, course):
    raw = _encode(Image.new("I;16", (50, 50), 32768), "PNG")
    stored = _served(base_url, _upload_ok(base_url, admin, course, raw))
    assert 120 <= stored.convert("L").getpixel((10, 10)) <= 136  # mid-grey, not white
    _upload_ok(base_url, admin, course, _encode(Image.new("1", (30, 30), 1), "PNG"))


def test_exif_orientation_is_applied_before_storing(base_url, admin, course):
    # Raw pixels 400x200 with a red block top-left; orientation 6 = rotate 90 cw.
    img = Image.new("RGB", (400, 200), "blue")
    img.paste((255, 0, 0), (0, 0, 60, 60))
    raw = _encode(img, "JPEG", quality=95, exif=_gps_exif(orientation=6).tobytes())
    image = _upload_ok(base_url, admin, course, raw, "rotated.jpg")
    assert (image["width"], image["height"]) == (200, 400)
    stored = _served(base_url, image).convert("RGB")
    # After a 90-degree clockwise turn the red block sits top-right.
    r, g, b = stored.getpixel((195, 5))
    assert r > 200 and b < 80
    r, g, b = stored.getpixel((5, 5))
    assert b > 200 and r < 80


@pytest.mark.parametrize(
    "raw",
    [_png(300, 300)[:200], bytes(range(256)) * 10],
    ids=["truncated-png", "random-bytes"],
)
def test_corrupt_files_are_415_not_500(base_url, admin, course, raw):
    r = _upload(base_url, admin, course, raw)
    assert r.status_code == 415, r.text
    assert r.json()["error"] == "UNSUPPORTED_MEDIA_TYPE"


# ---------------------------------------------------------------------------
# Rejections
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw,name",
    [
        (b"<svg xmlns='http://www.w3.org/2000/svg'><script>x</script></svg>", "x.svg"),
        (b"just some text", "notes.txt"),
    ],
    ids=["svg", "text"],
)
def test_svg_and_text_get_the_generic_415(base_url, admin, course, raw, name):
    r = _upload(base_url, admin, course, raw, name)
    assert r.status_code == 415, r.text
    assert r.json()["message"] == "Unsupported image. Upload a PNG, JPEG, WebP or GIF."


def test_over_50_megapixels_is_415(base_url, admin, course):
    r = _upload(base_url, admin, course, _encode(Image.new("1", (8000, 7000)), "PNG"))
    assert r.status_code == 415, r.text
    assert "50 megapixels" in r.json()["message"]


def test_animated_webp_is_415(base_url, admin, course):
    frames = [Image.new("RGB", (20, 20), c) for c in ("red", "blue")]
    raw = _encode(frames[0], "WEBP", save_all=True, append_images=frames[1:])
    r = _upload(base_url, admin, course, raw, "anim.webp")
    assert r.status_code == 415, r.text
    assert "GIF" in r.json()["message"]


def test_animated_gif_is_stored_exactly_as_uploaded(base_url, admin, course):
    frames = [Image.new("RGB", (30, 20), c) for c in ("red", "green", "blue")]
    raw = _encode(frames[0], "GIF", save_all=True, append_images=frames[1:], duration=100)
    assert Image.open(io.BytesIO(raw)).is_animated  # the input really has frames
    image = _upload_ok(base_url, admin, course, raw, "anim.gif")
    assert image["content_type"] == "image/gif"
    served = httpx.get(f"{base_url}{image['url']}", timeout=_TIMEOUT).content
    assert served == raw  # not re-encoded, so the animation survives
    assert Image.open(io.BytesIO(served)).is_animated


def test_gif_over_1600px_is_415_not_resized(base_url, admin, course):
    raw = _encode(Image.new("P", (1700, 10)), "GIF")
    r = _upload(base_url, admin, course, raw, "wide.gif")
    assert r.status_code == 415, r.text
    assert "1600" in r.json()["message"]


def test_heic_gets_its_own_message(base_url, admin, course):
    raw = b"\x00\x00\x00\x18ftypheic" + b"\x00" * 64
    r = _upload(base_url, admin, course, raw, "photo.heic")
    assert r.status_code == 415, r.text
    assert "HEIC" in r.json()["message"]


def test_raw_upload_over_10mb_is_413(base_url, admin, course):
    r = _upload(base_url, admin, course, b"\x00" * (10 * 1024 * 1024 + 1))
    assert r.status_code == 413, r.text
    assert r.json()["error"] == "PAYLOAD_TOO_LARGE"


# ---------------------------------------------------------------------------
# Authorization
# ---------------------------------------------------------------------------


def test_host_of_another_course_gets_403_on_every_endpoint(
    base_url, admin, admin_token, host_setup
):
    other = _new_course(base_url, admin_token)
    image = _upload_ok(base_url, admin, other)
    host = {"Authorization": f"Bearer {host_setup['token']}"}
    base = f"{base_url}/api/game/courses/{other}/images"
    files = {"file": ("x.png", _png(), "image/png")}
    assert httpx.get(base, headers=host, timeout=_TIMEOUT).status_code == 403
    assert httpx.post(base, files=files, headers=host, timeout=_TIMEOUT).status_code == 403
    assert (
        httpx.put(f"{base}/{image['id']}", files=files, headers=host, timeout=_TIMEOUT).status_code
        == 403
    )
    assert httpx.delete(f"{base}/{image['id']}", headers=host, timeout=_TIMEOUT).status_code == 403
    # ...while their own course works.
    _upload_ok(base_url, host, host_setup["course_id"])


def test_guest_gets_403(base_url, admin_token, game_setup):
    room = create_room(base_url, admin_token, game_setup["course_id"], game_setup["game_id"])
    try:
        guest = {"Authorization": f"Bearer {create_guest_tokens(base_url, room, 1)[0]}"}
        r = httpx.get(
            f"{base_url}/api/game/courses/{game_setup['course_id']}/images",
            headers=guest,
            timeout=_TIMEOUT,
        )
        assert r.status_code == 403, r.text
        r = _upload(base_url, guest, game_setup["course_id"], _png())
        assert r.status_code == 403, r.text
    finally:
        _close_room(base_url, admin_token, room)


def test_admin_can_manage_any_course(base_url, admin, host_setup):
    image = _upload_ok(base_url, admin, host_setup["course_id"])
    assert any(i["id"] == image["id"] for i in _images_in(base_url, admin, host_setup["course_id"]))


def test_image_from_another_course_is_404_not_403(base_url, admin, admin_token, course):
    image = _upload_ok(base_url, admin, course)
    other = _new_course(base_url, admin_token)
    r = httpx.delete(
        f"{base_url}/api/game/courses/{other}/images/{image['id']}",
        headers=admin,
        timeout=_TIMEOUT,
    )
    assert r.status_code == 404, r.text


# ---------------------------------------------------------------------------
# Serving
# ---------------------------------------------------------------------------


def test_serving_headers(base_url, admin, course):
    image = _upload_ok(base_url, admin, course)
    r = httpx.get(f"{base_url}{image['url']}", timeout=_TIMEOUT)  # no auth header
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    assert r.headers["etag"] == f'"{image["sha256"]}"'
    assert r.headers["cache-control"] == "no-cache"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.content[:8] == b"\x89PNG\r\n\x1a\n"


@pytest.mark.parametrize(
    "header",
    ['{etag}', 'W/{etag}', '"x", {etag}', "*"],
    ids=["exact", "weak", "list", "star"],
)
def test_if_none_match_returns_304_with_etag(base_url, admin, course, header):
    image = _upload_ok(base_url, admin, course)
    etag = f'"{image["sha256"]}"'
    r = httpx.get(
        f"{base_url}{image['url']}",
        headers={"If-None-Match": header.format(etag=etag)},
        timeout=_TIMEOUT,
    )
    assert r.status_code == 304
    assert r.headers["etag"] == etag
    assert r.content == b""


@pytest.mark.parametrize("image_id", ["not-a-uuid", str(uuid.uuid4())])
def test_unknown_image_is_404(base_url, image_id):
    assert httpx.get(f"{base_url}/api/images/{image_id}", timeout=_TIMEOUT).status_code == 404


def test_replaced_image_is_served_at_once(base_url, admin, course):
    image = _upload_ok(base_url, admin, course, _png(color="red"))
    _served(base_url, image)  # warm the cache
    r = httpx.put(
        f"{base_url}/api/game/courses/{course}/images/{image['id']}",
        files={"file": ("b.png", _png(color="blue"), "image/png")},
        headers=admin,
        timeout=_TIMEOUT,
    )
    assert r.status_code == 200, r.text
    old_etag = f'"{image["sha256"]}"'
    fresh = httpx.get(
        f"{base_url}{image['url']}", headers={"If-None-Match": old_etag}, timeout=_TIMEOUT
    )
    assert fresh.status_code == 200
    assert fresh.headers["etag"] == f'"{r.json()["sha256"]}"'
    assert Image.open(io.BytesIO(fresh.content)).convert("RGB").getpixel((1, 1)) == (0, 0, 255)


# ---------------------------------------------------------------------------
# References in question config
# ---------------------------------------------------------------------------


def test_reference_to_foreign_or_unknown_image_is_422(base_url, admin, admin_token, course):
    game = _new_game(base_url, admin, course)
    foreign = _upload_ok(base_url, admin, _new_course(base_url, admin_token))["id"]
    for image_id in (foreign, str(uuid.uuid4())):
        r = _add_question(
            base_url,
            admin,
            game,
            _mc({"prompt_image_id": image_id, "prompt_image_alt": "a picture"}),
        )
        assert r.status_code == 422, r.text
        assert r.json()["error"] == "INVALID_IMAGE_REFERENCE"


@pytest.mark.parametrize(
    "config",
    [
        {"option_image_ids": ["{img}"]},  # length mismatch
        {"prompt_image_id": "{IMG}", "prompt_image_alt": "x"},  # uppercase id
        {"prompt_imageid": "{img}"},
        {"promptImageId": "{img}"},
        {"optionImageIds": ["{img}", None]},
        {"prompt_image_id": "{img}"},  # image without alt
        {"prompt_image_alt": "x"},  # alt without image
        {"prompt_image_alt": None},
        {"prompt_image_alt": ""},
        {"options": ["A", "   "]},  # blank option text
    ],
    ids=[
        "option-ids-length",
        "uppercase-id",
        "prompt_imageid",
        "promptImageId",
        "optionImageIds",
        "image-without-alt",
        "alt-without-image",
        "alt-null-without-image",
        "alt-empty-without-image",
        "blank-option",
    ],
)
def test_image_shape_rules_are_422(base_url, admin, course, config):
    image_id = _upload_ok(base_url, admin, course)["id"]
    game = _new_game(base_url, admin, course)
    filled = json.loads(
        json.dumps(config).replace("{img}", image_id).replace("{IMG}", image_id.upper())
    )
    r = _add_question(base_url, admin, game, _mc(filled))
    assert r.status_code == 422, r.text
    assert r.json()["error"] == "VALIDATION_ERROR"


# ---------------------------------------------------------------------------
# Updates validate like creates
# ---------------------------------------------------------------------------


@pytest.fixture()
def image_question(base_url, admin, course) -> dict:
    image_id = _upload_ok(base_url, admin, course)["id"]
    game = _new_game(base_url, admin, course)
    r = _add_question(
        base_url,
        admin,
        game,
        _mc(
            {
                "prompt_image_id": image_id,
                "prompt_image_alt": "a red box",
                "option_image_ids": [image_id, None],
            }
        ),
    )
    assert r.status_code == 201, r.text
    return {
        "image_id": image_id,
        "game_id": game,
        "url": f"{base_url}/api/game/games/{game}/questions/{r.json()['id']}",
    }


def test_structure_breaking_update_is_422(admin, image_question):
    r = httpx.put(
        image_question["url"], json={"config": {"options": ["only one"]}}, headers=admin, timeout=_TIMEOUT
    )
    assert r.status_code == 422, r.text


def test_time_limit_update_keeps_image_keys(admin, image_question):
    r = httpx.put(image_question["url"], json={"time_limit_seconds": 20}, headers=admin, timeout=_TIMEOUT)
    assert r.status_code == 200, r.text
    config = r.json()["config"]
    assert config["prompt_image_id"] == image_question["image_id"]
    assert config["prompt_image_alt"] == "a red box"
    assert config["option_image_ids"] == [image_question["image_id"], None]


def test_dangling_reference_does_not_block_an_unrelated_update(admin, image_question):
    _delete_image_row(image_question["image_id"])
    r = httpx.put(image_question["url"], json={"time_limit_seconds": 20}, headers=admin, timeout=_TIMEOUT)
    assert r.status_code == 200, r.text
    # ...but adding a new unknown id is still checked.
    r = httpx.put(
        image_question["url"],
        json={
            "config": {
                "options": ["A", "B"],
                "prompt_image_id": str(uuid.uuid4()),
                "prompt_image_alt": "x",
            }
        },
        headers=admin,
        timeout=_TIMEOUT,
    )
    assert r.status_code == 422, r.text


def test_stored_bleached_prompt_survives_an_update(base_url, admin, course):
    game = _new_game(base_url, admin, course)
    prompt = "a<b " * 497 + "zz"  # 1990 chars; bleach escapes "<" so it's stored longer
    r = _add_question(base_url, admin, game, _mc({}, prompt=prompt))
    assert r.status_code == 201, r.text
    stored = r.json()["prompt"]
    assert len(stored) > 2000
    r = httpx.put(
        f"{base_url}/api/game/games/{game}/questions/{r.json()['id']}",
        json={"time_limit_seconds": 20},
        headers=admin,
        timeout=_TIMEOUT,
    )
    assert r.status_code == 200, r.text
    assert r.json()["prompt"] == stored


# ---------------------------------------------------------------------------
# Management: delete, replace, reference counts
# ---------------------------------------------------------------------------


def test_delete_is_refused_while_referenced(base_url, admin, course, image_question):
    url = f"{base_url}/api/game/courses/{course}/images/{image_question['image_id']}"
    r = httpx.delete(url, headers=admin, timeout=_TIMEOUT)
    assert r.status_code == 409, r.text
    assert "question 1" in r.json()["message"]


def test_unreferenced_image_deletes_then_404s(base_url, admin, course):
    image = _upload_ok(base_url, admin, course)
    r = httpx.delete(
        f"{base_url}/api/game/courses/{course}/images/{image['id']}", headers=admin, timeout=_TIMEOUT
    )
    assert r.status_code == 204, r.text
    assert httpx.get(f"{base_url}{image['url']}", timeout=_TIMEOUT).status_code == 404


def test_replace_keeps_the_id_and_changes_the_etag(base_url, admin, course):
    image = _upload_ok(base_url, admin, course, _png(40, 30))
    r = httpx.put(
        f"{base_url}/api/game/courses/{course}/images/{image['id']}",
        files={"file": ("big.png", _png(80, 60, "blue"), "image/png")},
        headers=admin,
        timeout=_TIMEOUT,
    )
    assert r.status_code == 200, r.text
    assert r.json()["id"] == image["id"]
    assert r.json()["sha256"] != image["sha256"]
    assert (r.json()["width"], r.json()["height"]) == (80, 60)


def test_replace_is_refused_while_a_referencing_game_is_open(
    base_url, admin, admin_token, course, image_question
):
    room = create_room(base_url, admin_token, course, image_question["game_id"])
    try:
        r = httpx.put(
            f"{base_url}/api/game/courses/{course}/images/{image_question['image_id']}",
            files={"file": ("b.png", _png(color="blue"), "image/png")},
            headers=admin,
            timeout=_TIMEOUT,
        )
        assert r.status_code == 409, r.text
        assert room in r.json()["message"]
        assert "End or delete that session" in r.json()["message"]
    finally:
        _close_room(base_url, admin_token, room)


def test_reference_counts(base_url, admin, course, image_question):
    image_id = image_question["image_id"]
    # The fixture's question uses the image as prompt *and* option: it counts once.
    counts = {i["id"]: i["reference_count"] for i in _images_in(base_url, admin, course)}
    assert counts[image_id] == 1
    _add_question(
        base_url,
        admin,
        image_question["game_id"],
        _mc({"prompt_image_id": image_id, "prompt_image_alt": "again"}),
    ).raise_for_status()
    r = httpx.put(
        f"{base_url}/api/game/courses/{course}/images/{image_id}",
        files={"file": ("b.png", _png(color="blue"), "image/png")},
        headers=admin,
        timeout=_TIMEOUT,
    )
    assert r.status_code == 200, r.text
    assert r.json()["reference_count"] == 2


# ---------------------------------------------------------------------------
# Export / import (bundle v2)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", _SAMPLE_GAMES, ids=[p.name for p in _SAMPLE_GAMES])
def test_every_sample_game_imports(base_url, admin, course, path):
    r = _import(base_url, admin, course, raw=path.read_bytes())
    assert r.status_code == 201, r.text


def test_v1_file_with_image_keys_is_rejected_and_creates_nothing(base_url, admin, course):
    bundle = {
        "format": "buzzer/game",
        "version": 1,
        "game": {"title": "v1 with an image"},
        "questions": [
            _mc({"prompt_image_id": str(uuid.uuid4()), "prompt_image_alt": "x"})
        ],
    }
    r = _import(base_url, admin, course, bundle)
    assert r.status_code == 422, r.text
    assert "version 2" in r.json()["detail"]
    assert _games_in(base_url, admin, course) == []


@pytest.fixture()
def exported(base_url, admin, image_question) -> dict:
    r = httpx.get(
        f"{base_url}/api/game/games/{image_question['game_id']}/export",
        headers=admin,
        timeout=_TIMEOUT,
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_export_uses_local_keys_and_reimports_with_new_ids(
    base_url, admin, admin_token, image_question, exported
):
    assert exported["version"] == 2
    config = exported["questions"][0]["config"]
    assert config["prompt_image_id"] == "img1"
    assert config["option_image_ids"] == ["img1", None]
    assert list(exported["images"]) == ["img1"]
    assert image_question["image_id"] not in json.dumps(exported)

    target = _new_course(base_url, admin_token)
    r = _import(base_url, admin, target, exported)
    assert r.status_code == 201, r.text
    new_images = _images_in(base_url, admin, target)
    assert len(new_images) == 1
    new_id = new_images[0]["id"]
    assert new_id != image_question["image_id"]
    questions = httpx.get(
        f"{base_url}/api/game/games/{r.json()['game_id']}/questions",
        headers=admin,
        timeout=_TIMEOUT,
    ).json()
    assert questions[0]["config"]["prompt_image_id"] == new_id
    assert questions[0]["config"]["option_image_ids"] == [new_id, None]


def _mutated(bundle: dict, change) -> dict:
    copy = json.loads(json.dumps(bundle))
    change(copy)
    return copy


def test_corrupt_bundle_image_is_422_and_creates_nothing(base_url, admin, admin_token, exported):
    course = _new_course(base_url, admin_token)  # not the exported game's course
    bundle = _mutated(
        exported,
        lambda b: b["images"]["img1"].update(
            data_base64=base64.b64encode(b"not an image").decode()
        ),
    )
    r = _import(base_url, admin, course, bundle)
    assert r.status_code == 422, r.text
    assert _games_in(base_url, admin, course) == []
    assert _images_in(base_url, admin, course) == []


def test_unused_bundle_image_is_not_created(base_url, admin, admin_token, exported):
    course = _new_course(base_url, admin_token)  # not the exported game's course
    bundle = _mutated(
        exported,
        lambda b: b["images"].__setitem__(
            "img9", {"filename": "unused.png", "data_base64": base64.b64encode(_png()).decode()}
        ),
    )
    assert _import(base_url, admin, course, bundle).status_code == 201
    assert [i["filename"] for i in _images_in(base_url, admin, course)] == ["image.png"]


@pytest.mark.parametrize("value", ["img7", "uuid"], ids=["missing-local-key", "raw-uuid"])
def test_unknown_image_key_is_422_before_decoding(base_url, admin, admin_token, exported, value):
    course = _new_course(base_url, admin_token)  # not the exported game's course
    def change(b):
        b["questions"][0]["config"]["prompt_image_id"] = (
            str(uuid.uuid4()) if value == "uuid" else value
        )
        b["images"]["img1"]["data_base64"] = "!!!"  # would fail differently if decoded

    r = _import(base_url, admin, course, _mutated(exported, change))
    assert r.status_code == 422, r.text
    assert "unknown image key" in r.json()["detail"]


_MALFORMED = {
    "top-level-list": lambda b: [1, 2],
    "top-level-number": lambda b: 42,
    "images-missing": lambda b: {k: v for k, v in b.items() if k != "images"},
    "images-a-list": lambda b: {**b, "images": []},
    "config-a-list": lambda b: _mutated(b, lambda x: x["questions"][0].__setitem__("config", [])),
    "option-ids-a-string": lambda b: _mutated(
        b, lambda x: x["questions"][0]["config"].__setitem__("option_image_ids", "img1")
    ),
    "image-key-a-number": lambda b: _mutated(
        b, lambda x: x["questions"][0]["config"].__setitem__("prompt_image_id", 5)
    ),
    "image-entry-not-object": lambda b: _mutated(b, lambda x: x["images"].__setitem__("img1", "x")),
    "data-base64-missing": lambda b: _mutated(b, lambda x: x["images"]["img1"].pop("data_base64")),
    "data-base64-a-number": lambda b: _mutated(
        b, lambda x: x["images"]["img1"].__setitem__("data_base64", 5)
    ),
    "data-base64-invalid": lambda b: _mutated(
        b, lambda x: x["images"]["img1"].__setitem__("data_base64", "@@@@")
    ),
}


@pytest.mark.parametrize("name", list(_MALFORMED))
def test_malformed_bundles_are_422_never_500(base_url, admin, admin_token, exported, name):
    course = _new_course(base_url, admin_token)  # not the exported game's course
    r = _import(base_url, admin, course, _MALFORMED[name](exported))
    assert r.status_code == 422, r.text
    assert _games_in(base_url, admin, course) == []


def test_bundle_image_metadata_is_recomputed(base_url, admin, admin_token, exported):
    course = _new_course(base_url, admin_token)  # not the exported game's course
    bundle = _mutated(
        exported,
        lambda b: b["images"]["img1"].update(width=9999, height=1, content_type="image/gif"),
    )
    assert _import(base_url, admin, course, bundle).status_code == 201
    [image] = _images_in(base_url, admin, course)
    assert (image["width"], image["height"], image["content_type"]) == (40, 30, "image/png")


def test_dangling_reference_exports_as_null_and_reimports(
    base_url, admin, admin_token, image_question
):
    _delete_image_row(image_question["image_id"])
    r = httpx.get(
        f"{base_url}/api/game/games/{image_question['game_id']}/export",
        headers=admin,
        timeout=_TIMEOUT,
    )
    assert r.status_code == 200, r.text
    config = r.json()["questions"][0]["config"]
    assert config["prompt_image_id"] is None
    assert "prompt_image_alt" not in config
    assert config["option_image_ids"] == [None, None]
    assert r.json()["images"] == {}
    target = _new_course(base_url, admin_token)
    assert _import(base_url, admin, target, r.json()).status_code == 201
