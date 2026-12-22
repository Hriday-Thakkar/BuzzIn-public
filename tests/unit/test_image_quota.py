"""
Unit tests for image_service.check_course_quota, the pure per-course image quota
rule (docs/plans/image-support.md §7, §18). No app, DB or Docker needed; run from
the repo root with `PYTHONPATH=backend python -m pytest tests/unit -q`.
"""
from __future__ import annotations

import pytest

from app.common.exceptions import PayloadTooLargeError
from app.services.image_service import check_course_quota

MB = 1024 * 1024
LIMIT = 200 * MB


def test_under_the_limit_passes():
    check_course_quota(usage=100 * MB, new_size=2 * MB, old_size=0, limit=LIMIT)


def test_exactly_at_the_limit_passes():
    check_course_quota(usage=LIMIT - 2 * MB, new_size=2 * MB, old_size=0, limit=LIMIT)


def test_one_byte_over_raises_with_the_usage_in_the_message():
    with pytest.raises(PayloadTooLargeError) as excinfo:
        check_course_quota(usage=LIMIT - 2 * MB, new_size=2 * MB + 1, old_size=0, limit=LIMIT)
    assert excinfo.value.status_code == 413
    assert "198.0 MB of 200 MB used" in excinfo.value.message


def test_replace_counts_new_minus_old():
    # usage + new alone would exceed the limit, but the replaced image's bytes go away.
    check_course_quota(usage=LIMIT - 1 * MB, new_size=2 * MB, old_size=1 * MB, limit=LIMIT)
    with pytest.raises(PayloadTooLargeError):
        check_course_quota(usage=LIMIT - 1 * MB, new_size=2 * MB, old_size=0, limit=LIMIT)
