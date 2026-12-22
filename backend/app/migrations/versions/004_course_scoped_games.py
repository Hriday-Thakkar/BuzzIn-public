"""Add games.course_id (course-scoped games) and retire user_game_access

Revision ID: 004
Revises: 003
Create Date: 2026-09-29

Backfills existing `games` rows in priority order, per T4's design doc
(docs/plans/host-admin-restructure.md):

  1. All of a game's sessions are in one course -> use that course.
  2. A game's sessions span more than one course -> use the most recent
     session's course, and log a warning naming every course touched (this
     collapses real data and must never happen silently).
  3. A game has zero sessions -> before user_game_access is dropped, use it
     as a last read: if every grantee of the game shares HOST access to
     exactly one common course, use that course.
  4. Anything still unresolved -> abort the migration and list the game IDs
     for manual assignment. Never guess.

Also logs both directions of the access-model change before dropping
user_game_access (which users lose access; which gain it), since course
access now implies access to every game in that course.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Sequence, Union

import sqlalchemy as sa
import structlog
from alembic import op

revision: str = "004"
down_revision: Union[str, None] = "003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

logger = structlog.get_logger()


def upgrade() -> None:
    bind = op.get_bind()

    # Nullable first -- existing rows must be backfilled before this can
    # become NOT NULL.
    op.add_column("games", sa.Column("course_id", sa.Integer(), nullable=True))

    game_ids = [row[0] for row in bind.execute(sa.text("SELECT id FROM games"))]

    # Sessions per game, oldest -> newest, so the last entry per game is the
    # most recent session (case 2's tie-break).
    sessions_by_game: dict[int, list[tuple[int, object]]] = defaultdict(list)
    for game_id, course_id, created_at in bind.execute(
        sa.text(
            "SELECT game_id, course_id, created_at FROM game_sessions "
            "ORDER BY created_at ASC"
        )
    ):
        sessions_by_game[game_id].append((course_id, created_at))

    # Read from user_game_access before it's dropped -- needed both to
    # resolve zero-session games (case 3) and for the bidirectional
    # access-change log below.
    grantees_by_game: dict[int, list[str]] = defaultdict(list)
    for user_id, game_id in bind.execute(
        sa.text("SELECT user_id, game_id FROM user_game_access")
    ):
        grantees_by_game[game_id].append(user_id)

    host_courses_by_user: dict[str, set[int]] = defaultdict(set)
    for user_id, course_id in bind.execute(
        sa.text("SELECT user_id, course_id FROM user_course_access WHERE role = 'HOST'")
    ):
        host_courses_by_user[user_id].add(course_id)

    resolved: dict[int, int] = {}
    unresolved: list[int] = []

    for game_id in game_ids:
        sessions = sessions_by_game.get(game_id, [])
        distinct_courses = {c for c, _ in sessions}

        if len(distinct_courses) == 1:
            resolved[game_id] = next(iter(distinct_courses))
            continue

        if len(distinct_courses) > 1:
            most_recent_course = sessions[-1][0]  # already ordered oldest->newest
            resolved[game_id] = most_recent_course
            logger.warning(
                "game_course_backfill_multi_course",
                game_id=game_id,
                courses_touched=sorted(distinct_courses),
                assigned_course=most_recent_course,
            )
            continue

        # Zero sessions: fall back to grantees' shared HOST-access course.
        grantees = grantees_by_game.get(game_id, [])
        if grantees:
            common: set[int] | None = None
            for user_id in grantees:
                user_courses = host_courses_by_user.get(user_id, set())
                common = user_courses if common is None else (common & user_courses)
            if common is not None and len(common) == 1:
                resolved[game_id] = next(iter(common))
                continue

        unresolved.append(game_id)

    if unresolved:
        raise RuntimeError(
            "Cannot backfill games.course_id for game IDs "
            f"{unresolved} -- no session history and no single common "
            "HOST-access course among their user_game_access grantees. "
            "Assign course_id manually for these games, then re-run the "
            "migration."
        )

    # Log both directions of the access-model change while user_game_access
    # still exists -- this is the last point "who had explicit access" is
    # queryable at all.
    for game_id, course_id in resolved.items():
        grantees = set(grantees_by_game.get(game_id, []))
        course_hosts = {
            user_id
            for user_id, courses in host_courses_by_user.items()
            if course_id in courses
        }
        for user_id in grantees - course_hosts:
            logger.warning(
                "game_access_change_lost",
                user_id=user_id,
                game_id=game_id,
                course_id=course_id,
            )
        for user_id in course_hosts - grantees:
            logger.warning(
                "game_access_change_gained",
                user_id=user_id,
                game_id=game_id,
                course_id=course_id,
            )

    for game_id, course_id in resolved.items():
        bind.execute(
            sa.text("UPDATE games SET course_id = :course_id WHERE id = :game_id"),
            {"course_id": course_id, "game_id": game_id},
        )

    op.alter_column("games", "course_id", existing_type=sa.Integer(), nullable=False)
    op.create_foreign_key(
        "fk_games_course_id", "games", "courses", ["course_id"], ["id"]
    )

    op.drop_table("user_game_access")


def downgrade() -> None:
    # Schema is reversible; the grant data user_game_access held is not --
    # this recreates an empty table, not the original grants.
    op.create_table(
        "user_game_access",
        sa.Column(
            "user_id",
            sa.String(36),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "game_id",
            sa.Integer,
            sa.ForeignKey("games.id", ondelete="CASCADE"),
            primary_key=True,
        ),
    )
    op.drop_constraint("fk_games_course_id", "games", type_="foreignkey")
    op.drop_column("games", "course_id")
