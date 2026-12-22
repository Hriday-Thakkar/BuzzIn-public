"""
Migration test for 004_course_scoped_games.py.

This is where T4's actual risk lives (per docs/plans/host-admin-restructure.md):
a fresh-database `alembic upgrade head` run -- as every other test in this
suite implicitly does via `docker_stack` -- never exercises the backfill
logic at all, since a fresh database has no pre-existing Game rows. This
test runs the migration against an isolated, throwaway database (never the
shared `buzzer` test database other tests use) seeded with pre-migration
fixture rows covering all three resolvable backfill cases plus the
unresolvable-failure case, and asserts the exact outcome of each.

Sync test functions, deliberately: `alembic.command.upgrade()` calls
`asyncio.run()` internally (see app/migrations/env.py), which cannot nest
inside a pytest-asyncio-managed running loop -- so this file's async DB
work is wrapped in its own short-lived `asyncio.run()` calls, interleaved
with plain synchronous `command.upgrade()` calls, rather than living inside
one big `async def test_...`.
"""

from __future__ import annotations

import asyncio
import os
import pathlib
import sys
import uuid

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.ext.asyncio import create_async_engine

_REPO_ROOT = pathlib.Path(__file__).parent.parent.parent
_BACKEND_DIR = _REPO_ROOT / "backend"

# env.py does `from app.models import ...` -- inside the backend Docker
# container that resolves because WORKDIR is the container's /app; running
# from the host (as this test suite does) needs backend/ on sys.path
# explicitly so `app` is importable the same way.
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))


def _root_url(db_name: str) -> str:
    """Root credentials, localhost -- tests run on the host, not in Docker,
    so the `mysql` hostname the backend container uses isn't resolvable
    here; the published port (3306:3306 in docker-compose.yml) is."""
    password = os.environ["MYSQL_ROOT_PASSWORD"]
    return f"mysql+asyncmy://root:{password}@localhost:3306/{db_name}"


def _alembic_config(database_url: str) -> Config:
    cfg = Config(str(_BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(_BACKEND_DIR / "app" / "migrations"))
    # app/migrations/env.py reads DATABASE_URL from the environment at
    # upgrade/downgrade time (re-executed fresh on each command.* call).
    os.environ["DATABASE_URL"] = database_url
    return cfg


async def _create_database(db_name: str) -> None:
    engine = create_async_engine(_root_url("mysql"), isolation_level="AUTOCOMMIT")
    async with engine.connect() as conn:
        await conn.execute(sa.text(f"CREATE DATABASE `{db_name}`"))
    await engine.dispose()


async def _drop_database(db_name: str) -> None:
    engine = create_async_engine(_root_url("mysql"), isolation_level="AUTOCOMMIT")
    async with engine.connect() as conn:
        await conn.execute(sa.text(f"DROP DATABASE IF EXISTS `{db_name}`"))
    await engine.dispose()


@pytest.fixture()
def migration_test_db():
    """A fresh, isolated database for one test, dropped on teardown."""
    db_name = f"buzzer_migration_test_{uuid.uuid4().hex[:8]}"
    asyncio.run(_create_database(db_name))
    yield db_name
    asyncio.run(_drop_database(db_name))


async def _seed_common(conn) -> None:
    """Users + courses + course access shared by every scenario below."""
    await conn.execute(
        sa.text(
            "INSERT INTO users (id, username, password_hash, role) VALUES "
            "('u-host-a', 'host_a', 'x', 'USER'), "
            "('u-host-b', 'host_b', 'x', 'USER'), "
            "('u-grantee', 'grantee', 'x', 'USER')"
        )
    )
    await conn.execute(
        sa.text(
            "INSERT INTO courses (id, name, semester) VALUES "
            "(1, 'Course A', 'Test'), (2, 'Course B', 'Test')"
        )
    )
    await conn.execute(
        sa.text(
            "INSERT INTO user_course_access (user_id, course_id, role) VALUES "
            "('u-host-a', 1, 'HOST'), "
            "('u-host-b', 2, 'HOST'), "
            "('u-grantee', 1, 'HOST')"
        )
    )


async def _seed_three_cases(database_url: str) -> None:
    engine = create_async_engine(database_url)
    async with engine.begin() as conn:
        await _seed_common(conn)

        # Case 1: single-course game -> backfills to that one course.
        # Case 2: multi-course game -> backfills to the MOST RECENT
        #         session's course (course 2, later created_at).
        await conn.execute(
            sa.text(
                "INSERT INTO games (id, title, description, max_players) VALUES "
                "(1, 'Single-course game', '', 150), "
                "(2, 'Multi-course game', '', 150), "
                "(3, 'Zero-session game', '', 150)"
            )
        )
        await conn.execute(
            sa.text(
                "INSERT INTO game_sessions "
                "(id, room_code, game_id, course_id, status, created_at) VALUES "
                "('s1', 'AAAAAA', 1, 1, 'COMPLETED', '2026-01-01 00:00:00'), "
                "('s2', 'BBBBBB', 2, 1, 'COMPLETED', '2026-01-01 00:00:00'), "
                "('s3', 'CCCCCC', 2, 2, 'COMPLETED', '2026-01-02 00:00:00')"
            )
        )
        # Case 3: zero-session game, resolvable via its lone grantee's
        # single shared HOST course (course 1).
        await conn.execute(
            sa.text(
                "INSERT INTO user_game_access (user_id, game_id) VALUES "
                "('u-grantee', 3)"
            )
        )
    await engine.dispose()


async def _read_outcome(database_url: str, db_name: str) -> tuple[dict[int, int], bool]:
    engine = create_async_engine(database_url)
    async with engine.connect() as conn:
        result = await conn.execute(sa.text("SELECT id, course_id FROM games ORDER BY id"))
        course_by_game = {row.id: row.course_id for row in result}

        table_check = await conn.execute(
            sa.text(
                "SELECT COUNT(*) FROM information_schema.tables "
                "WHERE table_schema = :db AND table_name = 'user_game_access'"
            ),
            {"db": db_name},
        )
        user_game_access_exists = table_check.scalar() > 0
    await engine.dispose()
    return course_by_game, user_game_access_exists


async def _seed_unresolvable(database_url: str) -> None:
    engine = create_async_engine(database_url)
    async with engine.begin() as conn:
        await _seed_common(conn)
        # Zero sessions AND zero grantees -- exactly the shape a
        # freshly-seeded, never-played, admin-created game has (this is
        # not a contrived case -- it's what scripts/seed_demo.py produces).
        await conn.execute(
            sa.text(
                "INSERT INTO games (id, title, description, max_players) "
                "VALUES (1, 'Unresolvable game', '', 150)"
            )
        )
    await engine.dispose()


def test_course_id_backfill_resolves_all_three_cases(migration_test_db, capfd):
    from app.common.logging import configure_logging

    configure_logging()  # sets structlog's global processor chain/renderer

    db_name = migration_test_db
    database_url = _root_url(db_name)
    cfg = _alembic_config(database_url)

    command.upgrade(cfg, "003")
    asyncio.run(_seed_three_cases(database_url))

    # Not caplog: env.py's `fileConfig(config.config_file_name)` call (run
    # fresh on every command.upgrade()) resets stdlib logging's handlers
    # from alembic.ini's own [handlers]/[loggers] sections, which detaches
    # caplog's capture handler from the root logger before the migration's
    # own logger.warning() calls happen. alembic.ini's console handler
    # writes to sys.stderr regardless, so capfd (OS-level fd capture,
    # unaffected by which logging handler is attached) still sees it.
    capfd.readouterr()  # clear anything captured so far
    command.upgrade(cfg, "004")
    captured_err = capfd.readouterr().err

    course_by_game, user_game_access_exists = asyncio.run(
        _read_outcome(database_url, db_name)
    )

    assert course_by_game[1] == 1, "single-course game backfills to its one course"
    assert course_by_game[2] == 2, (
        "multi-course game backfills to its most recent session's course"
    )
    assert course_by_game[3] == 1, (
        "zero-session game backfills via its grantee's shared HOST course"
    )
    assert not user_game_access_exists, "user_game_access must be dropped"

    assert "game_course_backfill_multi_course" in captured_err, (
        "multi-course backfill (case 2) must log a warning naming the "
        f"courses touched; got: {captured_err!r}"
    )
    assert "game_access_change_gained" in captured_err, (
        "granting access via course membership (game 3 -> u-host-a, who "
        f"wasn't an explicit grantee) must be logged; got: {captured_err!r}"
    )


def test_course_id_backfill_fails_loudly_when_unresolvable(migration_test_db):
    db_name = migration_test_db
    database_url = _root_url(db_name)
    cfg = _alembic_config(database_url)

    command.upgrade(cfg, "003")
    asyncio.run(_seed_unresolvable(database_url))

    with pytest.raises(Exception, match="Cannot backfill"):
        command.upgrade(cfg, "004")
