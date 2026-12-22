"""
Standalone HTML session report generator.

Produces a self-contained HTML file with aggregate statistics only —
no player names, no individual scores, no personally identifiable information.
Answer distributions are reconstructed from session_scores.answer_data in MySQL
(Redis may have expired for completed sessions). Question images (prompt, options,
canvas) are embedded as small WebP data: URIs so the file stays standalone (T8).
"""

from __future__ import annotations

import html
import re
from collections import defaultdict
from datetime import datetime, timezone

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from ..models.course import Course
from ..models.game import Game, Question
from ..models.image import Image
from ..models.session import GameSession, SessionScore
from ..schemas import image_labeling, numeric_estimate
from . import image_service

logger = structlog.get_logger()

# Embedding stops here (docs/plans/image-support.md §13 step 3), so a report with many
# large images is still a file a browser opens quickly.
REPORT_IMAGES_MAX_BYTES = 15 * 1024 * 1024
_NOT_INCLUDED = '<span class="img-missing">[image not included]</span>'


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------


def _esc(s: object) -> str:
    return html.escape(str(s) if s is not None else "")


def _img(uris: dict[str, str], image_id: object, alt: object, cls: str) -> str:
    """An embedded image, "[image not included]" for one left out, or "" for none."""
    if not isinstance(image_id, str) or not image_id:
        return ""
    uri = uris.get(image_id)
    if uri is None:
        return _NOT_INCLUDED
    return f'<img class="{cls}" src="{uri}" alt="{_esc(alt)}">'


async def _embed_images(
    images: dict[str, bytes], wanted: list[str], session_id: str
) -> dict[str, str]:
    """
    image id -> data: URI for each wanted image, in report order, until
    REPORT_IMAGES_MAX_BYTES of encoded data (§13 steps 2-3). Each image takes its own
    PILLOW_SLOTS slot, never one for the whole report, so uploads don't wait behind a
    long report. Left out (and shown as "[image not included]"): ids with no row in
    the session's course (deleted, or another course's), images past the cap, and any
    Pillow can't read. Each is logged, so a host asking where an image went can be
    answered from the logs.
    """
    uris: dict[str, str] = {}
    embedded = 0
    omitted = 0
    capped = False
    for image_id in wanted:
        raw = images.get(image_id)
        if capped:
            omitted += 1
            continue
        if raw is None:
            logger.warning(
                "report_image_missing", session_id=session_id, image_id=image_id
            )
            omitted += 1
            continue
        try:
            async with image_service.PILLOW_SLOTS:
                uri = await run_in_threadpool(image_service.report_data_uri, raw)
        except Exception:
            logger.exception(
                "report_image_failed", session_id=session_id, image_id=image_id
            )
            omitted += 1
            continue
        if embedded + len(uri) > REPORT_IMAGES_MAX_BYTES:
            capped = True  # this one and every later one are left out
            omitted += 1
            continue
        uris[image_id] = uri
        embedded += len(uri)
    if capped:
        logger.warning(
            "report_images_capped",
            session_id=session_id,
            embedded_bytes=embedded,
            omitted=omitted,
        )
    return uris


def _levenshtein(a: str, b: str) -> int:
    m, n = len(a), len(b)
    dp = list(range(n + 1))
    for i in range(1, m + 1):
        prev, dp[0] = dp[0], i
        for j in range(1, n + 1):
            temp = dp[j]
            dp[j] = prev if a[i - 1] == b[j - 1] else 1 + min(prev, dp[j], dp[j - 1])
            prev = temp
    return dp[n]


def _answer_reveal(q: Question) -> dict:
    """Mirror of gateway._answer_reveal — derive correct-answer facts from answer_data."""
    if q.type == "image_labeling":  # both gradings (COMPLETENESS keeps the mapping)
        return image_labeling.answer_reveal(q.config, q.answer_data, q.grading_type)
    if q.grading_type == "COMPLETENESS":
        return {"type": "completeness"}
    if q.type == numeric_estimate.TYPE:
        return numeric_estimate.answer_reveal(q.config, q.answer_data, q.grading_type)
    if q.type == "multiple_choice":
        pts: list[float] = q.answer_data.get("answer_points", [])
        return {
            "type": "multiple_choice",
            "correctIndices": [i for i, p in enumerate(pts) if p >= q.points_value],
        }
    if q.type == "true_false":
        pts_map: dict = q.answer_data.get("answer_points", {})
        return {
            "type": "true_false",
            "correctValue": pts_map.get("true", 0) >= q.points_value,
        }
    if q.type == "fill_in_the_blank":
        return {
            "type": "fill_in_the_blank",
            "acceptedAnswers": q.answer_data.get("acceptedAnswers", []),
            "editDistance": q.answer_data.get("editDistance", 0),
        }
    if q.type == "multi_select":
        return {
            "type": "multi_select",
            "answerPoints": q.answer_data.get("answer_points", []),
        }
    return {}


def _extract_answer_keys(q: Question, answer_data: dict | None) -> list[str]:
    """
    Convert a player's answer_data blob into the distribution keys used for
    charting: one for most types, one per selection (multi_select) or per
    placement (image_labeling).
    """
    if not answer_data:
        return []
    if q.type == "multiple_choice":
        idx = answer_data.get("selectedIndex")
        return [str(idx)] if idx is not None else []
    if q.type == "true_false":
        val = answer_data.get("selectedValue")
        return ["true" if val else "false"] if val is not None else []
    if q.type == "fill_in_the_blank":
        text = answer_data.get("text", "").strip()
        return [text.lower()] if text else []
    if q.type == "multi_select":
        indices = answer_data.get("selectedIndices")
        if not isinstance(indices, list):
            return []
        return [str(i) for i in indices if isinstance(i, int)]
    if q.type == "image_labeling":
        return image_labeling.distribution_keys(q.config, answer_data.get("placements"))
    if q.type == numeric_estimate.TYPE:
        return numeric_estimate.distribution_keys(q.config, answer_data)
    return []


# ---------------------------------------------------------------------------
# Histogram helpers (mirrors GameOverPage logic)
# ---------------------------------------------------------------------------

_TARGET_BUCKETS = 8


def _choose_bin_width(ceiling: int) -> int:
    N = ceiling + 1
    best_w, best_diff = 1, float("inf")
    w = 1
    while w * w <= N:
        if N % w == 0:
            for cand in (w, N // w):
                nb = N // cand
                if nb < 2:
                    continue
                d = abs(nb - _TARGET_BUCKETS)
                if d < best_diff:
                    best_diff, best_w = d, cand
        w += 1
    if best_diff > _TARGET_BUCKETS:
        best_w = max(1, -(-N // _TARGET_BUCKETS))
    return best_w


def _build_histogram(scores: list[float], max_possible: float) -> list[dict]:
    ceiling = max(int(max_possible), 1)
    width = _choose_bin_width(ceiling)
    num_buckets = -(-(ceiling + 1) // width)
    buckets = []
    for i in range(num_buckets):
        start = i * width
        end = min(start + width - 1, ceiling)
        label = str(start) if start == end else f"{start}–{end}"
        buckets.append({"label": label, "count": 0})
    for s in scores:
        idx = min(int(s) // width, num_buckets - 1)
        buckets[idx]["count"] += 1
    return buckets


# ---------------------------------------------------------------------------
# HTML rendering helpers
# ---------------------------------------------------------------------------

_OPTION_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def _render_bar_chart(
    q: Question,
    dist: dict[str, int],
    reveal: dict,
    total_players: int,
    uris: dict[str, str] | None = None,
) -> str:
    options = q.config.get("options", [])
    # Option images (T8): a thumbnail before each label, alt="" because the label
    # beside it is the text alternative. When any option has one, the others get an
    # empty box of the same size so the labels stay aligned.
    image_ids = q.config.get("option_image_ids") or []
    with_images = q.type in ("multiple_choice", "multi_select") and any(image_ids)

    def thumb(i: int) -> str:
        if not with_images:
            return ""
        image_id = image_ids[i] if i < len(image_ids) else None
        return (
            _img(uris or {}, image_id, "", "opt-img") or '<span class="opt-img"></span>'
        )

    if q.type == "multiple_choice":
        bars = [
            {
                "label": f"{_OPTION_LETTERS[i]} {_esc(opt)}",
                "thumb": thumb(i),
                "count": dist.get(str(i), 0),
                "correct": (i in reveal.get("correctIndices", []))
                if reveal.get("type") == "multiple_choice"
                else None,
            }
            for i, opt in enumerate(options)
        ]
    elif q.type == "multi_select":
        pts = (
            reveal.get("answerPoints", [])
            if reveal.get("type") == "multi_select"
            else []
        )
        bars = [
            {
                "label": f"{_OPTION_LETTERS[i]} {_esc(opt)}",
                "thumb": thumb(i),
                "count": dist.get(str(i), 0),
                "correct": (i < len(pts) and pts[i] > 0) if pts else None,
            }
            for i, opt in enumerate(options)
        ]
    elif q.type == "true_false":
        cv = reveal.get("correctValue") if reveal.get("type") == "true_false" else None
        bars = [
            {"label": "True", "count": dist.get("true", 0), "correct": cv is True},
            {"label": "False", "count": dist.get("false", 0), "correct": cv is False},
        ]
    else:
        bars = []

    if not bars:
        return ""

    max_count = max((b["count"] for b in bars), default=0) or 1
    MAX_BAR_W = 100  # percentage

    rows = []
    for bar in bars:
        pct = int((bar["count"] / max_count) * MAX_BAR_W)
        min_pct = 3 if bar["count"] > 0 else 0
        display_pct = max(pct, min_pct)

        if bar["correct"] is True:
            fill_col = "#166534"
            mark = '<span class="bar-correct-mark">✓ Correct</span>'
        elif bar["correct"] is False:
            fill_col = "#1e293b"
            mark = '<span class="bar-correct-mark"></span>'
        else:
            fill_col = "#3730a3"
            mark = ""

        count_inner = (
            f'<span class="bar-count">{bar["count"]}</span>' if bar["count"] > 0 else ""
        )
        rows.append(
            f'<div class="bar-row">'
            f"{bar.get('thumb', '')}"
            f'<span class="bar-label">{bar["label"]}</span>'
            f'<div class="bar-track">'
            f'<div class="bar-fill" style="width:{display_pct}%;background:{fill_col}">{count_inner}</div>'
            f"</div>"
            f"{mark}"
            f"</div>"
        )

    return '<div class="bar-chart">' + "".join(rows) + "</div>"


def _render_numeric_histogram(q: Question, dist: dict[str, int], reveal: dict) -> str:
    """
    numeric_estimate: the range and answer lines, then the 10 bins as bars with the
    target's bin and the credit bands marked (full credit wins where they overlap).
    Every text value goes through _esc; bar widths are integer percentages; a legacy
    row with an unusable range renders no chart.
    """
    labels = numeric_estimate.bin_edge_labels(q.config)
    if labels is None:
        return ""
    extras = numeric_estimate.question_extras(q.config)
    unit = q.config.get("unit")
    unit_text = f" {_esc(unit)}" if unit else ""

    lines = [
        f'<div class="q-stats">Range {_esc(extras["minText"])} to '
        f"{_esc(extras['maxText'])}{unit_text}</div>"
    ]
    accurate = reveal.get("type") == numeric_estimate.TYPE
    if accurate and reveal.get("targetText") is not None:
        credit = f"full credit within {_esc(reveal.get('fullToleranceText'))}"
        if reveal.get("partialToleranceText") is not None:
            credit += f"; partial within {_esc(reveal['partialToleranceText'])}"
        lines.append(
            f'<div class="q-stats">Answer: {_esc(reveal["targetText"])}{unit_text} '
            f"({credit})</div>"
        )

    full = reveal.get("fullBins") if accurate else None
    partial = reveal.get("partialBins") if accurate else None
    target_bin = reveal.get("targetBin") if accurate else None
    counts = [dist.get(str(i), 0) for i in range(numeric_estimate.BIN_COUNT)]
    max_count = max(counts) or 1

    rows = []
    for i, count in enumerate(counts):
        if full and full[0] <= i <= full[1]:
            fill_col = "#166534"
        elif partial and partial[0] <= i <= partial[1]:
            fill_col = "#854d0e"
        else:
            fill_col = "#3730a3"
        pct = max(int(count / max_count * 100), 3 if count else 0)
        mark = "◎ Answer" if i == target_bin else ""
        count_inner = f'<span class="bar-count">{count}</span>' if count else ""
        rows.append(
            f'<div class="bar-row">'
            f'<span class="bar-label">{_esc(labels[i])} – {_esc(labels[i + 1])}</span>'
            f'<div class="bar-track">'
            f'<div class="bar-fill" style="width:{pct}%;background:{fill_col}">{count_inner}</div>'
            f"</div>"
            f'<span class="bar-correct-mark">{mark}</span>'
            f"</div>"
        )
    return "".join(lines) + '<div class="bar-chart">' + "".join(rows) + "</div>"


def _render_labeling(
    q: Question,
    dist: dict[str, int],
    reveal: dict,
    answered: int,
    size: tuple[int, int] | None,
    canvas_uri: str | None = None,
    canvas_missing: bool = False,
) -> str:
    """
    image_labeling: the canvas image (embedded, T8) with the spots drawn over it as
    numbered circles (an SVG in the image's own coordinates, labelled with each
    spot's % right), and a table Spot | Correct label | % right | Most common wrong
    label. `canvas_missing`: the question has an image the report left out.
    """
    spots = [s for s in q.config.get("spots", []) if isinstance(s, dict)]
    labels = {
        lb["id"]: lb.get("text", "")
        for lb in q.config.get("labels", [])
        if isinstance(lb, dict) and "id" in lb
    }
    # Under COMPLETENESS the reveal is type "completeness" but still carries the
    # intended labels; "% right" is only meaningful under ACCURACY.
    correct = reveal.get("correct") or {}
    graded = reveal.get("type") == "image_labeling"
    if not spots:
        return ""

    rows = []
    circles = []
    width, height = size or (1000, 750)  # aspect only; the image may be gone
    for n, spot in enumerate(spots, start=1):
        sid = spot["id"]
        right_lid = correct.get(sid)
        right = dist.get(f"{sid}:{right_lid}", 0) if right_lid else 0
        pct = (
            f"{round(right / answered * 100)}%"
            if graded and answered and right_lid
            else "—"
        )
        wrong = sorted(
            (
                (count, labels.get(key.split(":", 1)[1], ""))
                for key, count in dist.items()
                if key.startswith(f"{sid}:") and key != f"{sid}:{right_lid}"
            ),
            reverse=True,
        )
        wrong_text = f"{_esc(wrong[0][1])} ({wrong[0][0]})" if wrong else "—"
        rows.append(
            f"<tr><td>{n}</td><td>{_esc(labels.get(right_lid, '—'))}</td>"
            f"<td>{pct}</td><td>{wrong_text}</td></tr>"
        )
        cx, cy = spot.get("x", 0) * width, spot.get("y", 0) * height
        r = max(width, height) * 0.03
        circles.append(
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" class="il-spot"/>'
            f'<text x="{cx:.1f}" y="{cy:.1f}" class="il-num" '
            f'font-size="{r:.1f}">{n}</text>'
            f'<text x="{cx:.1f}" y="{cy + 2.1 * r:.1f}" class="il-pct" '
            f'font-size="{r * 0.9:.1f}">{_esc(pct)}</text>'
        )
    # The image has alt="": the SVG over it carries canvas_image_alt as its label,
    # and the table below carries the per-spot results as text.
    canvas = f'<img class="il-img" src="{canvas_uri}" alt="">' if canvas_uri else ""
    overlay = (
        f'<div class="il-board" style="aspect-ratio:{width}/{height}">'
        f"{canvas}"
        f'<svg viewBox="0 0 {width} {height}" class="il-svg" role="img" '
        f'aria-label="{_esc(q.config.get("canvas_image_alt", ""))}">'
        + "".join(circles)
        + "</svg></div>"
        + (f'<p class="il-note">{_NOT_INCLUDED}</p>' if canvas_missing else "")
    )
    table = (
        '<table class="il-table"><thead><tr><th>Spot</th><th>Correct label</th>'
        "<th>% right</th><th>Most common wrong label</th></tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table>"
    )
    return f'<div class="il">{overlay}{table}</div>'


def _render_word_cloud(q: Question, dist: dict[str, int], reveal: dict) -> str:
    entries = sorted(dist.items(), key=lambda kv: -kv[1])
    accepted = [a.lower() for a in reveal.get("acceptedAnswers", [])]
    edit_dist = reveal.get("editDistance", 0)

    # Build the correct-answer note first — shown regardless of whether anyone answered
    parts = []
    if accepted and reveal.get("type") == "fill_in_the_blank":
        answer_str = " / ".join(_esc(a) for a in reveal["acceptedAnswers"])
        edit_note = (
            f' <span style="color:#64748b;font-size:0.85em">(±{edit_dist})</span>'
            if edit_dist > 0
            else ""
        )
        parts.append(
            f'<p class="wc-answer-note">Correct answer: '
            f'<span class="wc-answer">{answer_str}</span>{edit_note}</p>'
        )

    if not entries:
        parts.append('<p class="wc-empty">No answers submitted</p>')
        return "\n".join(parts)

    max_count = max(c for _, c in entries) or 1

    def is_correct(word: str) -> bool:
        return any(_levenshtein(word.lower(), a) <= edit_dist for a in accepted)

    def font_size(count: int) -> str:
        f = count / max_count
        if f > 0.75:
            return "2.4rem"
        if f > 0.5:
            return "1.9rem"
        if f > 0.25:
            return "1.4rem"
        if f > 0.1:
            return "1.1rem"
        return "0.9rem"

    parts.append('<div class="word-cloud">')
    for word, count in entries:
        css_class = "wc-word correct" if is_correct(word) else "wc-word"
        s = "s" if count != 1 else ""
        parts.append(
            f'<span class="{css_class}" style="font-size:{font_size(count)}" '
            f'title="{count} player{s}">{_esc(word)}</span>'
        )
    parts.append("</div>")
    return "\n".join(parts)


def _render_histogram(buckets: list[dict]) -> str:
    max_count = max((b["count"] for b in buckets), default=0) or 1
    MAX_H = 160  # max bar height px

    bar_cols, label_cols = [], []
    for b in buckets:
        bar_h = max(int((b["count"] / max_count) * MAX_H), 2 if b["count"] > 0 else 0)
        count_str = str(b["count"]) if b["count"] > 0 else ""
        bar_cols.append(
            f'<div class="hist-col">'
            f'<span class="hist-count">{count_str}</span>'
            f'<div class="hist-bar" style="height:{bar_h}px"></div>'
            f"</div>"
        )
        label_cols.append(f'<div class="hist-label">{_esc(b["label"])}</div>')

    return (
        '<div class="histogram">'
        + "".join(bar_cols)
        + "</div>"
        + '<div class="hist-labels">'
        + "".join(label_cols)
        + "</div>"
        + '<p class="hist-axis">Score (points) →</p>'
    )


# ---------------------------------------------------------------------------
# CSS
# ---------------------------------------------------------------------------

_CSS = """
.il{margin-top:14px}
.il-board{position:relative;width:100%;max-width:520px;margin:0 auto 12px;background:#0f172a;border:1px solid #334155;border-radius:8px}
.il-img{position:absolute;inset:0;width:100%;height:100%;border-radius:8px}
.il-svg{position:relative;width:100%;height:100%;display:block}
.il-note{text-align:center;margin:-4px 0 12px}
.q-img{display:block;max-width:100%;max-height:420px;margin:-12px auto 24px;border-radius:10px;background:#0f172a}
.q-img-missing{margin:-12px 0 24px}
.opt-img{display:inline-block;width:44px;height:44px;object-fit:cover;border-radius:6px;flex-shrink:0;background:#0f172a}
.img-missing{color:#64748b;font-size:0.75rem;font-style:italic}
.bar-row .img-missing{width:44px;flex-shrink:0;font-size:0.55rem;line-height:1.1}
.il-spot{fill:#3730a3;stroke:#e2e8f0;stroke-width:2}
.il-num{fill:#f8fafc;text-anchor:middle;dominant-baseline:central;font-weight:700}
.il-pct{fill:#4ade80;text-anchor:middle;dominant-baseline:central;font-weight:700}
.il-table{width:100%;border-collapse:collapse;font-size:0.85rem}
.il-table th,.il-table td{border-bottom:1px solid #334155;padding:6px 8px;text-align:left}
*,*::before,*::after{box-sizing:border-box;margin:0;padding:0}
body{
  font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',sans-serif;
  background:#0f172a;color:#e2e8f0;line-height:1.6;padding:48px 24px;
}
.container{max-width:980px;margin:0 auto}

/* ── Header ── */
.rpt-header{text-align:center;margin-bottom:56px;padding-bottom:40px;border-bottom:1px solid #1e293b}
.rpt-header h1{font-size:2.4rem;font-weight:900;color:#f1f5f9;margin-bottom:12px}
.rpt-meta{color:#64748b;font-size:0.9rem}
.rpt-meta .sep{margin:0 10px;color:#1e293b}

/* ── Section label ── */
.section-label{
  font-size:0.65rem;text-transform:uppercase;letter-spacing:0.15em;
  color:#334155;margin-bottom:20px;
}

/* ── Question cards ── */
.q-card{
  background:#1e293b;border:1px solid #334155;border-radius:16px;
  padding:32px 36px;margin-bottom:24px;
}
.q-meta{display:flex;align-items:center;gap:8px;margin-bottom:16px;flex-wrap:wrap}
.q-num{color:#475569;font-size:0.75rem;font-family:monospace;font-weight:700}
.badge{font-size:0.65rem;font-weight:700;padding:3px 9px;border-radius:20px;letter-spacing:0.04em}
.badge-mc{background:#1e3a5f;color:#93c5fd}
.badge-tf{background:#1a3a2a;color:#86efac}
.badge-fitb{background:#3b2f1e;color:#fbbf24}
.badge-accuracy{background:#2e1b3d;color:#c084fc}
.badge-completeness{background:#2d2d1a;color:#fde68a}
.q-timing{margin-left:auto;color:#475569;font-size:0.78rem}
.prompt{font-size:1.2rem;font-weight:600;color:#f1f5f9;margin-bottom:28px;line-height:1.5}
.q-stats{margin-top:16px;font-size:0.78rem;color:#475569;text-align:right}
.pct-correct{color:#4ade80;font-weight:700}

/* ── Bar chart ── */
.bar-chart{display:flex;flex-direction:column;gap:10px}
.bar-row{display:flex;align-items:center;gap:12px}
.bar-label{
  font-size:0.88rem;font-weight:500;color:#cbd5e1;
  width:210px;flex-shrink:0;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis;
}
.bar-track{flex:1;height:44px;background:#0f172a;border-radius:8px;overflow:hidden}
.bar-fill{height:100%;border-radius:8px;display:flex;align-items:center;justify-content:flex-end;padding-right:12px}
.bar-count{font-size:0.85rem;font-weight:700;color:#fff}
.bar-correct-mark{font-size:0.72rem;color:#4ade80;font-weight:700;width:68px;flex-shrink:0}

/* ── Word cloud ── */
.wc-answer-note{text-align:center;color:#64748b;font-size:0.88rem;margin-bottom:14px}
.wc-answer{color:#4ade80;font-weight:700}
.word-cloud{
  display:flex;flex-wrap:wrap;gap:10px 18px;
  justify-content:center;align-items:center;
  min-height:80px;padding:20px;
  background:#0f172a;border-radius:12px;
}
.wc-word{font-weight:700;color:#64748b}
.wc-word.correct{color:#4ade80}
.wc-empty{color:#334155;font-size:0.9rem;text-align:center;padding:20px}

/* ── Histogram ── */
.summary-card{
  background:#1e293b;border:1px solid #334155;border-radius:16px;
  padding:36px;margin-bottom:24px;
}
.summary-card h2{font-size:1.4rem;font-weight:800;color:#f1f5f9;margin-bottom:32px;text-align:center}
.histogram{display:flex;align-items:flex-end;gap:8px;margin-bottom:0}
.hist-col{flex:1;display:flex;flex-direction:column;align-items:center}
.hist-count{font-size:0.72rem;font-weight:700;color:#94a3b8;margin-bottom:4px;min-height:18px}
.hist-bar{width:100%;background:#6366f1;border-radius:4px 4px 0 0}
.hist-labels{display:flex;gap:8px;margin-top:6px}
.hist-label{flex:1;text-align:center;font-size:0.68rem;color:#475569}
.hist-axis{text-align:center;font-size:0.7rem;color:#334155;margin-top:6px}

/* ── Summary stats ── */
.stats-row{
  display:flex;justify-content:center;
  margin-top:32px;padding-top:28px;border-top:1px solid #334155;
}
.stat-box{flex:1;text-align:center;padding:0 16px}
.stat-box+.stat-box{border-left:1px solid #334155}
.stat-label{font-size:0.65rem;text-transform:uppercase;letter-spacing:0.12em;color:#64748b;margin-bottom:6px}
.stat-value{font-size:2rem;font-weight:900;color:#f1f5f9}

/* ── Footer ── */
.rpt-footer{text-align:center;margin-top:56px;color:#1e293b;font-size:0.72rem}
"""


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------


async def build_session_report(db: AsyncSession, session_id: str) -> tuple[str, bytes]:
    """
    Return (filename, html_bytes) for a standalone session report.
    Aggregate statistics only — no player names or individual scores.
    """
    session = await db.get(GameSession, session_id)
    if not session:
        raise ValueError(f"Session {session_id} not found")

    game = await db.get(Game, session.game_id)
    course = await db.get(Course, session.course_id)

    q_result = await db.execute(
        select(Question)
        .where(Question.game_id == session.game_id)
        .order_by(Question.order_index)
    )
    questions = q_result.scalars().all()

    # Every image the report shows (prompt, options, canvas; §13 step 1), loaded with
    # its bytes in one query. Only the session's course's images: the API never lets a
    # question reference another course's, but a row written behind its back could.
    # image_labeling also needs each canvas image's size for
    # the overlay's aspect ratio. Keyed by image id: questions may share an image.
    wanted = list(
        dict.fromkeys(
            i for q in questions for i in image_service.image_ids_in_config(q.config)
        )
    )
    canvas_sizes: dict[str, tuple[int, int]] = {}
    image_bytes: dict[str, bytes] = {}
    if wanted:
        image_rows = await db.execute(
            select(Image.id, Image.width, Image.height, Image.data).where(
                Image.id.in_(wanted), Image.course_id == session.course_id
            )
        )
        for image_id, width, height, data in image_rows:
            canvas_sizes[image_id] = (width, height)
            image_bytes[image_id] = data

    s_result = await db.execute(
        select(SessionScore).where(SessionScore.session_id == session_id)
    )
    all_scores = s_result.scalars().all()

    # Every row is loaded: release the pooled connection before any Pillow work
    # (§7), then shrink and encode the images.
    await db.commit()
    uris = await _embed_images(image_bytes, wanted, session_id)
    del image_bytes

    # Group by question
    by_question: dict[int, list[SessionScore]] = defaultdict(list)
    for s in all_scores:
        by_question[s.question_id].append(s)

    # Unique players and totals for histogram
    player_totals: dict[str, float] = defaultdict(float)
    for s in all_scores:
        player_totals[s.user_id] += float(s.points_awarded)
    final_scores = list(player_totals.values())
    total_players = len(player_totals)

    max_possible = sum(q.points_value for q in questions)
    game_title = game.title if game else "Unknown Game"
    course_name = f"{course.name} — {course.semester}" if course else "Unknown Course"

    ts = session.completed_at or session.created_at
    date_played = ts.strftime("%B %d, %Y") if ts else "Unknown Date"

    # ── Question sections ──────────────────────────────────────────────────
    q_sections: list[str] = []
    for idx, q in enumerate(questions):
        q_scores = by_question.get(q.id, [])
        answered = len(q_scores)
        correct_count = sum(1 for s in q_scores if s.is_correct)

        dist: dict[str, int] = defaultdict(int)
        for s in q_scores:
            for key in _extract_answer_keys(q, s.answer_data):
                dist[key] += 1

        reveal = _answer_reveal(q)
        is_accuracy = q.grading_type == "ACCURACY"

        type_badge = {
            "multiple_choice": ("Multiple Choice", "badge-mc"),
            "true_false": ("True / False", "badge-tf"),
            "fill_in_the_blank": ("Fill in the Blank", "badge-fitb"),
            "multi_select": ("Multi-Select", "badge-mc"),
            "image_labeling": ("Image Labeling", "badge-mc"),
            "numeric_estimate": ("Numeric Estimate", "badge-mc"),
        }.get(q.type, (q.type, ""))
        type_label, type_class = type_badge

        grading_label = "Accuracy" if is_accuracy else "Completeness"
        grading_class = "badge-accuracy" if is_accuracy else "badge-completeness"

        pts_val = f"{q.points_value:g}"
        pts_label = f"{pts_val} pt{'s' if q.points_value != 1 else ''}"

        if q.type in ("multiple_choice", "true_false", "multi_select"):
            chart = _render_bar_chart(q, dict(dist), reveal, total_players, uris)
        elif q.type == "image_labeling":
            chart = _render_labeling(
                q,
                dict(dist),
                reveal,
                answered,
                canvas_sizes.get(q.config.get("canvas_image_id")),
                uris.get(q.config.get("canvas_image_id")),
                bool(q.config.get("canvas_image_id"))
                and q.config.get("canvas_image_id") not in uris,
            )
        elif q.type == "numeric_estimate":
            chart = _render_numeric_histogram(q, dict(dist), reveal)
        elif q.type == "fill_in_the_blank":
            chart = _render_word_cloud(q, dict(dist), reveal)
        else:
            chart = ""

        if is_accuracy and answered > 0:
            pct = round(correct_count / answered * 100)
            stats = (
                f'<div class="q-stats">'
                f"{answered} / {total_players} answered"
                f' · <span class="pct-correct">{pct}% correct</span>'
                f"</div>"
            )
        else:
            stats = f'<div class="q-stats">{answered} / {total_players} answered</div>'

        # The prompt image goes below the prompt, with its own alt text (T8).
        cfg = q.config if isinstance(q.config, dict) else {}
        prompt_img = _img(
            uris, cfg.get("prompt_image_id"), cfg.get("prompt_image_alt", ""), "q-img"
        )
        if prompt_img == _NOT_INCLUDED:
            prompt_img = f'<p class="q-img-missing">{_NOT_INCLUDED}</p>'

        # Prompt was already bleach-sanitised on write; embed as HTML
        q_sections.append(
            f'<div class="q-card">'
            f'<div class="q-meta">'
            f'<span class="q-num">Q{idx + 1} of {len(questions)}</span>'
            f'<span class="badge {type_class}">{_esc(type_label)}</span>'
            f'<span class="badge {grading_class}">{_esc(grading_label)}</span>'
            f'<span class="q-timing">{q.time_limit_seconds}s · {_esc(pts_label)}</span>'
            f"</div>"
            f'<p class="prompt">{q.prompt}</p>'
            f"{prompt_img}"
            f"{chart}"
            f"{stats}"
            f"</div>"
        )

    # ── Histogram ─────────────────────────────────────────────────────────
    buckets = _build_histogram(final_scores, max_possible)
    histogram = _render_histogram(buckets)
    avg = round(sum(final_scores) / len(final_scores), 1) if final_scores else 0
    high = max(final_scores) if final_scores else 0

    # ── Assemble document ─────────────────────────────────────────────────
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    safe = re.sub(r"[^a-zA-Z0-9-]", "_", game_title)  # spaces and special chars → _
    safe = re.sub(r"_+", "_", safe).strip("_")  # collapse runs, trim edges
    date_str = ts.strftime("%Y-%m-%d") if ts else "unknown"
    filename = f"report_{safe}_{date_str}_{session_id[:8]}.html"

    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=1024">
<title>{_esc(game_title)}</title>
<style>{_CSS}</style>
</head>
<body>
<div class="container">

<div class="rpt-header">
  <h1>{_esc(game_title)}</h1>
  <div class="rpt-meta">
    <span>{_esc(course_name)}</span>
    <span class="sep">·</span>
    <span>{_esc(date_played)}</span>
    <span class="sep">·</span>
    <span>{total_players} player{"s" if total_players != 1 else ""}</span>
    <span class="sep">·</span>
    <span>Max {max_possible:g} pts</span>
  </div>
</div>

<p class="section-label">Questions &amp; Results</p>

{"".join(q_sections)}

<div class="summary-card">
  <h2>Score Distribution</h2>
  {histogram}
  <div class="stats-row">
    <div class="stat-box">
      <div class="stat-label">Players</div>
      <div class="stat-value">{total_players}</div>
    </div>
    <div class="stat-box">
      <div class="stat-label">Average Score</div>
      <div class="stat-value">{avg:g}</div>
    </div>
    <div class="stat-box">
      <div class="stat-label">High Score</div>
      <div class="stat-value">{high:g}</div>
    </div>
    <div class="stat-box">
      <div class="stat-label">Max Possible</div>
      <div class="stat-value">{max_possible:g}</div>
    </div>
  </div>
</div>

<div class="rpt-footer">Generated by Buzzer · {_esc(timestamp)}</div>

</div>
</body>
</html>"""

    return filename, doc.encode()
