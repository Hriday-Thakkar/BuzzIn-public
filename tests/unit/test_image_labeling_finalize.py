"""
Unit tests for image_labeling failure handling in the gateway
(docs/plans/image-labeling.md, "Answer submission" step 3 and test G):

- finalize: when scoring one player's draft fails, the others are still scored,
  the failed player's claim is undone, the failure is logged, and the drafts are
  still deleted;
- "I'm done": when scoring fails after the claim, the claim is undone and the
  error re-raised.

Redis, the DB session and record_answer are replaced with fakes, because the
running server's record_answer can't be made to fail from an integration test.
Run from the repo root with `PYTHONPATH=backend python -m pytest tests/unit -q`.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from app.services import state_service
from app.websocket import gateway

QUESTION = SimpleNamespace(
    id=7,
    type="image_labeling",
    config={
        "spots": [{"id": "spotaaaa"}, {"id": "spotbbbb"}],
        "labels": [{"id": "labelaaa"}, {"id": "labelbbb"}],
    },
)
BOARD = {"spotaaaa": "labelaaa", "spotbbbb": "labelbbb"}


class FakeDb:
    def __init__(self):
        self.savepoints = 0

    @asynccontextmanager
    async def begin_nested(self):
        self.savepoints += 1
        yield


@pytest.fixture()
def calls(monkeypatch):
    """Record the state_service calls the gateway makes."""
    log = {"claimed": [], "unclaimed": [], "deleted": False, "scored": [], "errors": []}

    async def set_room_state(redis, code, data):
        log["locked_before_read"] = data.get("question_locked") is True

    async def get_all_drafts(redis, session_id, qid):
        return {"u1": {"placements": BOARD, "elapsed_ms": 100}, "u2": {"placements": BOARD, "elapsed_ms": 200}}

    async def mark_answered(redis, session_id, qid, user_id):
        log["claimed"].append(user_id)
        return True

    async def unmark_answered(redis, session_id, qid, user_id):
        log["unclaimed"].append(user_id)

    async def delete_drafts(redis, session_id, qid):
        log["deleted"] = True

    async def record_answer(db, redis, session_id, user_id, question, answer, ms):
        if user_id == "u1":
            raise RuntimeError("database went away")
        log["scored"].append((user_id, ms))

    def error(event, **fields):
        log["errors"].append((event, fields.get("user_id")))

    monkeypatch.setattr(state_service, "set_room_state", set_room_state)
    monkeypatch.setattr(state_service, "get_all_drafts", get_all_drafts)
    monkeypatch.setattr(state_service, "mark_answered", mark_answered)
    monkeypatch.setattr(state_service, "unmark_answered", unmark_answered)
    monkeypatch.setattr(state_service, "delete_drafts", delete_drafts)
    monkeypatch.setattr(gateway.game_service, "record_answer", record_answer)
    monkeypatch.setattr(gateway.logger, "error", error)
    return log


async def test_one_failed_draft_does_not_stop_the_others(calls):
    db = FakeDb()
    await gateway._finalize_drafts(db, object(), "ROOM01", {}, "sess", QUESTION)
    assert calls["locked_before_read"]
    assert calls["claimed"] == ["u1", "u2"]
    assert calls["scored"] == [("u2", 200)]  # u2 still scored, with its draft's time
    assert calls["unclaimed"] == ["u1"]  # u1 isn't left marked as answered
    assert calls["errors"] == [("draft_finalize_failed", "u1")]
    assert calls["deleted"]
    assert db.savepoints == 2  # one savepoint per player


async def test_failed_done_undoes_the_claim_and_reraises(calls, monkeypatch):
    sid = "sock1"
    monkeypatch.setitem(
        gateway._sid_ctx,
        sid,
        {"user_id": "u1", "role": "PLAYER", "room_code": "ROOM01", "session_id": "sess"},
    )

    async def get_redis():
        return object()

    async def get_room_state(redis, code):
        return {"question_phase": "QUESTION", "question_locked": False}

    async def get_current_question(redis, session_id):
        return {"question_id": 7, "started_at": "2026-01-01T00:00:00+00:00", "time_limit_seconds": 60}

    async def has_answered(*args):
        return False

    class Db:
        async def get(self, model, key):
            if model is gateway.GameSession:
                return SimpleNamespace(status="IN_PROGRESS")
            return QUESTION

    @asynccontextmanager
    async def fake_db():
        yield Db()

    monkeypatch.setattr(gateway, "get_redis", get_redis)
    monkeypatch.setattr(gateway, "_db", fake_db)
    monkeypatch.setattr(state_service, "get_room_state", get_room_state)
    monkeypatch.setattr(state_service, "get_current_question", get_current_question)
    monkeypatch.setattr(state_service, "has_answered", has_answered)

    with pytest.raises(RuntimeError, match="database went away"):
        await gateway.on_submit_answer(
            sid, {"question_id": 7, "answer_data": {"placements": BOARD}, "answer_time_ms": 5}
        )
    assert calls["claimed"] == ["u1"]
    assert calls["unclaimed"] == ["u1"]
