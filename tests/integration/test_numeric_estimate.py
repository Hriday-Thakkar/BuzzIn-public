"""
Integration tests for the numeric_estimate question type (T7, the party type;
docs/plans/numeric-estimate.md), against the live Docker stack.

API: create / update validation, access control, the live-session guard, export and
import. Gameplay (real sockets): what players are sent (and never sent), tiered
scoring, the reveal and histogram bins, rejected answers, boundary values, what is
stored, a double submit, COMPLETENESS, and the session report after an edit.

The scoring maths itself is unit-tested without Docker in
tests/unit/test_numeric_estimate.py; the end-to-end scoring across four players is
the `numeric_estimate_tiers_and_edges` scenario in test_game_flow.py.
"""

from __future__ import annotations

import asyncio
import copy
import json
import uuid

import httpx
import pytest

from .conftest import _admin_headers, create_guest_tokens
from .engine.socket_client import TestSocketClient

_T = 10.0
SECRET_KEYS = {"target", "full_tolerance", "partial_tolerance", "partial_fraction"}

CONFIG = {"min": 0, "max": 100, "unit": "m"}
ANSWER = {
    "target": 50,
    "full_tolerance": 5,
    "partial_tolerance": 20,
    "partial_fraction": 0.5,
}
REVEAL = {  # for CONFIG and ANSWER above
    "type": "numeric_estimate",
    "target": 50,
    "fullTolerance": 5,
    "partialTolerance": 20,
    "partialFraction": 0.5,
    "targetText": "50",
    "fullToleranceText": "5",
    "partialToleranceText": "20",
    "targetBin": 5,
    "fullBins": [4, 5],
    "partialBins": [3, 6],
}


def body(config=None, answer=None, **top) -> dict:
    out = {
        "type": "numeric_estimate",
        "grading_type": "ACCURACY",
        "prompt": "How tall is the tower?",
        "config": copy.deepcopy(CONFIG if config is None else config),
        "answer_data": copy.deepcopy(ANSWER if answer is None else answer),
        "points_value": 1000,
        "time_limit_seconds": 30,
    }
    out.update(top)
    return out


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def all_keys(obj) -> set[str]:
    """Every dict key anywhere inside a payload."""
    if isinstance(obj, dict):
        return set(obj) | {k for v in obj.values() for k in all_keys(v)}
    if isinstance(obj, list):
        return {k for v in obj for k in all_keys(v)}
    return set()


@pytest.fixture()
def host_game(base_url, host_setup):
    """A game in the host's own course, created through the host API."""
    h = auth(host_setup["token"])
    r = httpx.post(
        f"{base_url}/api/game/games",
        json={
            "course_id": host_setup["course_id"],
            "title": f"Numeric {uuid.uuid4().hex[:6]}",
        },
        headers=h,
        timeout=_T,
    )
    assert r.status_code == 201, r.text
    game_id = r.json()["id"]
    yield {
        "game_id": game_id,
        "course_id": host_setup["course_id"],
        "h": h,
        "url": f"{base_url}/api/game/games/{game_id}",
    }
    httpx.delete(f"{base_url}/api/game/games/{game_id}", headers=h, timeout=_T)


def add(g, payload) -> httpx.Response:
    # json.dumps, not httpx's json=: httpx refuses to encode NaN/Infinity, which is
    # exactly the hostile input some of these cases send.
    return httpx.post(
        f"{g['url']}/questions",
        content=json.dumps(payload),
        headers={**g["h"], "Content-Type": "application/json"},
        timeout=_T,
    )


def questions(g) -> list[dict]:
    r = httpx.get(f"{g['url']}/questions", headers=g["h"], timeout=_T)
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------------------
# Authoring: create
# ---------------------------------------------------------------------------


def test_host_creates_accuracy_and_completeness_questions(host_game):
    r = add(host_game, body())
    assert r.status_code == 201, r.text
    assert r.json()["type"] == "numeric_estimate"
    assert r.json()["config"] == CONFIG and r.json()["answer_data"] == ANSWER

    r = add(
        host_game,
        body(config={"min": -1, "max": 1}, answer={}, grading_type="COMPLETENESS"),
    )
    assert r.status_code == 201, r.text


def test_an_admin_can_author_through_the_host_route(base_url, admin_token, host_game):
    r = httpx.post(
        f"{host_game['url']}/questions",
        json=body(),
        headers=auth(admin_token),
        timeout=_T,
    )
    assert r.status_code == 201, r.text


INVALID = {
    "missing min": body(config={"max": 10}),
    "min equals max": body(config={"min": 5, "max": 5}),
    "boolean min": body(config={"min": True, "max": 10}),
    "string max": body(config={"min": 0, "max": "10"}),
    "NaN min": body(config={"min": float("nan"), "max": 10}),
    "infinite max": body(config={"min": 0, "max": float("inf")}),
    "huge int": body(config={"min": 10**400, "max": 10**401}),
    "a secret in the public config": body(config={**CONFIG, "target": 50}),
    "range too narrow": body(config={"min": 0, "max": 1e-300}),
    "padded unit": body(config={**CONFIG, "unit": " m "}),
    "control character in unit": body(config={**CONFIG, "unit": "a\nb"}),
    "unit too long": body(config={**CONFIG, "unit": "x" * 21}),
    "missing target": body(answer={"full_tolerance": 1}),
    "target outside the range": body(answer={"target": 500, "full_tolerance": 1}),
    "boolean target": body(answer={"target": True, "full_tolerance": 1}),
    "negative tolerance": body(answer={"target": 5, "full_tolerance": -1}),
    "tolerance wider than the range": body(answer={"target": 5, "full_tolerance": 101}),
    "partial not wider than full": body(
        answer={
            "target": 5,
            "full_tolerance": 5,
            "partial_tolerance": 5,
            "partial_fraction": 0.5,
        }
    ),
    "partial fraction of 1": body(
        answer={
            "target": 5,
            "full_tolerance": 1,
            "partial_tolerance": 5,
            "partial_fraction": 1,
        }
    ),
    "tolerance without a fraction": body(
        answer={"target": 5, "full_tolerance": 1, "partial_tolerance": 5}
    ),
    "a typo'd answer key": body(answer={"target": 5, "full_tolerence": 1}),
}


@pytest.mark.parametrize("payload", INVALID.values(), ids=INVALID)
def test_invalid_questions_are_422(host_game, payload):
    r = add(host_game, payload)
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert any(item["msg"].startswith("Value error, ") for item in detail), detail
    assert questions(host_game) == []  # nothing was created


def test_completeness_still_validates_the_config(host_game):
    r = add(
        host_game,
        body(config={"min": 5, "max": 5}, answer={}, grading_type="COMPLETENESS"),
    )
    assert r.status_code == 422, r.text


# ---------------------------------------------------------------------------
# Authoring: update validates exactly like create
# ---------------------------------------------------------------------------


def test_update_enforces_the_same_rules_as_create(host_game):
    qid = add(host_game, body()).json()["id"]
    url = f"{host_game['url']}/questions/{qid}"

    def put(payload):
        return httpx.put(url, json=payload, headers=host_game["h"], timeout=_T)

    assert put({"config": {"min": 5, "max": 5}}).status_code == 422
    assert put({"answer_data": {"target": 500, "full_tolerance": 1}}).status_code == 422
    assert (
        put({"config": {**CONFIG, "unit": " m "}}).status_code == 422
    )  # not normalised on save
    assert put({"config": {**CONFIG, "target": 50}}).status_code == 422
    # Nothing above changed the stored question.
    stored = questions(host_game)[0]
    assert stored["config"] == CONFIG and stored["answer_data"] == ANSWER

    r = put({"prompt": "Now with a new prompt"})
    assert r.status_code == 200, r.text
    r = put({"answer_data": {**ANSWER, "target": 60}})
    assert r.status_code == 200, r.text
    assert questions(host_game)[0]["answer_data"]["target"] == 60


def test_changing_another_type_into_numeric_estimate_needs_a_valid_config(host_game):
    mc = {
        "type": "multiple_choice",
        "grading_type": "ACCURACY",
        "prompt": "Pick one",
        "config": {"options": ["a", "b"]},
        "answer_data": {"answer_points": [1000, 0]},
        "points_value": 1000,
    }
    qid = add(host_game, mc).json()["id"]
    url = f"{host_game['url']}/questions/{qid}"
    r = httpx.put(
        url, json={"type": "numeric_estimate"}, headers=host_game["h"], timeout=_T
    )
    assert r.status_code == 422, (
        r.text
    )  # the old options/answer_points are not a valid estimate
    r = httpx.put(
        url,
        json={"type": "numeric_estimate", "config": CONFIG, "answer_data": ANSWER},
        headers=host_game["h"],
        timeout=_T,
    )
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------------------
# Access control and the live-session guard
# ---------------------------------------------------------------------------


def test_a_host_cannot_touch_a_numeric_question_in_another_course(
    base_url, admin_token, host_setup, host_game
):
    admin_h = _admin_headers(admin_token)
    other_course = httpx.post(
        f"{base_url}/api/admin/courses",
        json={"name": f"Other {uuid.uuid4().hex[:6]}", "semester": "Test"},
        headers=admin_h,
        timeout=_T,
    ).json()["id"]
    other_game = httpx.post(
        f"{base_url}/api/admin/games",
        json={"course_id": other_course, "title": "Not yours"},
        headers=admin_h,
        timeout=_T,
    ).json()["id"]
    qid = httpx.post(
        f"{base_url}/api/admin/games/{other_game}/questions",
        json=body(),
        headers=admin_h,
        timeout=_T,
    ).json()["id"]

    h = auth(host_setup["token"])
    q_url = f"{base_url}/api/game/games/{other_game}/questions"
    assert httpx.post(q_url, json=body(), headers=h, timeout=_T).status_code == 403
    assert (
        httpx.put(
            f"{q_url}/{qid}", json={"prompt": "x"}, headers=h, timeout=_T
        ).status_code
        == 403
    )
    assert httpx.delete(f"{q_url}/{qid}", headers=h, timeout=_T).status_code == 403
    httpx.delete(
        f"{base_url}/api/admin/games/{other_game}", headers=admin_h, timeout=_T
    )


def test_a_live_session_blocks_editing_and_deleting_the_question(base_url, host_game):
    qid = add(host_game, body()).json()["id"]
    r = httpx.post(
        f"{base_url}/api/game/rooms",
        json={"course_id": host_game["course_id"], "game_id": host_game["game_id"]},
        headers=host_game["h"],
        timeout=_T,
    )
    assert r.status_code == 201, r.text
    session_id = r.json()["session_id"]
    try:
        url = f"{host_game['url']}/questions/{qid}"
        assert (
            httpx.put(
                url, json={"prompt": "x"}, headers=host_game["h"], timeout=_T
            ).status_code
            == 409
        )
        assert httpx.delete(url, headers=host_game["h"], timeout=_T).status_code == 409
    finally:
        httpx.delete(
            f"{base_url}/api/game/sessions/{session_id}",
            headers=host_game["h"],
            timeout=_T,
        )


# ---------------------------------------------------------------------------
# Export and import
# ---------------------------------------------------------------------------


def _comparable(q: dict) -> dict:
    keys = (
        "type",
        "grading_type",
        "prompt",
        "config",
        "answer_data",
        "points_value",
        "time_limit_seconds",
    )
    return {k: q[k] for k in keys}


def test_export_then_import_round_trips_numeric_questions(base_url, host_game):
    add(host_game, body())
    add(
        host_game,
        body(
            config={"min": -1, "max": 1, "unit": "r"},
            answer={},
            grading_type="COMPLETENESS",
        ),
    )
    r = httpx.get(f"{host_game['url']}/export", headers=host_game["h"], timeout=_T)
    assert r.status_code == 200, r.text
    bundle = r.json()

    r = httpx.post(
        f"{base_url}/api/game/games/import",
        params={"course_id": host_game["course_id"]},
        files={
            "file": ("numeric.json", json.dumps(bundle).encode(), "application/json")
        },
        headers=host_game["h"],
        timeout=_T,
    )
    assert r.status_code == 201, r.text
    new_id = r.json()["game_id"]
    try:
        copy_ = {"url": f"{base_url}/api/game/games/{new_id}", "h": host_game["h"]}
        assert [_comparable(q) for q in questions(copy_)] == [
            _comparable(q) for q in questions(host_game)
        ]
    finally:
        httpx.delete(
            f"{base_url}/api/game/games/{new_id}", headers=host_game["h"], timeout=_T
        )


def test_an_invalid_numeric_question_in_a_bundle_is_422_and_creates_nothing(
    base_url, host_game
):
    add(host_game, body())
    bundle = httpx.get(
        f"{host_game['url']}/export", headers=host_game["h"], timeout=_T
    ).json()
    bundle["questions"][0]["config"]["max"] = bundle["questions"][0]["config"][
        "min"
    ]  # min == max

    def game_count():
        r = httpx.get(
            f"{base_url}/api/game/courses/{host_game['course_id']}/games",
            headers=host_game["h"],
            timeout=_T,
        )
        return len(r.json())

    before = game_count()
    r = httpx.post(
        f"{base_url}/api/game/games/import",
        params={"course_id": host_game["course_id"]},
        files={"file": ("bad.json", json.dumps(bundle).encode(), "application/json")},
        headers=host_game["h"],
        timeout=_T,
    )
    assert r.status_code == 422, r.text
    assert game_count() == before


# ---------------------------------------------------------------------------
# Gameplay over real sockets
# ---------------------------------------------------------------------------


class Room:
    """A room with a connected host and players, driven by hand."""

    def __init__(self, base_url: str, g: dict, n_players: int):
        self.base_url, self.g, self.n = base_url, g, n_players
        self.host, self.players, self.tokens = None, [], []
        self.session_id = None

    async def __aenter__(self) -> "Room":
        g = self.g
        r = httpx.post(
            f"{self.base_url}/api/game/rooms",
            json={"course_id": g["course_id"], "game_id": g["game_id"]},
            headers=g["h"],
            timeout=_T,
        )
        assert r.status_code == 201, r.text
        self.room, self.session_id = r.json()["room_code"], r.json()["session_id"]
        try:
            await self._join()
        except BaseException:
            await self.__aexit__()
            raise
        return self

    async def _join(self):
        for _ in range(50):  # the new session can be invisible for a moment
            r = httpx.get(
                f"{self.base_url}/api/game/rooms/{self.room}",
                headers=self.g["h"],
                timeout=_T,
            )
            if r.status_code == 200:
                break
            await asyncio.sleep(0.05)
        token = self.g["h"]["Authorization"].split()[1]
        self.host = TestSocketClient(self.base_url, token, "host")
        await self.host.connect()
        await self.host.emit("join_room", {"room_code": self.room, "role": "HOST"})
        self.host_sync = await self.host.wait_for("sync_state")
        self.tokens = create_guest_tokens(self.base_url, self.room, self.n)
        for i, tok in enumerate(self.tokens):
            p = TestSocketClient(self.base_url, tok, f"p{i}")
            await p.connect()
            await p.emit("join_room", {"room_code": self.room, "role": "PLAYER"})
            await p.wait_for("sync_state")
            self.players.append(p)

    async def __aexit__(self, *exc):
        for c in [self.host, *self.players]:
            if c is not None:
                await c.disconnect()
        httpx.delete(
            f"{self.base_url}/api/game/sessions/{self.session_id}",
            headers=self.g["h"],
            timeout=_T,
        )

    async def start_question(self):
        await self.host.emit("host_advance", {})
        host_q = await self.host.wait_for("new_question")
        return host_q, [await p.wait_for("new_question") for p in self.players]

    async def submit(self, player, qid: int, answer_data, ms: int = 5):
        await player.emit(
            "submit_answer",
            {"question_id": qid, "answer_data": answer_data, "answer_time_ms": ms},
        )

    async def show_results(self):
        await self.host.emit("host_advance", {})
        host = await self.host.wait_for("question_results")
        return host, [await p.wait_for("question_results") for p in self.players]

    async def finish(self):
        await self.host.emit("host_advance", {})
        host = await self.host.wait_for("game_over")
        return host, [await p.wait_for("game_over") for p in self.players]


async def one_question_game(base_url, host_game, n_players, payload=None):
    qid = add(host_game, payload or body()).json()["id"]
    room = Room(base_url, host_game, n_players)
    await room.__aenter__()
    return room, qid


async def test_players_get_the_range_and_labels_but_never_the_answer(
    base_url, host_game
):
    room, _ = await one_question_game(base_url, host_game, 2)
    try:
        host_q, player_qs = await room.start_question()
        for payload in [host_q, *player_qs]:
            assert payload["config"] == CONFIG
            assert payload["minText"] == "0" and payload["maxText"] == "100"
            assert payload["binEdges"] == [str(i * 10) for i in range(11)]
            assert not (SECRET_KEYS & all_keys(payload)), payload

        # A player who reconnects mid-question is re-sent the question, with no secrets.
        again = TestSocketClient(base_url, room.tokens[0], "p0-again")
        await again.connect()
        await again.emit("join_room", {"room_code": room.room, "role": "PLAYER"})
        sync = await again.wait_for("sync_state")
        resent = await again.wait_for("new_question")
        assert resent["config"] == CONFIG and len(resent["binEdges"]) == 11
        assert not (SECRET_KEYS & all_keys(sync)) and not (
            SECRET_KEYS & all_keys(resent)
        )
        await again.disconnect()

        # A refreshed host gets the full question back, still with no secrets.
        host2 = TestSocketClient(
            base_url, host_game["h"]["Authorization"].split()[1], "host2"
        )
        await host2.connect()
        await host2.emit("join_room", {"room_code": room.room, "role": "HOST"})
        host_sync = await host2.wait_for("sync_state")
        current = host_sync["currentQuestion"]
        assert current["config"] == CONFIG and len(current["binEdges"]) == 11
        assert not (SECRET_KEYS & all_keys(host_sync))
        await host2.disconnect()
    finally:
        await room.__aexit__()


async def test_tiers_results_distribution_and_summaries(base_url, host_game):
    room, qid = await one_question_game(base_url, host_game, 3)
    try:
        await room.start_question()
        guesses = [50, 60, 95]  # full, partial, none
        for p, v in zip(room.players, guesses):
            await room.submit(p, qid, {"value": v})
        received = [await p.wait_for("answer_received") for p in room.players]
        assert [(r["pointsAwarded"], r["isCorrect"]) for r in received] == [
            (1000, True),
            (500, False),
            (0, False),
        ]

        host_res, player_res = await room.show_results()
        assert host_res["answerReveal"] == REVEAL
        assert host_res["answerDistribution"] == {"5": 1, "6": 1, "9": 1}
        assert [r["yourPoints"] for r in player_res] == [1000, 500, 0]
        assert [r["yourAnswerText"] for r in player_res] == ["50", "60", "95"]
        assert all(r["answerReveal"] == REVEAL for r in player_res)
        # The reveal shows the answer (camelCase), but the stored answer_data keys are
        # never forwarded wholesale.
        assert not (
            {"full_tolerance", "partial_tolerance", "partial_fraction"}
            & all_keys(host_res)
        )

        host_over, player_over = await room.finish()
        item = host_over["questionSummary"][0]
        assert item["answerReveal"] == REVEAL
        assert item["answerDistribution"] == {"5": 1, "6": 1, "9": 1}
        assert item["correctCount"] == 1 and item["totalAnswered"] == 3
        assert item["minText"] == "0" and len(item["binEdges"]) == 11
        for payload, v in zip(player_over, guesses):
            mine = payload["questionSummary"][0]
            assert mine["playerAnswer"] == {"value": v}
            assert mine["playerAnswerText"] == str(v)
            assert mine["answerReveal"] == REVEAL
    finally:
        await room.__aexit__()


BAD_ANSWERS = {
    "boolean": {"value": True},
    "string": {"value": "50"},
    "null": {"value": None},
    "missing value": {"other": 5},
    "below min": {"value": -0.001},
    "above max": {"value": 100.001},
    "NaN": {"value": float("nan")},
    "infinity": {"value": float("inf")},
    "answer_data is a list": ["value", 50],
    "answer_data is a string": "50",
}


async def test_malformed_answers_are_refused_and_a_later_valid_one_is_accepted(
    base_url, host_game
):
    room, qid = await one_question_game(base_url, host_game, 1)
    try:
        await room.start_question()
        p = room.players[0]
        for name, bad in BAD_ANSWERS.items():
            await room.submit(p, qid, bad)
            err = await p.wait_for("error", 5)
            assert "finite numeric 'value'" in err["message"], (name, err)
        assert p._queues["answer_received"].empty(), "a refused answer was acknowledged"

        await room.submit(p, qid, {"value": 0})  # 0 is a legitimate value, just far off
        received = await p.wait_for("answer_received", 5)
        assert received["pointsAwarded"] == 0 and "alreadyAnswered" not in received
    finally:
        await room.__aexit__()


async def test_a_huge_integer_never_reaches_the_handler_and_the_game_goes_on(
    base_url, host_game
):
    """
    The socket.io library refuses an absurdly large integer while decoding the
    packet ("Integer is too large"), before on_submit_answer runs: the server logs
    it and sends no reply. Over HTTP the same value is a clean 422 (the INVALID table
    above). What matters here is that nothing is scored and the server is fine.
    """
    room, qid = await one_question_game(base_url, host_game, 1)
    try:
        await room.start_question()
        p = room.players[0]
        await room.submit(p, qid, {"value": 10**400})
        await asyncio.sleep(1.0)
        assert p._queues["answer_received"].empty() and p._queues["error"].empty()

        await room.submit(p, qid, {"value": 50})  # the room still works
        received = await p.wait_for("answer_received", 5)
        assert received["pointsAwarded"] == 1000 and "alreadyAnswered" not in received
    finally:
        await room.__aexit__()


async def test_both_edges_and_signed_zero_are_accepted(base_url, host_game):
    room, qid = await one_question_game(base_url, host_game, 3)
    try:
        await room.start_question()
        for p, v in zip(room.players, [0, 100, -0.0]):
            await room.submit(p, qid, {"value": v})
        for p in room.players:
            received = await p.wait_for("answer_received", 5)
            assert "alreadyAnswered" not in received
            assert p._queues["error"].empty()
    finally:
        await room.__aexit__()


async def test_only_the_value_is_stored_and_the_server_times_the_answer(
    base_url, host_game
):
    room, qid = await one_question_game(base_url, host_game, 1)
    try:
        await room.start_question()
        junk = {"value": 52, "target": 50, "full_tolerance": 99, "padding": "x" * 500}
        await room.submit(room.players[0], qid, junk, ms=-5)
        await room.players[0].wait_for("answer_received", 5)
        await room.show_results()
        _, player_over = await room.finish()
        mine = player_over[0]["questionSummary"][0]
        assert mine["playerAnswer"] == {"value": 52}
        assert mine["answerTimeMs"] is not None and mine["answerTimeMs"] >= 0
        assert mine["answerTimeMs"] != -5
    finally:
        await room.__aexit__()


async def test_a_burst_of_duplicate_submissions_scores_exactly_once(
    base_url, host_game
):
    room, qid = await one_question_game(base_url, host_game, 1)
    try:
        await room.start_question()
        p = room.players[0]
        await asyncio.gather(*[room.submit(p, qid, {"value": 50}) for _ in range(5)])
        events = [await p.wait_for("answer_received", 5) for _ in range(5)]
        fresh = [e for e in events if not e.get("alreadyAnswered")]
        repeats = [e for e in events if e.get("alreadyAnswered")]
        assert len(fresh) == 1 and len(repeats) == 4, events
        assert fresh[0]["pointsAwarded"] == 1000

        await room.show_results()
        _, player_over = await room.finish()
        assert player_over[0]["yourFinalScore"] == 1000  # not 5000
    finally:
        await room.__aexit__()


async def test_completeness_pays_any_in_range_number_and_still_refuses_out_of_range(
    base_url, host_game
):
    payload = body(
        config={"min": -1, "max": 1},
        answer={},
        grading_type="COMPLETENESS",
        points_value=700,
    )
    room, qid = await one_question_game(base_url, host_game, 2, payload)
    try:
        await room.start_question()
        a, b = room.players
        await room.submit(b, qid, {"value": 2})
        assert "finite numeric 'value'" in (await b.wait_for("error", 5))["message"]

        await room.submit(a, qid, {"value": -0.9})
        got = await a.wait_for("answer_received", 5)
        assert got["pointsAwarded"] == 700 and got["isCorrect"] is True

        host_res, player_res = await room.show_results()
        assert host_res["answerReveal"] == {"type": "completeness"}
        assert player_res[0]["answerReveal"] == {"type": "completeness"}
    finally:
        await room.__aexit__()


async def test_the_report_escapes_the_unit_and_survives_editing_a_played_question(
    base_url, host_game
):
    payload = body(config={**CONFIG, "unit": "<b>x</b>"})
    room, qid = await one_question_game(base_url, host_game, 2, payload)
    try:
        await room.start_question()
        for p, v in zip(room.players, [50, 95]):
            await room.submit(p, qid, {"value": v})
            await p.wait_for("answer_received", 5)
        await room.show_results()
        await room.finish()

        def report() -> str:
            r = httpx.get(
                f"{base_url}/api/game/sessions/{room.session_id}/report",
                headers=host_game["h"],
                timeout=_T,
            )
            assert r.status_code == 200, r.text
            return r.text

        html = report()
        assert "Numeric Estimate" in html and "Answer: 50" in html
        assert "&lt;b&gt;x&lt;/b&gt;" in html  # the unit is escaped...
        assert "<b>x</b>" not in html  # ...and never injected raw

        # The game is over, so it can be edited: shrink the range under the stored
        # answers (50 and 95 now lie outside it). The report must still render.
        r = httpx.put(
            f"{host_game['url']}/questions/{qid}",
            json={
                "config": {"min": 0, "max": 10, "unit": "m"},
                "answer_data": {"target": 5, "full_tolerance": 1},
            },
            headers=host_game["h"],
            timeout=_T,
        )
        assert r.status_code == 200, r.text
        assert "Numeric Estimate" in report()
    finally:
        await room.__aexit__()
