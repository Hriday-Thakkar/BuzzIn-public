"""
Integration tests for AI quiz authoring (docs/plans/ai-quiz-authoring.md), against the
MOCK stack:

    docker compose -f docker-compose.yml -f docker-compose.mock.yml up -d --build

Skipped with a clear message when /api/authoring/config reports a provider other than
"mock" (a real-Gemini stack is exercised by test_ai_authoring_live.py instead).

Every test that generates uses a FRESH host user (host_setup), never the shared admin
token, so the per-user hourly limit stays out of the way and reruns stay green. The
admin token is used for a single generation.
"""
from __future__ import annotations

import io
import json
import subprocess
import time
import uuid

import httpx
import pytest

from .conftest import (
    _REPO_ROOT,
    _admin_headers,
    create_guest_tokens,
    create_room,
)

SOURCE = (
    "The Great Barrier Reef is the world's largest coral reef system. "
    "It stretches for about 2,300 kilometres along the coast of Queensland, Australia. "
    "The reef is made of more than 2,900 individual reefs and was named a World Heritage Site in 1981. "
    "Rising ocean temperatures cause coral bleaching, which threatens the survival of marine ecosystems. "
    "Scientists monitor seagrass meadows, mangrove forests and migrating humpback whales every winter. "
    "Tourism contributes billions of dollars to the regional economy of northern Queensland each year."
)
TYPES = ["multiple_choice", "true_false", "fill_in_the_blank", "multi_select", "numeric_estimate"]
IMPORT_FIELDS = {"type", "grading_type", "prompt", "config", "answer_data", "time_limit_seconds", "points_value"}


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="module", autouse=True)
def require_mock_stack(base_url, docker_stack, admin_token):
    r = httpx.get(f"{base_url}/api/authoring/config", headers=auth(admin_token), timeout=10.0)
    if r.status_code != 200 or r.json().get("provider") != "mock" or not r.json().get("enabled"):
        pytest.skip(
            "AI authoring integration tests need the MOCK stack: docker compose -f docker-compose.yml "
            "-f docker-compose.mock.yml up -d --build (this stack reports a different provider or is disabled)"
        )


def options(**kw) -> dict:
    base = {"count": 4, "setting": "classroom", "question_types": TYPES, "difficulty": "medium", "grading_mode": "ACCURACY"}
    base.update(kw)
    return base


def generate(base_url, token, course_id, *, text=SOURCE, file=None, source_id=None, opts=None):
    data = {"course_id": str(course_id), "options": json.dumps(opts if opts is not None else options())}
    files = None
    if file is not None:
        files = {"file": file}
    elif source_id is not None:
        data["source_id"] = source_id
    else:
        data["text"] = text
    return httpx.post(f"{base_url}/api/authoring/generate", data=data, files=files, headers=auth(token), timeout=60.0)


def make_pdf(text: str) -> bytes:
    lines = [text[i : i + 80] for i in range(0, len(text), 80)]
    stream = "BT /F1 11 Tf 40 760 Td 14 TL " + " ".join(f"({ln.replace('(', '').replace(')', '')}) Tj T*" for ln in lines) + " ET"
    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for n, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


def bundle_from(draft: dict) -> dict:
    return {
        "format": "buzzer/game",
        "version": 1,
        "game": draft["game"],
        "questions": [q["question"] for q in draft["questions"]],
    }


@pytest.fixture()
def player_setup(base_url, admin_token, host_setup):
    """A USER who is only a PLAYER of the course (no HOST access)."""
    tag = uuid.uuid4().hex[:8]
    headers = _admin_headers(admin_token)
    r = httpx.post(f"{base_url}/api/admin/users", json={"username": f"aiplayer_{tag}", "display_name": f"P {tag}", "password": "TestPassword123!"}, headers=headers, timeout=10.0)
    assert r.status_code == 201, r.text
    uid = r.json()["id"]
    r = httpx.post(f"{base_url}/api/admin/users/{uid}/course-access", json={"course_id": host_setup["course_id"], "role": "PLAYER"}, headers=headers, timeout=10.0)
    assert r.status_code == 204, r.text
    r = httpx.post(f"{base_url}/api/auth/login", json={"username": f"aiplayer_{tag}", "password": "TestPassword123!"}, timeout=10.0)
    assert r.status_code == 200, r.text
    yield {"token": r.json()["access_token"], "course_id": host_setup["course_id"]}
    httpx.delete(f"{base_url}/api/admin/users/{uid}", headers=headers, timeout=10.0)


# --- config ---------------------------------------------------------------------------


def test_config_describes_the_mock_provider_and_leaks_nothing(base_url, host_setup):
    r = httpx.get(f"{base_url}/api/authoring/config", headers=auth(host_setup["token"]), timeout=10.0)
    assert r.status_code == 200
    body = r.json()
    assert body["provider"] == "mock" and body["model"] == "mock" and body["enabled"] is True
    assert body["limits"]["max_questions"] == 30 and body["limits"]["max_upload_bytes"] == 5 * 1024 * 1024
    assert set(body) == {"enabled", "provider", "model", "limits"}


def test_config_requires_a_real_account(base_url):
    assert httpx.get(f"{base_url}/api/authoring/config", timeout=10.0).status_code == 401


# --- happy paths ----------------------------------------------------------------------------


@pytest.mark.parametrize("qtype", TYPES)
def test_generate_each_question_type(base_url, host_setup, qtype):
    r = generate(base_url, host_setup["token"], host_setup["course_id"], opts=options(count=3, question_types=[qtype]))
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["provider"] == "mock" and d["requested"] == 3 and d["produced"] == len(d["questions"]) >= 1
    assert d["usage"] == {"input_tokens": 0, "output_tokens": 0, "estimated_cost_usd": 0.0}
    assert d["source_id"] and d["game"]["title"]
    for item in d["questions"]:
        assert set(item["question"]) == IMPORT_FIELDS and item["question"]["type"] == qtype
        assert set(item["meta"]) == {"source_excerpt", "confidence", "warnings"}
        assert item["meta"]["source_excerpt"] in SOURCE


def test_completeness_mode_has_no_answer_key(base_url, host_setup):
    r = generate(base_url, host_setup["token"], host_setup["course_id"], opts=options(grading_mode="COMPLETENESS"))
    assert r.status_code == 200, r.text
    for item in r.json()["questions"]:
        assert item["question"]["grading_type"] == "COMPLETENESS" and item["question"]["answer_data"] == {}


def test_generate_then_import_through_the_real_import_endpoint(base_url, admin_token, host_setup):
    token, course_id = host_setup["token"], host_setup["course_id"]
    draft = generate(base_url, token, course_id, opts=options(count=8)).json()
    assert draft["produced"] >= 5
    bundle = json.dumps(bundle_from(draft)).encode()
    r = httpx.post(
        f"{base_url}/api/game/games/import",
        params={"course_id": course_id},
        files={"file": ("ai-quiz.json", io.BytesIO(bundle), "application/json")},
        headers=auth(token),
        timeout=30.0,
    )
    assert r.status_code == 201, r.text
    game_id = r.json()["game_id"]

    games = httpx.get(f"{base_url}/api/game/courses/{course_id}/games", headers=auth(token), timeout=10.0).json()
    assert game_id in [g["id"] for g in games]
    qs = httpx.get(f"{base_url}/api/game/games/{game_id}/questions", headers=auth(token), timeout=10.0).json()
    assert len(qs) == draft["produced"]
    exported = httpx.get(f"{base_url}/api/game/games/{game_id}/export", headers=auth(token), timeout=10.0)
    assert exported.status_code == 200
    assert exported.json()["format"] == "buzzer/game" and len(exported.json()["questions"]) == draft["produced"]
    # The saved game is playable: a room can be opened from it.
    assert len(create_room(base_url, admin_token, course_id, game_id)) == 6


def test_pdf_upload_generates(base_url, host_setup):
    pdf = make_pdf(SOURCE)
    r = generate(base_url, host_setup["token"], host_setup["course_id"], file=("reef.pdf", pdf, "application/pdf"))
    assert r.status_code == 200, r.text
    assert r.json()["produced"] >= 3


@pytest.mark.parametrize("name", ["reef.md", "reef.txt"])
def test_markdown_and_text_upload_generate(base_url, host_setup, name):
    r = generate(base_url, host_setup["token"], host_setup["course_id"], file=(name, ("# Reef\n\n" + SOURCE).encode(), "text/plain"))
    assert r.status_code == 200, r.text


def _office(parts: dict[str, str]) -> bytes:
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, body in parts.items():
            z.writestr(name, body)
    return buf.getvalue()


def make_docx(text: str) -> bytes:
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    paras = "".join(f"<w:p><w:r><w:t>{s.strip()}.</w:t></w:r></w:p>" for s in text.split(".") if s.strip())
    return _office({"word/document.xml": f'<w:document xmlns:w="{ns}"><w:body>{paras}</w:body></w:document>'})


def make_pptx(text: str) -> bytes:
    ns = "http://schemas.openxmlformats.org/drawingml/2006/main"
    sentences = [s.strip() + "." for s in text.split(".") if s.strip()]
    slides = {
        f"ppt/slides/slide{i + 1}.xml": f'<p:sld xmlns:p="urn:p" xmlns:a="{ns}"><a:p><a:r><a:t>{s}</a:t></a:r></a:p></p:sld>'
        for i, s in enumerate(sentences)
    }
    return _office({"ppt/presentation.xml": "<p/>", **slides})


@pytest.mark.parametrize(
    "name,build",
    [
        ("reef.docx", make_docx),
        ("reef.pptx", make_pptx),
    ],
)
def test_word_and_powerpoint_upload_generate(base_url, host_setup, name, build):
    r = generate(base_url, host_setup["token"], host_setup["course_id"], file=(name, build(SOURCE), "application/octet-stream"))
    assert r.status_code == 200, r.text
    assert r.json()["produced"] >= 3


@pytest.mark.parametrize(
    "file",
    [
        ("empty.pptx", _office({"ppt/presentation.xml": "<p/>"}), "application/octet-stream"),
        ("fake.docx", b"PK\x03\x04 not a real zip" * 10, "application/octet-stream"),
        ("old.ppt", b"\xd0\xcf\x11\xe0" + b"\x00" * 200, "application/octet-stream"),
    ],
)
def test_bad_office_files_are_422(base_url, host_setup, file):
    assert generate(base_url, host_setup["token"], host_setup["course_id"], file=file).status_code == 422


def test_minimum_per_type_is_honoured_and_never_saved(base_url, host_setup):
    r = generate(base_url, host_setup["token"], host_setup["course_id"], opts=options(count=6, min_per_type={"numeric_estimate": 2, "true_false": 2}))
    assert r.status_code == 200, r.text
    body = r.json()
    types = [q["question"]["type"] for q in body["questions"]]
    assert types.count("numeric_estimate") >= 2 and types.count("true_false") >= 2
    assert len(types) <= 6
    # the minimums are a generation option only: the saved bundle has the import format and nothing else
    assert set(body["questions"][0]["question"]) == IMPORT_FIELDS


@pytest.mark.parametrize(
    "mix",
    [
        {"multi_select": 9},  # more than the number of questions
        {"numeric_estimate": 3, "true_false": 3},  # adds up to more than the count
        {"multi_select": -1},
        {"image_labeling": 1},
    ],
)
def test_impossible_minimums_are_422(base_url, host_setup, mix):
    r = generate(base_url, host_setup["token"], host_setup["course_id"], opts=options(count=5, min_per_type=mix))
    assert r.status_code == 422, r.text


def test_minimum_for_a_type_that_is_not_allowed_is_422(base_url, host_setup):
    r = generate(base_url, host_setup["token"], host_setup["course_id"], opts=options(count=5, question_types=["true_false"], min_per_type={"multi_select": 1}))
    assert r.status_code == 422, r.text


def test_admin_can_generate_for_any_course(base_url, admin_token, host_setup):
    r = generate(base_url, admin_token, host_setup["course_id"], opts=options(count=2))
    assert r.status_code == 200, r.text


# --- access control ---------------------------------------------------------------------------


def test_host_of_another_course_is_forbidden(base_url, admin_token, host_setup):
    r = httpx.post(f"{base_url}/api/admin/courses", json={"name": f"Other {uuid.uuid4().hex[:6]}", "semester": "Test"}, headers=_admin_headers(admin_token), timeout=10.0)
    other = r.json()["id"]
    assert generate(base_url, host_setup["token"], other).status_code == 403


def test_player_role_is_forbidden(base_url, player_setup):
    r = generate(base_url, player_setup["token"], player_setup["course_id"])
    assert r.status_code == 403, r.text


def test_guest_is_forbidden(base_url, admin_token, game_setup):
    room = create_room(base_url, admin_token, game_setup["course_id"], game_setup["game_id"])
    guest = create_guest_tokens(base_url, room, 1)[0]
    assert generate(base_url, guest, game_setup["course_id"]).status_code == 403
    assert httpx.get(f"{base_url}/api/authoring/config", headers=auth(guest), timeout=10.0).status_code == 403


def test_unauthenticated_is_rejected(base_url, host_setup):
    r = httpx.post(f"{base_url}/api/authoring/generate", data={"course_id": str(host_setup["course_id"]), "text": SOURCE}, timeout=10.0)
    assert r.status_code == 401


def test_unknown_course_is_404_for_admin(base_url, admin_token):
    assert generate(base_url, admin_token, 99999999).status_code == 404


# --- input validation ------------------------------------------------------------------------------


def test_oversize_text_is_413_and_short_text_is_422(base_url, host_setup):
    t, c = host_setup["token"], host_setup["course_id"]
    assert generate(base_url, t, c, text="word " * 13000).status_code == 413
    assert generate(base_url, t, c, text="too short").status_code == 422


def test_oversize_file_is_413(base_url, host_setup):
    r = generate(base_url, host_setup["token"], host_setup["course_id"], file=("big.txt", b"a" * (5 * 1024 * 1024 + 10), "text/plain"))
    assert r.status_code == 413, r.status_code


@pytest.mark.parametrize(
    "file",
    [
        ("virus.exe", b"MZ" + b"\x00" * 100, "application/octet-stream"),
        ("doc.docx", SOURCE.encode(), "application/vnd.openxmlformats"),
        ("bin.txt", b"\x00\x01" * 100, "text/plain"),
        ("latin.txt", b"\xff\xfe" * 100, "text/plain"),
        ("fake.pdf", b"not really a pdf" * 10, "application/pdf"),
    ],
)
def test_wrong_or_bad_files_are_422(base_url, host_setup, file):
    assert generate(base_url, host_setup["token"], host_setup["course_id"], file=file).status_code == 422


def test_image_only_pdf_is_422(base_url, host_setup):
    from pypdf import PdfWriter

    w = PdfWriter()
    w.add_blank_page(612, 792)
    buf = io.BytesIO()
    w.write(buf)
    r = generate(base_url, host_setup["token"], host_setup["course_id"], file=("scan.pdf", buf.getvalue(), "application/pdf"))
    assert r.status_code == 422 and "OCR" in r.json()["message"]


def test_exactly_one_source_is_required(base_url, host_setup):
    t, c = host_setup["token"], host_setup["course_id"]
    r = httpx.post(f"{base_url}/api/authoring/generate", data={"course_id": str(c), "options": "{}"}, headers=auth(t), timeout=10.0)
    assert r.status_code == 422
    r = httpx.post(f"{base_url}/api/authoring/generate", data={"course_id": str(c), "options": "{}", "text": SOURCE}, files={"file": ("a.txt", SOURCE.encode(), "text/plain")}, headers=auth(t), timeout=10.0)
    assert r.status_code == 422


@pytest.mark.parametrize(
    "opts",
    [
        options(count=0),
        options(count=31),
        options(question_types=[]),
        options(question_types=["image_labeling"]),
        options(setting="festival"),
        {"count": 3, "surprise": True},
    ],
)
def test_bad_options_are_422(base_url, host_setup, opts):
    assert generate(base_url, host_setup["token"], host_setup["course_id"], opts=opts).status_code == 422


def test_invalid_options_json_is_422(base_url, host_setup):
    r = httpx.post(f"{base_url}/api/authoring/generate", data={"course_id": str(host_setup["course_id"]), "options": "{nope", "text": SOURCE}, headers=auth(host_setup["token"]), timeout=10.0)
    assert r.status_code == 422


# --- quality pipeline, via the mock's markers ----------------------------------------------------------


def test_malformed_first_round_triggers_repair_and_disclosure(base_url, host_setup):
    r = generate(base_url, host_setup["token"], host_setup["course_id"], text=SOURCE + " [[MOCK:MALFORMED]]", opts=options(count=4))
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["produced"] == 4
    assert any("repair round" in n for n in d["notes"]), d["notes"]
    assert any("validation" in n or "malformed" in n for n in d["notes"]), d["notes"]


def test_bad_excerpt_is_dropped_in_classroom_mode(base_url, host_setup):
    r = generate(base_url, host_setup["token"], host_setup["course_id"], text=SOURCE + " [[MOCK:BAD_EXCERPT]]", opts=options(count=6))
    assert r.status_code == 200, r.text
    d = r.json()
    assert any("source excerpt was not found" in n for n in d["notes"]), d["notes"]
    assert all(q["meta"]["source_excerpt"] and q["meta"]["source_excerpt"] in SOURCE for q in d["questions"])


def test_bad_excerpt_is_kept_with_low_confidence_in_party_mode(base_url, host_setup):
    r = generate(base_url, host_setup["token"], host_setup["course_id"], text=SOURCE + " [[MOCK:BAD_EXCERPT]]", opts=options(count=6, setting="party"))
    assert r.status_code == 200, r.text
    low = [q for q in r.json()["questions"] if q["meta"]["confidence"] == "low"]
    assert low and all("not grounded in supplied text" in q["meta"]["warnings"] for q in low)
    assert all(q["meta"]["source_excerpt"] == "" for q in low)


def test_provider_error_is_a_safe_502(base_url, host_setup):
    r = generate(base_url, host_setup["token"], host_setup["course_id"], text=SOURCE + " [[MOCK:ERROR]]")
    assert r.status_code == 502, r.text
    assert set(r.json()) == {"error", "message"} and "Traceback" not in r.text


def test_slow_provider_times_out_with_503(base_url, host_setup):
    r = generate(base_url, host_setup["token"], host_setup["course_id"], text=SOURCE + " [[MOCK:SLOW]]")
    assert r.status_code == 503, r.text
    assert "too long" in r.json()["message"]


def test_client_cancel_stops_the_server_side_call_and_frees_the_slot(base_url, host_setup):
    """The UI's Cancel aborts the fetch; the server must stop and let the user retry at once."""
    t, c = host_setup["token"], host_setup["course_id"]
    with pytest.raises(httpx.ReadTimeout):
        data = {"course_id": str(c), "options": json.dumps(options()), "text": SOURCE + " [[MOCK:SLOW]]"}
        httpx.post(f"{base_url}/api/authoring/generate", data=data, headers=auth(t), timeout=1.0)
    time.sleep(2)  # the server notices the disconnect within about half a second
    r = generate(base_url, t, c, opts=options(count=2))
    assert r.status_code == 200, r.text  # not 429 "already have a generation running"


def test_marker_text_is_not_echoed_into_questions(base_url, host_setup):
    r = generate(base_url, host_setup["token"], host_setup["course_id"], text=SOURCE + " [[MOCK:MALFORMED]]")
    assert "MOCK:" not in r.text


# --- rate limit --------------------------------------------------------------------------------------------


def test_hourly_rate_limit_returns_429(base_url, host_setup):
    t, c = host_setup["token"], host_setup["course_id"]
    limit = httpx.get(f"{base_url}/api/authoring/config", headers=auth(t), timeout=10.0).json()["limits"]["requests_per_hour"]
    for _ in range(limit):
        assert generate(base_url, t, c, opts=options(count=1)).status_code == 200
    r = generate(base_url, t, c, opts=options(count=1))
    assert r.status_code == 429, r.text
    assert "limit" in r.json()["message"]


def test_invalid_requests_do_not_burn_the_quota(base_url, host_setup):
    t, c = host_setup["token"], host_setup["course_id"]
    limit = httpx.get(f"{base_url}/api/authoring/config", headers=auth(t), timeout=10.0).json()["limits"]["requests_per_hour"]
    for _ in range(limit + 2):
        assert generate(base_url, t, c, text="too short").status_code == 422
    assert generate(base_url, t, c, opts=options(count=1)).status_code == 200


# --- regenerate ------------------------------------------------------------------------------------------------


def regenerate(base_url, token, body):
    return httpx.post(f"{base_url}/api/authoring/regenerate", json=body, headers=auth(token), timeout=60.0)


def test_regenerate_replaces_one_question_and_keeps_its_type(base_url, host_setup):
    t, c = host_setup["token"], host_setup["course_id"]
    draft = generate(base_url, t, c, opts=options(count=5)).json()
    target = draft["questions"][1]["question"]
    body = {
        "source_id": draft["source_id"], "course_id": c, "options": options(count=5), "question_index": 1,
        "current_question": target, "feedback": "Make it a little harder",
        "existing_prompts": [q["question"]["prompt"] for i, q in enumerate(draft["questions"]) if i != 1],
    }
    r = regenerate(base_url, t, body)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["question"]["type"] == target["type"] and set(out["question"]) == IMPORT_FIELDS
    assert out["question"]["prompt"] != target["prompt"]
    assert out["question"]["prompt"] not in body["existing_prompts"]
    assert out["meta"]["source_excerpt"] in SOURCE


def test_regenerate_cannot_use_another_users_source(base_url, host_setup, admin_token):
    t, c = host_setup["token"], host_setup["course_id"]
    draft = generate(base_url, t, c, opts=options(count=2)).json()
    # The admin has course access (admin may use any course) but not this user's source_id.
    body = {"source_id": draft["source_id"], "course_id": c, "options": options(count=2), "question_index": 0,
            "current_question": draft["questions"][0]["question"], "existing_prompts": []}
    r = regenerate(base_url, admin_token, body)
    assert r.status_code == 404, r.text
    assert regenerate(base_url, t, {**body, "source_id": "doesnotexist12345"}).status_code == 404
    assert regenerate(base_url, t, {**body, "source_id": "../../etc/passwd"}).status_code == 422


def test_regenerate_requires_course_access(base_url, admin_token, host_setup):
    t, c = host_setup["token"], host_setup["course_id"]
    draft = generate(base_url, t, c, opts=options(count=2)).json()
    other = httpx.post(f"{base_url}/api/admin/courses", json={"name": f"O {uuid.uuid4().hex[:6]}", "semester": "T"}, headers=_admin_headers(admin_token), timeout=10.0).json()["id"]
    body = {"source_id": draft["source_id"], "course_id": other, "options": options(count=2), "question_index": 0,
            "current_question": draft["questions"][0]["question"], "existing_prompts": []}
    assert regenerate(base_url, t, body).status_code == 403


def test_regenerate_all_reuses_the_cached_source(base_url, host_setup):
    t, c = host_setup["token"], host_setup["course_id"]
    first = generate(base_url, t, c, opts=options(count=3)).json()
    again = generate(base_url, t, c, source_id=first["source_id"], opts=options(count=3))
    assert again.status_code == 200, again.text
    assert again.json()["source_id"] == first["source_id"]
    assert generate(base_url, t, c, source_id="nope-nope-nope-1").status_code == 404


# --- no leaks ---------------------------------------------------------------------------------------------------------


def _env_value(key: str) -> str:
    path = _REPO_ROOT / ".env"
    if path.exists():
        for line in path.read_text().splitlines():
            k, _, v = line.partition("=")
            if k.strip() == key:
                return v.strip()
    return ""


def test_source_text_and_secrets_never_reach_responses_or_logs(base_url, host_setup):
    canary = f"canary-{uuid.uuid4().hex}"
    text = SOURCE + f" The secret codeword in this passage is {canary} and nothing else matters."
    r = generate(base_url, host_setup["token"], host_setup["course_id"], text=text)
    assert r.status_code == 200
    project = _env_value("GOOGLE_CLOUD_PROJECT")
    no_project_in_response = not (project and project in r.text)
    assert no_project_in_response, "the project id appeared in an API response"

    try:
        logs = subprocess.run(
            ["docker", "compose", "logs", "--no-color", "--since", "2m", "backend"],
            cwd=_REPO_ROOT, capture_output=True, text=True, timeout=60,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        pytest.skip("docker compose logs is not available here")
    assert "ai_generate" in logs, "expected the structured ai_generate log line"
    canary_in_logs = canary in logs
    assert not canary_in_logs, "source text leaked into the backend logs"
    no_project_in_logs = not (project and project in logs)
    assert no_project_in_logs, "the project id appeared in the backend logs"
