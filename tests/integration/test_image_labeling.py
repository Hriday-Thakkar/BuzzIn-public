"""
Integration tests for T7 MR 1: the image_labeling question type (canvas, classroom)
— validation, service rules, drafts and "I'm done" over Socket.io, results,
summaries, report and export (docs/plans/image-labeling.md, "MR 1" test list).

Scoring across whole games (full board, partial credit, distractors,
COMPLETENESS, a partial board) is covered by the image_labeling scenarios in
scenarios/, run by test_game_flow.py. Finalize-failure isolation is a unit test
(tests/unit/test_image_labeling_finalize.py), since the server's record_answer
can't be made to fail from here.

Every test that opens a room closes it, so repeated runs don't fill MAX_ROOMS.
"""
from __future__ import annotations

import asyncio
import copy
import io
import json
import os
import uuid

import httpx
import pytest
from PIL import Image

from .conftest import _admin_headers, create_guest_tokens
from .engine.socket_client import TestSocketClient

_TIMEOUT = 30.0

SPOTS = [
    {"id": "spotaaaa", "x": 0.2, "y": 0.3},
    {"id": "spotbbbb", "x": 0.7, "y": 0.6},
]
LABELS = [
    {"id": "labelaaa", "text": "Aorta"},
    {"id": "labelbbb", "text": "Atrium"},
    {"id": "labelccc", "text": "Valve"},  # distractor
]
CORRECT = {"spotaaaa": "labelaaa", "spotbbbb": "labelbbb"}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _png(w: int = 800, h: int = 600) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), "white").save(buf, "PNG")
    return buf.getvalue()


def _labeling_body(image_id: str, **overrides) -> dict:
    body = {
        "type": "image_labeling",
        "grading_type": "ACCURACY",
        "prompt": "Label the heart",
        "time_limit_seconds": 60,
        "points_value": 10,
        "config": {
            "canvas_image_id": image_id,
            "canvas_image_alt": "Diagram of the heart",
            "spots": copy.deepcopy(SPOTS),
            "labels": copy.deepcopy(LABELS),
        },
        "answer_data": {"correct": dict(CORRECT)},
    }
    body.update(overrides)
    return body


class Setup:
    """A course with one canvas image and a game, created through the API."""

    def __init__(self, base_url: str, admin_token: str, image_size=(800, 600)):
        self.base_url = base_url
        self.admin_token = admin_token
        self.h = _admin_headers(admin_token)
        r = httpx.post(
            f"{base_url}/api/admin/courses",
            json={"name": f"Labeling {uuid.uuid4().hex[:8]}", "semester": "Test"},
            headers=self.h,
            timeout=_TIMEOUT,
        )
        assert r.status_code == 201, r.text
        self.course_id = r.json()["id"]
        r = httpx.post(
            f"{base_url}/api/game/courses/{self.course_id}/images",
            files={"file": ("heart.png", _png(*image_size), "image/png")},
            headers=self.h,
            timeout=_TIMEOUT,
        )
        assert r.status_code == 201, r.text
        self.image_id = r.json()["id"]
        r = httpx.post(
            f"{base_url}/api/game/games",
            json={"course_id": self.course_id, "title": "Heart quiz"},
            headers=self.h,
            timeout=_TIMEOUT,
        )
        assert r.status_code == 201, r.text
        self.game_id = r.json()["id"]

    def add_question(self, body: dict) -> httpx.Response:
        return httpx.post(
            f"{self.base_url}/api/game/games/{self.game_id}/questions",
            json=body,
            headers=self.h,
            timeout=_TIMEOUT,
        )

    def add_labeling(self, **overrides) -> int:
        r = self.add_question(_labeling_body(self.image_id, **overrides))
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def question_url(self, qid: int) -> str:
        return f"{self.base_url}/api/game/games/{self.game_id}/questions/{qid}"


class Game:
    """A room with a connected host and players, for socket-level tests."""

    def __init__(self, setup: Setup, n_players: int):
        self.s = setup
        self.n = n_players

    async def __aenter__(self) -> Game:
        s = self.s
        r = httpx.post(
            f"{s.base_url}/api/game/rooms",
            json={"course_id": s.course_id, "game_id": s.game_id},
            headers=s.h,
            timeout=_TIMEOUT,
        )
        assert r.status_code == 201, r.text
        self.room = r.json()["room_code"]
        self.session_id = r.json()["session_id"]
        self.host = None
        self.players = []
        try:
            await self._join()
        except BaseException:
            await self.__aexit__()  # never leave an open room behind
            raise
        return self

    async def _join(self) -> None:
        s = self.s
        # get_db commits after the response is sent, so the new session can be
        # invisible for a moment (pre-existing on main); wait until it's there
        # before joining, or join_room can't find it.
        for _ in range(50):
            r = httpx.get(f"{s.base_url}/api/game/rooms/{self.room}", headers=s.h, timeout=_TIMEOUT)
            if r.status_code == 200:
                break
            await asyncio.sleep(0.05)
        self.host = TestSocketClient(s.base_url, s.admin_token, "host")
        await self.host.connect()
        await self.host.emit("join_room", {"room_code": self.room, "role": "HOST"})
        await self.host.wait_for("sync_state")
        self.tokens = create_guest_tokens(s.base_url, self.room, self.n)
        for i, tok in enumerate(self.tokens):
            p = TestSocketClient(s.base_url, tok, f"p{i}")
            await p.connect()
            await p.emit("join_room", {"room_code": self.room, "role": "PLAYER"})
            await p.wait_for("sync_state")
            self.players.append(p)

    async def __aexit__(self, *exc) -> None:
        for c in [self.host, *self.players]:
            if c is not None:
                await c.disconnect()
        httpx.delete(
            f"{self.s.base_url}/api/game/sessions/{self.session_id}",
            headers=self.s.h,
            timeout=_TIMEOUT,
        )

    async def start_question(self) -> int:
        await self.host.emit("host_advance", {})
        await self.host.wait_for("new_question")
        payloads = [await p.wait_for("new_question") for p in self.players]
        return payloads[0]["questionId"]

    async def show_results(self) -> tuple[dict, list[dict]]:
        await self.host.emit("host_advance", {})
        host = await self.host.wait_for("question_results")
        return host, [await p.wait_for("question_results") for p in self.players]

    async def draft(self, player, qid: int, placements: dict) -> None:
        await player.emit("update_placements", {"question_id": qid, "placements": placements})

    async def done(self, player, qid: int, placements: dict, ms: int = 999999) -> None:
        await player.emit(
            "submit_answer",
            {"question_id": qid, "answer_data": {"placements": placements}, "answer_time_ms": ms},
        )

    async def score_rows(self, qid: int) -> list[tuple]:
        import sqlalchemy as sa
        from sqlalchemy.ext.asyncio import create_async_engine

        engine = create_async_engine(
            f"mysql+asyncmy://root:{os.environ['MYSQL_ROOT_PASSWORD']}"
            f"@{os.environ.get('MYSQL_HOST', 'localhost')}:3306/buzzer"
        )
        async with engine.connect() as conn:
            rows = (
                await conn.execute(
                    sa.text(
                        "SELECT user_id, points_awarded, answer_time_ms, answer_data "
                        "FROM session_scores WHERE session_id = :s AND question_id = :q"
                    ),
                    {"s": self.session_id, "q": qid},
                )
            ).all()
        await engine.dispose()
        return [
            (r[0], r[1], r[2], json.loads(r[3]) if isinstance(r[3], str) else r[3])
            for r in rows
        ]


def _no_errors(*clients) -> bool:
    return all(c._queues["error"].empty() for c in clients)


@pytest.fixture()
def setup(base_url, admin_token) -> Setup:
    return Setup(base_url, admin_token)


# ---------------------------------------------------------------------------
# Validation (HTTP)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name,change",
    [
        ("one-spot", lambda b: (b["config"]["spots"].pop(), b["answer_data"]["correct"].pop("spotbbbb"))),
        ("seven-spots", lambda b: b["config"]["spots"].extend(
            {"id": f"spotx{i}xx", "x": 0.05 + i * 0.15, "y": 0.9} for i in range(5))),
        ("too-few-labels", lambda b: b["config"]["labels"].__delitem__(slice(1, 3))),
        ("nine-labels", lambda b: b["config"]["labels"].extend(
            {"id": f"lbl{i}xxxx", "text": f"Extra {i}"} for i in range(6))),
        ("duplicate-label", lambda b: b["config"]["labels"][2].update(text=" aorta ")),
        ("label-over-40", lambda b: b["config"]["labels"][2].update(text="x" * 41)),
        ("bool-coordinate", lambda b: b["config"]["spots"][0].update(x=True)),
        ("out-of-range", lambda b: b["config"]["spots"][0].update(y=1.5)),
        ("correct-missing-spot", lambda b: b["answer_data"]["correct"].pop("spotbbbb")),
        ("correct-repeats-label", lambda b: b["answer_data"]["correct"].update(spotbbbb="labelaaa")),
        ("correct-unknown-label", lambda b: b["answer_data"]["correct"].update(spotbbbb="nolabel9")),
        ("time-under-20", lambda b: b.update(time_limit_seconds=19)),
        ("prompt-image", lambda b: b["config"].update(prompt_image_id="{img}", prompt_image_alt="x")),
        ("canvas-null", lambda b: b["config"].update(canvas_image_id=None)),
        ("foreign-key", lambda b: b["config"].update(maxLength=10)),
    ],
)
def test_invalid_questions_are_422(setup, name, change):
    body = _labeling_body(setup.image_id)
    change(body)
    body = json.loads(json.dumps(body).replace("{img}", setup.image_id))
    r = setup.add_question(body)
    assert r.status_code == 422, (name, r.text)


def test_spots_too_close_are_422_aspect_corrected(base_url, admin_token):
    s = Setup(base_url, admin_token, image_size=(1000, 250))  # 4:1
    body = _labeling_body(s.image_id)
    # 0.1 apart vertically on a 4:1 image is only 0.025 image-widths.
    body["config"]["spots"][1].update(x=0.2, y=0.4)
    r = s.add_question(body)
    assert r.status_code == 422, r.text
    assert "too close" in json.dumps(r.json())
    # 0.05 apart horizontally is fine.
    body["config"]["spots"][1].update(x=0.25, y=0.3)
    assert s.add_question(body).status_code == 201


def test_labels_are_shuffled_on_save(setup):
    qid = setup.add_labeling()
    body = _labeling_body(setup.image_id)
    orders = set()
    for _ in range(20):
        r = httpx.put(setup.question_url(qid), json={"config": body["config"]}, headers=setup.h, timeout=_TIMEOUT)
        assert r.status_code == 200, r.text
        orders.add(tuple(lb["id"] for lb in r.json()["config"]["labels"]))
    assert len(orders) > 1
    assert all(set(o) == {lb["id"] for lb in LABELS} for o in orders)


def test_unchanged_image_edit_survives_a_deleted_image_row(setup):
    qid = setup.add_labeling()
    from .test_images import _delete_image_row

    _delete_image_row(setup.image_id)
    r = httpx.put(setup.question_url(qid), json={"time_limit_seconds": 45}, headers=setup.h, timeout=_TIMEOUT)
    assert r.status_code == 200, r.text
    moved = _labeling_body(setup.image_id)["config"]
    moved["spots"][0]["x"] = 0.05
    r = httpx.put(setup.question_url(qid), json={"config": moved}, headers=setup.h, timeout=_TIMEOUT)
    assert r.status_code == 422, r.text
    assert "no longer exists" in r.json()["message"]


def test_type_change_into_image_labeling(setup):
    r = setup.add_question(
        {
            "type": "fill_in_the_blank",
            "grading_type": "COMPLETENESS",
            "prompt": "Name a chamber",
            "config": {"maxLength": 20},
            "answer_data": {},
        }
    )
    assert r.status_code == 201, r.text
    qid = r.json()["id"]
    # The editor's type-change rule drops keys the new type doesn't use (maxLength).
    body = _labeling_body(setup.image_id)
    r = httpx.put(
        setup.question_url(qid),
        json={k: body[k] for k in ("type", "grading_type", "config", "answer_data", "time_limit_seconds")},
        headers=setup.h,
        timeout=_TIMEOUT,
    )
    assert r.status_code == 200, r.text
    # ...and keeping maxLength is rejected for this type.
    body["config"]["maxLength"] = 20
    r = httpx.put(setup.question_url(qid), json={"config": body["config"]}, headers=setup.h, timeout=_TIMEOUT)
    assert r.status_code == 422, r.text


# ---------------------------------------------------------------------------
# Export / import
# ---------------------------------------------------------------------------


def test_export_import_round_trip_keeps_spots_and_answer(setup, base_url, admin_token):
    setup.add_labeling()
    r = httpx.get(f"{base_url}/api/game/games/{setup.game_id}/export", headers=setup.h, timeout=_TIMEOUT)
    assert r.status_code == 200, r.text
    assert r.json()["questions"][0]["config"]["canvas_image_id"] == "img1"
    target = Setup(base_url, admin_token)
    r = httpx.post(
        f"{base_url}/api/game/games/import",
        params={"course_id": target.course_id},
        files={"file": ("g.json", r.content, "application/json")},
        headers=setup.h,
        timeout=_TIMEOUT,
    )
    assert r.status_code == 201, r.text
    q = httpx.get(
        f"{base_url}/api/game/games/{r.json()['game_id']}/questions", headers=setup.h, timeout=_TIMEOUT
    ).json()[0]
    assert q["config"]["spots"] == SPOTS
    assert q["answer_data"] == {"correct": CORRECT}
    assert q["config"]["canvas_image_id"] != setup.image_id


def test_export_refuses_a_dangling_canvas_image(setup, base_url):
    setup.add_labeling()
    from .test_images import _delete_image_row

    _delete_image_row(setup.image_id)
    r = httpx.get(f"{base_url}/api/game/games/{setup.game_id}/export", headers=setup.h, timeout=_TIMEOUT)
    assert r.status_code == 409, r.text
    assert "Question 1" in r.json()["message"]


# ---------------------------------------------------------------------------
# Gameplay over Socket.io
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "answer",
    [
        {"placements": {"nospot99": "labelaaa"}},
        {"placements": {"spotaaaa": "nolabel9"}},
        {"placements": {"spotaaaa": "labelaaa", "spotbbbb": "labelaaa"}},
        {"placements": {}},
        {"placements": [["spotaaaa", "labelaaa"]]},
        {"placements": {"spotaaaa": "labelaaa"}, "extra": 1},
        {"placements": {"spotaaaa": True}},
    ],
    ids=["unknown-spot", "unknown-label", "duplicate-label", "empty", "list", "extra-key", "bool-label"],
)
async def test_invalid_done_is_an_error_with_no_score(setup, answer):
    qid = setup.add_labeling()
    async with Game(setup, 1) as g:
        await g.start_question()
        p = g.players[0]
        await p.emit("submit_answer", {"question_id": qid, "answer_data": answer, "answer_time_ms": 100})
        err = await p.wait_for("error")
        assert "placements" in err["message"].lower()
        assert await g.score_rows(qid) == []


async def test_drafts_done_and_results(setup):
    """Draft-only, Done, a late draft after Done, an invalid draft, and results."""
    qid = setup.add_labeling()
    async with Game(setup, 3) as g:
        await g.start_question()
        p1, p2, p3 = g.players
        await g.draft(p1, qid, dict(CORRECT))  # draft only
        await g.done(p2, qid, {"spotaaaa": "labelaaa", "spotbbbb": "labelccc"})  # 1 of 2
        ack = await p2.wait_for("answer_received")
        assert ack["pointsAwarded"] == 5.0
        status = await g.host.wait_for("answer_status")
        assert status["answeredCount"] == 1  # "answered" counts Done only
        await g.draft(p2, qid, dict(CORRECT))  # after Done: ignored
        await g.draft(p3, qid, {"nospot99": "labelaaa"})  # invalid: ignored silently
        await asyncio.sleep(0.5)

        host, (r1, r2, r3) = await g.show_results()
        assert host["totalAnswered"] == 2
        assert host["answerDistribution"]["spotaaaa:labelaaa"] == 2
        assert host["answerReveal"] == {"type": "image_labeling", "correct": CORRECT}
        assert r1["yourPoints"] == 10.0 and r1["yourAnswer"] == {"placements": CORRECT}
        assert r2["yourPoints"] == 5.0
        assert r2["yourAnswer"]["placements"]["spotbbbb"] == "labelccc"
        assert r3["yourPoints"] == 0 and r3["yourAnswer"] is None
        rows = await g.score_rows(qid)
        assert len(rows) == 2
        # Answer times are server-measured, never the client's 999999.
        assert all(0 <= ms <= 60000 for _, _, ms, _ in rows)
        assert _no_errors(*g.players)


async def test_new_question_payload_leaks_no_answer(setup):
    qid = setup.add_labeling()
    async with Game(setup, 1) as g:
        await g.host.emit("host_advance", {})
        await g.host.wait_for("new_question")
        payload = await g.players[0].wait_for("new_question")
        assert payload["questionId"] == qid
        assert "correct" not in json.dumps(payload)
        assert "answer_data" not in payload


async def test_cleared_draft_gets_no_score_row(setup):
    qid = setup.add_labeling()
    async with Game(setup, 1) as g:
        await g.start_question()
        p = g.players[0]
        await g.draft(p, qid, dict(CORRECT))
        await g.draft(p, qid, {})  # the player cleared the board
        await asyncio.sleep(0.3)
        _, (res,) = await g.show_results()
        assert res["yourAnswer"] is None
        assert await g.score_rows(qid) == []


async def test_draft_while_locked_is_ignored_without_error(setup):
    qid = setup.add_labeling()
    async with Game(setup, 1) as g:
        await g.start_question()
        p = g.players[0]
        await g.draft(p, qid, {"spotaaaa": "labelaaa"})  # 1 of 2
        await asyncio.sleep(0.2)
        await g.host.emit("host_lock_question", {})
        await p.wait_for("question_locked")
        await g.draft(p, qid, dict(CORRECT))  # refused: locked
        await asyncio.sleep(0.3)
        _, (res,) = await g.show_results()
        # The pre-lock board was scored, not the refused full board.
        assert res["yourPoints"] == 5.0
        assert res["yourAnswer"] == {"placements": {"spotaaaa": "labelaaa"}}
        assert _no_errors(p)


async def test_rapid_updates_keep_the_last_board(setup):
    """
    Each event runs in its own server task, so rapid taps used to be stored out of
    order (5 of 10 bursts in MR 1's review). The last board sent must be the one
    scored, for every player, on every question (15 bursts per run).
    """
    qids = [setup.add_labeling() for _ in range(3)]
    # The empty board takes a faster path (delete, not write), which is what makes
    # out-of-order finishing likely; it must be in the mix.
    boards = [
        {"spotaaaa": "labelaaa"},
        {},
        {"spotaaaa": "labelbbb"},
        {"spotaaaa": "labelaaa", "spotbbbb": "labelbbb"},
        {},
        {"spotaaaa": "labelccc"},
    ]
    async with Game(setup, 5) as g:
        for q_index, qid in enumerate(qids):
            if q_index:
                await g.host.emit("host_advance", {})  # RESULTS -> next question
                await g.host.wait_for("new_question")
                for p in g.players:
                    await p.wait_for("new_question")
            else:
                await g.start_question()
            last = {}
            for i, p in enumerate(g.players):
                for n in range(15):  # 15 taps with no gap between them
                    board = boards[(i + n + q_index) % len(boards)]
                    await g.draft(p, qid, board)
                last[p.label] = board
            await asyncio.sleep(1.0)
            _, results = await g.show_results()
            for p, res in zip(g.players, results):
                expected = {"placements": last[p.label]} if last[p.label] else None
                assert res["yourAnswer"] == expected, (q_index, p.label)


async def test_done_and_finalize_race_scores_once(setup):
    qid = setup.add_labeling()
    async with Game(setup, 1) as g:
        await g.start_question()
        p = g.players[0]
        await g.draft(p, qid, dict(CORRECT))
        await asyncio.sleep(0.2)
        # Done and the host's advance at the same moment.
        await asyncio.gather(g.done(p, qid, dict(CORRECT)), g.host.emit("host_advance", {}))
        await g.host.wait_for("question_results")
        await asyncio.sleep(0.5)
        assert len(await g.score_rows(qid)) == 1


async def test_update_after_results_is_ignored(setup):
    """(B) Once results start, the question is final: later updates change nothing."""
    qid = setup.add_labeling()
    async with Game(setup, 1) as g:
        await g.start_question()
        p = g.players[0]
        await g.draft(p, qid, {"spotaaaa": "labelaaa"})
        await asyncio.sleep(0.3)
        await g.show_results()
        await g.draft(p, qid, dict(CORRECT))  # after results: ignored
        await asyncio.sleep(0.3)
        rows = await g.score_rows(qid)
        assert [pts for _, pts, _, _ in rows] == [5.0]
        assert _no_errors(p)


async def _redis_or_skip():
    """
    A Redis client, or skip: docker-compose doesn't publish Redis to the host,
    so these checks only run where Redis is reachable (set REDIS_HOST, e.g. when
    running the suite inside the compose network).
    """
    import redis.asyncio as aioredis

    client = aioredis.Redis(
        host=os.environ.get("REDIS_HOST", "localhost"), port=6379, decode_responses=True
    )
    try:
        await client.ping()
    except Exception:
        pytest.skip("Redis isn't reachable from the test runner (set REDIS_HOST)")
    return client


async def test_draft_hash_has_a_ttl_and_is_removed_at_results(setup):
    """(B) The draft hash carries a TTL whenever it exists, and finalize deletes it."""
    qid = setup.add_labeling()
    async with Game(setup, 1) as g:
        r = await _redis_or_skip()
        await g.start_question()
        await g.draft(g.players[0], qid, {"spotaaaa": "labelaaa"})
        await asyncio.sleep(0.3)
        key = f"session:{g.session_id}:draft:{qid}"
        assert 0 < await r.ttl(key) <= 7200
        await g.show_results()
        assert not await r.exists(key)


async def test_deleting_the_session_removes_drafts(setup):
    qid = setup.add_labeling()
    g = Game(setup, 1)
    await g.__aenter__()
    try:
        r = await _redis_or_skip()
        await g.start_question()
        await g.draft(g.players[0], qid, {"spotaaaa": "labelaaa"})
        await asyncio.sleep(0.3)
        key = f"session:{g.session_id}:draft:{qid}"
        assert await r.exists(key)
    finally:
        await g.__aexit__()  # deletes the session
    assert not await r.exists(key)


async def test_reconnect_gets_draft_and_the_phone_wins(setup):
    """(C) A reconnect gets the stored board; the re-sent board wins until the lock."""
    qid = setup.add_labeling()
    async with Game(setup, 1) as g:
        await g.start_question()
        p = g.players[0]
        await g.draft(p, qid, {"spotaaaa": "labelaaa"})
        await asyncio.sleep(0.3)
        await p.disconnect()
        # Reconnect (same user, new socket): the late-join question carries the board.
        p2 = TestSocketClient(setup.base_url, g.tokens[0], "p0-again")
        await p2.connect()
        g.players[0] = p2
        await p2.emit("join_room", {"room_code": g.room, "role": "PLAYER"})
        await p2.wait_for("sync_state")
        nq = await p2.wait_for("new_question")
        assert nq["draftPlacements"] == {"spotaaaa": "labelaaa"}
        # The board kept changes made offline and re-sends them: the server follows.
        await g.draft(p2, qid, dict(CORRECT))
        await asyncio.sleep(0.3)
        # While locked, a further change is ignored.
        await g.host.emit("host_lock_question", {})
        await p2.wait_for("question_locked")
        await g.draft(p2, qid, {"spotaaaa": "labelccc"})
        await asyncio.sleep(0.3)
        _, (res,) = await g.show_results()
        assert res["yourAnswer"] == {"placements": CORRECT}
        assert res["yourPoints"] == 10.0


async def test_answer_time_across_a_pause(setup):
    """(A) elapsed_ms is question time: a long pause doesn't add to it."""
    qid = setup.add_labeling()
    async with Game(setup, 1) as g:
        await g.start_question()
        p = g.players[0]
        await asyncio.sleep(1.0)
        await g.draft(p, qid, dict(CORRECT))  # at about 1 s
        await asyncio.sleep(0.5)
        await g.host.emit("host_lock_question", {})  # pause
        await p.wait_for("question_locked")
        await asyncio.sleep(3.0)  # a long pause
        await g.host.emit("host_lock_question", {})  # unlock
        await p.wait_for("question_unlocked")
        await g.show_results()
        [(_, _, ms, _)] = await g.score_rows(qid)
        # Correct is ~1000 ms plus socket latency; counting the pause would give ~4500 ms. The
        # bound sits between the two, so a loaded machine passes and the bug still fails.
        assert 800 <= ms <= 3900, ms


# ---------------------------------------------------------------------------
# Summaries and report after an edit
# ---------------------------------------------------------------------------


async def test_report_and_summaries_survive_a_deleted_spot(setup, base_url):
    qid = setup.add_labeling()
    async with Game(setup, 1) as g:
        await g.start_question()
        await g.done(g.players[0], qid, dict(CORRECT))
        await g.players[0].wait_for("answer_received")
        await g.show_results()
        await g.host.emit("host_advance", {})  # last question → game over
        over = await g.players[0].wait_for("game_over")
        summary = over["questionSummary"][0]
        assert summary["answerReveal"] == {"type": "image_labeling", "correct": CORRECT}
        session_id = g.session_id
        # Remove spot 2 after the session was played (session is COMPLETED now).
        body = _labeling_body(setup.image_id)
        body["config"]["spots"] = body["config"]["spots"][:1] + [
            {"id": "spotcccc", "x": 0.5, "y": 0.9}
        ]
        body["answer_data"]["correct"] = {"spotaaaa": "labelaaa", "spotcccc": "labelbbb"}
        r = httpx.put(setup.question_url(qid), json={"config": body["config"], "answer_data": body["answer_data"]},
                      headers=setup.h, timeout=_TIMEOUT)
        assert r.status_code == 200, r.text
        r = httpx.get(f"{base_url}/api/game/sessions/{session_id}/report", headers=setup.h, timeout=_TIMEOUT)
        assert r.status_code == 200, r.text
        assert 'class="il-svg"' in r.text
        assert "Most common wrong label" in r.text


async def test_report_uses_the_real_shape_for_questions_sharing_an_image(base_url, admin_token):
    """Two labeling questions on one 4:1 diagram both render at 4:1 in the report."""
    s = Setup(base_url, admin_token, image_size=(1000, 250))
    qids = [s.add_labeling(), s.add_labeling(prompt="Label it again")]
    async with Game(s, 1) as g:
        for n, qid in enumerate(qids):
            if n:
                await g.host.emit("host_advance", {})
                await g.host.wait_for("new_question")
                await g.players[0].wait_for("new_question")
            else:
                await g.start_question()
            await g.done(g.players[0], qid, dict(CORRECT))
            await g.players[0].wait_for("answer_received")
            await g.show_results()
        await g.host.emit("host_advance", {})  # game over
        await g.players[0].wait_for("game_over")
        r = httpx.get(f"{base_url}/api/game/sessions/{g.session_id}/report", headers=s.h, timeout=_TIMEOUT)
        assert r.status_code == 200, r.text
        assert r.text.count("aspect-ratio:1000/250") == 2
        assert "aspect-ratio:1000/750" not in r.text


async def test_completeness_reveal_carries_the_mapping(base_url, setup):
    """COMPLETENESS keeps type "completeness" but includes the intended labels."""
    qid = setup.add_labeling(grading_type="COMPLETENESS")
    async with Game(setup, 1) as g:
        await g.start_question()
        await g.done(g.players[0], qid, {"spotaaaa": "labelccc"})  # wrong, still full marks
        ack = await g.players[0].wait_for("answer_received")
        assert ack["pointsAwarded"] == 10.0
        host, (mine,) = await g.show_results()
        assert host["answerReveal"] == {"type": "completeness", "correct": CORRECT}
        assert mine["answerReveal"] == {"type": "completeness", "correct": CORRECT}
        await g.host.emit("host_advance", {})  # game over
        over = await g.players[0].wait_for("game_over")
        assert over["questionSummary"][0]["answerReveal"]["correct"] == CORRECT
        r = httpx.get(
            f"{base_url}/api/game/sessions/{g.session_id}/report", headers=setup.h, timeout=_TIMEOUT
        )
        assert r.status_code == 200, r.text
        assert "Atrium" in r.text  # the intended label is shown even without "% right"
