"""
Integration tests for T8 MR B: images in the session report and in a played game
(docs/plans/image-support.md §13 "Session report" and §18 "MR B").

The report's image conversion and its 15 MB cap are unit-tested in
tests/unit/test_image_report.py. Every test that opens a room closes it.
"""
from __future__ import annotations

import io
import os

import httpx
from PIL import Image

from .test_image_labeling import CORRECT, Game, Setup

_TIMEOUT = 30.0
PROMPT_ALT = 'A <red> & "blue" chart'


def _png(color: tuple[int, int, int], size=(300, 200)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


def _upload(s: Setup, name: str, data: bytes) -> str:
    r = httpx.post(
        f"{s.base_url}/api/game/courses/{s.course_id}/images",
        files={"file": (name, data, "image/png")},
        headers=s.h,
        timeout=_TIMEOUT,
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _mc_body(**config) -> dict:
    return {
        "type": "multiple_choice",
        "grading_type": "ACCURACY",
        "prompt": "Which one is red?",
        "time_limit_seconds": 60,
        "points_value": 100,
        "config": {"options": ["Red", "Blue"], **config},
        "answer_data": {"answer_points": [100, 0]},
    }


async def _answer_mc(g: Game, qid: int, index: int) -> float:
    await g.players[0].emit(
        "submit_answer",
        {"question_id": qid, "answer_data": {"selectedIndex": index}, "answer_time_ms": 1000},
    )
    ack = await g.players[0].wait_for("answer_received")
    return ack["pointsAwarded"]


async def _next_question(g: Game) -> None:
    await g.host.emit("host_advance", {})
    await g.host.wait_for("new_question")
    await g.players[0].wait_for("new_question")


async def _sql_async(statement: str, params: dict) -> None:
    """
    Change rows behind the API's back, as raw SQL or a delete/save race could (§20).
    Async, unlike test_images._delete_image_row (which calls asyncio.run), so it can
    run inside these async tests.
    """
    import sqlalchemy as sa
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(
        f"mysql+asyncmy://root:{os.environ['MYSQL_ROOT_PASSWORD']}"
        f"@{os.environ.get('MYSQL_HOST', 'localhost')}:3306/buzzer"
    )
    async with engine.begin() as conn:
        await conn.execute(sa.text(statement), params)
    await engine.dispose()


async def _delete_image_row_async(image_id: str) -> None:
    await _sql_async("DELETE FROM images WHERE id = :i", {"i": image_id})


def _report(s: Setup, session_id: str) -> str:
    r = httpx.get(
        f"{s.base_url}/api/game/sessions/{session_id}/report", headers=s.h, timeout=_TIMEOUT
    )
    assert r.status_code == 200, r.text
    return r.text


async def test_images_play_and_are_embedded_in_the_report(base_url, admin_token):
    s = Setup(base_url, admin_token)  # s.image_id is the canvas image
    prompt_id = _upload(s, "chart.png", _png((20, 160, 60)))
    red_id = _upload(s, "red.png", _png((220, 30, 30)))
    blue_id = _upload(s, "blue.png", _png((30, 60, 220)))

    with_images = s.add_question(
        _mc_body(
            prompt_image_id=prompt_id,
            prompt_image_alt=PROMPT_ALT,
            option_image_ids=[red_id, blue_id],
        )
    )
    assert with_images.status_code == 201, with_images.text
    plain = s.add_question(_mc_body())
    assert plain.status_code == 201, plain.text
    labeling = s.add_labeling()
    qid_images, qid_plain = with_images.json()["id"], plain.json()["id"]

    async with Game(s, 1) as g:
        # Same question with and without images: images change nothing about scoring.
        await g.start_question()
        assert await _answer_mc(g, qid_images, 0) == 100.0
        await g.show_results()
        await _next_question(g)
        assert await _answer_mc(g, qid_plain, 0) == 100.0
        await g.show_results()
        await _next_question(g)
        await g.done(g.players[0], labeling, dict(CORRECT))
        await g.players[0].wait_for("answer_received")
        await g.show_results()
        await g.host.emit("host_advance", {})  # game over
        await g.players[0].wait_for("game_over")
        session_id = g.session_id

        report = _report(s, session_id)
        # The prompt image (alt escaped), both option thumbnails (alt="") and the canvas.
        assert report.count('<img class="q-img" src="data:image/webp;base64,') == 1
        assert 'alt="A &lt;red&gt; &amp; &quot;blue&quot; chart"' in report
        assert report.count('<img class="opt-img" src="data:image/webp;base64,') == 2
        assert report.count('<img class="il-img" src="data:image/webp;base64,') == 1
        assert "[image not included]" not in report
        # The question without images gets no thumbnails or empty boxes.
        assert report.count('class="opt-img"') == 2

        # Dangling references (an option, the prompt and the canvas image) render as
        # placeholders, not an error.
        for image_id in (red_id, prompt_id, s.image_id):
            await _delete_image_row_async(image_id)
        report = _report(s, session_id)
        assert report.count('<img class="opt-img" src="data:image/webp;base64,') == 1
        assert 'class="q-img"' not in report
        assert report.count('<p class="q-img-missing"><span class="img-missing">') == 1
        assert 'class="il-img"' not in report
        assert report.count('<p class="il-note"><span class="img-missing">') == 1
        assert report.count("[image not included]") == 3


async def test_report_only_embeds_images_from_the_sessions_course(base_url, admin_token):
    """
    A config pointing at another course's image (possible only behind the API's
    back) shows the placeholder rather than embedding that course's picture.
    """
    s = Setup(base_url, admin_token)
    other = Setup(base_url, admin_token)  # a second course with its own image
    own_id = _upload(s, "own.png", _png((20, 160, 60)))
    r = s.add_question(_mc_body(prompt_image_id=own_id, prompt_image_alt="Own chart"))
    assert r.status_code == 201, r.text
    qid = r.json()["id"]
    async with Game(s, 1) as g:
        await g.start_question()
        await _answer_mc(g, qid, 0)
        await g.show_results()
        await g.host.emit("host_advance", {})
        await g.players[0].wait_for("game_over")
        assert _report(s, g.session_id).count('<img class="q-img"') == 1
        await _sql_async(
            "UPDATE questions SET config = JSON_SET(config, '$.prompt_image_id', :foreign) "
            "WHERE id = :q",
            {"foreign": other.image_id, "q": qid},
        )
        report = _report(s, g.session_id)
    assert '<img class="q-img"' not in report
    assert '<p class="q-img-missing">' in report


async def test_report_without_images_is_unchanged(base_url, admin_token):
    """A game with no images embeds nothing and shows no image placeholders."""
    s = Setup(base_url, admin_token)
    r = s.add_question(_mc_body())
    assert r.status_code == 201, r.text
    async with Game(s, 1) as g:
        await g.start_question()
        await _answer_mc(g, r.json()["id"], 1)
        await g.show_results()
        await g.host.emit("host_advance", {})
        await g.players[0].wait_for("game_over")
        report = _report(s, g.session_id)
    assert "data:image" not in report
    assert "[image not included]" not in report
    assert 'class="opt-img"' not in report

