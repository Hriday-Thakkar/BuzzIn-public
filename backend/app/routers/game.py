from __future__ import annotations

import io
import json
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..common.dependencies import get_current_user, require_user
from ..common.exceptions import NotFoundError
from ..config import settings
from ..database import get_db
from ..models.course import Course, CourseRoster, UserCourseAccess
from ..models.game import Game, Question
from ..models.session import GameSession
from ..models.user import User
from ..redis_client import get_redis
from ..schemas.admin import (
    GameCreate,
    GameResponse,
    GameUpdate,
    QuestionCreate,
    QuestionReorder,
    QuestionResponse,
    QuestionUpdate,
    RosterEntryPatch,
    RosterEntryResponse,
    RosterImportPayload,
    RosterUploadResult,
)
from ..schemas.game import (
    ActiveSessionItem,
    ImageResponse,
    MyCourseItem,
    MyGameItem,
    RoomCreateRequest,
    RoomCreateResponse,
    RoomInfoResponse,
)
from ..services import game_service, image_service
from ..services import state_service as state
from ..services.report_service import build_session_report
from ..services.roster_service import process_roster_rows

router = APIRouter(prefix="/game", tags=["game"])
logger = structlog.get_logger()


# ---------------------------------------------------------------------------
# Host resource discovery
# ---------------------------------------------------------------------------


@router.get("/my-courses", response_model=list[MyCourseItem])
async def my_courses(
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[dict]:
    """
    Returns courses the authenticated user can host.
    ADMIN sees all courses; USER sees courses with HOST role in user_course_access.
    """
    if user.role == "ADMIN":
        result = await db.execute(
            select(Course).order_by(Course.semester.desc(), Course.name)
        )
        return [
            {"id": c.id, "name": c.name, "semester": c.semester, "role": "HOST"}
            for c in result.scalars().all()
        ]

    result = await db.execute(
        select(Course, UserCourseAccess)
        .join(UserCourseAccess, UserCourseAccess.course_id == Course.id)
        .where(
            UserCourseAccess.user_id == user.id,
            UserCourseAccess.role == "HOST",
        )
        .order_by(Course.semester.desc(), Course.name)
    )
    return [
        {"id": c.id, "name": c.name, "semester": c.semester, "role": uca.role}
        for c, uca in result.all()
    ]


@router.get("/my-games", response_model=list[MyGameItem])
async def my_games(
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[Game]:
    """
    Returns games the authenticated user can run.
    ADMIN sees all games; USER sees games under courses they have HOST access
    to (games are course-scoped since T4 -- see
    docs/plans/host-admin-restructure.md; there is no separate per-game
    grant anymore).
    """
    if user.role == "ADMIN":
        result = await db.execute(select(Game).order_by(Game.title))
        return result.scalars().all()

    result = await db.execute(
        select(Game)
        .join(UserCourseAccess, UserCourseAccess.course_id == Game.course_id)
        .where(
            UserCourseAccess.user_id == user.id,
            UserCourseAccess.role == "HOST",
        )
        .order_by(Game.title)
    )
    return result.scalars().all()


@router.get("/my-active-sessions", response_model=list[ActiveSessionItem])
async def my_active_sessions(
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[dict]:
    """Returns LOBBY/IN_PROGRESS sessions hosted by the current user."""
    result = await db.execute(
        select(GameSession)
        .where(
            GameSession.host_user_id == user.id,
            GameSession.status.in_(["LOBBY", "IN_PROGRESS"]),
        )
        .order_by(GameSession.created_at.desc())
    )
    sessions = result.scalars().all()

    rows = []
    for s in sessions:
        game = await db.get(Game, s.game_id)
        course = await db.get(Course, s.course_id)
        rows.append(
            {
                "session_id": s.id,
                "room_code": s.room_code,
                "status": s.status,
                "game_title": game.title if game else "Unknown",
                "course_name": course.name if course else "Unknown",
                "course_semester": course.semester if course else "",
            }
        )
    return rows


@router.get("/my-sessions", response_model=list[ActiveSessionItem])
async def my_sessions(
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[dict]:
    """
    Returns a host's own sessions, any status -- unlike my-active-sessions
    (LOBBY/IN_PROGRESS only), this is what lets a host list and download
    from their own COMPLETED sessions. ADMIN sees every session, not just
    their own, matching the my-courses/my-games pattern (see
    docs/plans/host-admin-restructure.md).
    """
    query = select(GameSession).order_by(GameSession.created_at.desc())
    if user.role != "ADMIN":
        query = query.where(GameSession.host_user_id == user.id)
    result = await db.execute(query)
    sessions = result.scalars().all()

    rows = []
    for s in sessions:
        game = await db.get(Game, s.game_id)
        course = await db.get(Course, s.course_id)
        rows.append(
            {
                "session_id": s.id,
                "room_code": s.room_code,
                "status": s.status,
                "game_title": game.title if game else "Unknown",
                "course_name": course.name if course else "Unknown",
                "course_semester": course.semester if course else "",
            }
        )
    return rows


@router.delete("/sessions/{session_id}", status_code=204)
async def delete_session(
    session_id: str,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    redis=Depends(get_redis),
) -> None:
    """Permanently delete a session and all associated scores. Host or admin only."""
    session = await db.get(GameSession, session_id)
    if not session:
        raise NotFoundError(f"Session {session_id} not found")

    if user.role != "ADMIN" and session.host_user_id != user.id:
        from ..common.exceptions import ForbiddenError

        raise ForbiddenError("Only the session host can delete this session")

    # Wipe Redis state (room key, player keys, question key, answered sets, dist hashes)
    await state.delete_room_state(redis, session.room_code, session_id)

    # Delete from MySQL — cascade="all, delete-orphan" removes session_scores automatically
    await db.delete(session)
    await db.commit()

    logger.info("session_deleted", session_id=session_id, deleted_by=user.id)


# ---------------------------------------------------------------------------
# Room management
# ---------------------------------------------------------------------------


@router.post("/rooms", response_model=RoomCreateResponse, status_code=201)
async def create_room(
    body: RoomCreateRequest,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    redis=Depends(get_redis),
) -> dict:
    session = await game_service.create_room(
        db=db,
        redis=redis,
        host=user,
        game_id=body.game_id,
        course_id=body.course_id,
        max_rooms=settings.MAX_ROOMS,
    )
    return {"room_code": session.room_code, "session_id": session.id}


@router.get("/rooms/{room_code}/ping")
async def ping_room(
    room_code: str,
    redis=Depends(get_redis),
) -> dict:
    """Public endpoint — no auth required. Confirms a room is joinable."""
    from ..services.state_service import get_room_state
    from ..common.exceptions import NotFoundError as _NF, ConflictError as _CE

    state = await get_room_state(redis, room_code.upper())
    if not state:
        raise _NF(f"Room '{room_code}' not found")
    if state.get("status") not in ("LOBBY", "IN_PROGRESS"):
        raise _CE("This game has already ended")
    return {"status": state.get("status")}


@router.get("/rooms/{room_code}", response_model=RoomInfoResponse)
async def get_room(
    room_code: str,
    _: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    redis=Depends(get_redis),
) -> dict:
    """Get session metadata for reconnection. Any authenticated user can call this."""
    session, _ = await game_service.get_session_by_code(db, redis, room_code.upper())

    # Fetch related records for the response
    game = await db.get(Game, session.game_id)
    course = await db.get(Course, session.course_id)

    q_count_result = await db.execute(
        select(Question).where(Question.game_id == session.game_id)
    )
    question_count = len(q_count_result.scalars().all())

    return {
        "session_id": session.id,
        "room_code": session.room_code,
        "status": session.status,
        "game_title": game.title if game else "Unknown",
        "course_id": session.course_id,
        "course_name": course.name if course else "Unknown",
        "course_semester": course.semester if course else "",
        "question_count": question_count,
    }


# ---------------------------------------------------------------------------
# Post-game guest reconciliation (host-facing)
# ---------------------------------------------------------------------------


@router.get("/sessions/{session_id}/guests")
async def list_session_guests(
    session_id: str,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[dict]:
    """List unmerged guest players from a completed session."""
    from ..models.session import SessionScore
    from ..models.user import User as UserModel

    session = await db.get(GameSession, session_id)
    if not session:
        raise NotFoundError(f"Session {session_id} not found")

    # Only the session host or an admin can see this
    if user.role != "ADMIN" and session.host_user_id != user.id:
        from ..common.exceptions import ForbiddenError

        raise ForbiddenError("Only the session host can view guest players")

    result = await db.execute(
        select(UserModel)
        .join(SessionScore, SessionScore.user_id == UserModel.id)
        .where(
            SessionScore.session_id == session_id,
            UserModel.role == "GUEST",
        )
        .distinct()
    )
    guests = result.scalars().all()
    return [
        {
            "id": g.id,
            "display_name": g.display_name,
            "email": g.email,
        }
        for g in guests
    ]


@router.post("/sessions/{session_id}/merge-guest", status_code=204)
async def merge_guest_for_session(
    session_id: str,
    body: dict,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    """Host-initiated guest merge. Delegates to the same logic as the admin endpoint."""
    from ..models.session import SessionScore
    from ..models.user import User as UserModel

    session = await db.get(GameSession, session_id)
    if not session:
        raise NotFoundError(f"Session {session_id} not found")
    if user.role != "ADMIN" and session.host_user_id != user.id:
        from ..common.exceptions import ForbiddenError

        raise ForbiddenError("Only the session host can merge guest players")

    guest_user_id: str = body.get("guest_user_id", "")
    target_netid: str = body.get("target_netid", "")

    if not guest_user_id or not target_netid:
        from ..common.exceptions import ConflictError

        raise ConflictError("guest_user_id and target_netid are required")

    guest = await db.get(UserModel, guest_user_id)
    if not guest or guest.role != "GUEST":
        raise NotFoundError(f"Guest user {guest_user_id} not found")

    real_result = await db.execute(
        select(UserModel).where(UserModel.netid == target_netid.lower())
    )
    real_user = real_result.scalar_one_or_none()
    if not real_user:
        raise NotFoundError(f"No user with netid '{target_netid}' found")

    scores_result = await db.execute(
        select(SessionScore).where(SessionScore.user_id == guest_user_id)
    )
    for score in scores_result.scalars().all():
        score.user_id = real_user.id

    await db.delete(guest)
    logger.info(
        "guest_merged_by_host",
        guest_id=guest_user_id,
        real_user_id=real_user.id,
        session_id=session_id,
    )


# ---------------------------------------------------------------------------
# Session score export
# ---------------------------------------------------------------------------


@router.get("/sessions/{session_id}/export")
async def export_session_scores(
    session_id: str,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> StreamingResponse:
    """Download session scores as a CSV. Accessible by the session host or an admin."""
    session = await db.get(GameSession, session_id)
    if not session:
        raise NotFoundError(f"Session {session_id} not found")

    if user.role != "ADMIN" and session.host_user_id != user.id:
        from ..common.exceptions import ForbiddenError

        raise ForbiddenError("Only the session host can export scores")

    from ..services.export_service import build_session_csv

    filename, content = await build_session_csv(db, session_id)

    return StreamingResponse(
        iter([content]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/sessions/{session_id}/report")
async def session_report(
    session_id: str,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Response:
    """Download a standalone HTML report for a session the caller hosts (or
    any session, for an admin). Accessible to any course host since this MR
    -- see the security check in docs/plans/host-admin-restructure.md."""
    session = await db.get(GameSession, session_id)
    if not session:
        raise NotFoundError(f"Session {session_id} not found")

    if user.role != "ADMIN" and session.host_user_id != user.id:
        from ..common.exceptions import ForbiddenError

        raise ForbiddenError("Only the session host can download this report")

    filename, content = await build_session_report(db, session_id)
    return Response(
        content=content,
        media_type="text/html",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ---------------------------------------------------------------------------
# Host-scoped game CRUD
# ---------------------------------------------------------------------------


@router.post("/games", response_model=GameResponse, status_code=201)
async def create_game(
    body: GameCreate,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Game:
    return await game_service.create_game(
        db, user, body.course_id, body.title, body.description, body.max_players
    )


@router.get("/games/{game_id}", response_model=GameResponse)
async def get_game(
    game_id: int,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Game:
    await game_service.assert_host_can_use_game(db, user, game_id)
    return await db.get(Game, game_id)


@router.put("/games/{game_id}", response_model=GameResponse)
async def update_game(
    game_id: int,
    body: GameUpdate,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Game:
    return await game_service.update_game(
        db, user, game_id, body.title, body.description, body.max_players
    )


@router.delete("/games/{game_id}", status_code=204)
async def delete_game(
    game_id: int,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    redis=Depends(get_redis),
) -> None:
    await game_service.delete_game(db, user, game_id, redis)


@router.get("/courses/{course_id}/games", response_model=list[GameResponse])
async def games_for_course(
    course_id: int,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[Game]:
    """Games under one course -- the Host app's course-first IA lists games
    this way, not via the unscoped my-games (which has no course_id in its
    response shape to filter on client-side)."""
    await game_service.assert_host_can_use_course(db, user, course_id)
    return await game_service.list_games_for_course(db, course_id)


# ---------------------------------------------------------------------------
# Host-scoped question CRUD
# ---------------------------------------------------------------------------


@router.get("/games/{game_id}/questions", response_model=list[QuestionResponse])
async def list_questions(
    game_id: int,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[Question]:
    await game_service.assert_host_can_use_game(db, user, game_id)
    result = await db.execute(
        select(Question)
        .where(Question.game_id == game_id)
        .order_by(Question.order_index)
    )
    return result.scalars().all()


@router.post(
    "/games/{game_id}/questions", response_model=QuestionResponse, status_code=201
)
async def create_question(
    game_id: int,
    body: QuestionCreate,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Question:
    return await game_service.create_question(db, user, game_id, body)


@router.put("/games/{game_id}/questions/{question_id}", response_model=QuestionResponse)
async def update_question(
    game_id: int,
    question_id: int,
    body: QuestionUpdate,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Question:
    return await game_service.update_question(db, user, game_id, question_id, body)


@router.delete("/games/{game_id}/questions/{question_id}", status_code=204)
async def delete_question(
    game_id: int,
    question_id: int,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    await game_service.delete_question(db, user, game_id, question_id)


@router.post("/games/{game_id}/questions/reorder", status_code=204)
async def reorder_questions(
    game_id: int,
    body: QuestionReorder,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    await game_service.reorder_questions(db, user, game_id, body.order)


# ---------------------------------------------------------------------------
# Host-scoped game JSON export / import
# ---------------------------------------------------------------------------


@router.get("/games/{game_id}/export")
async def export_game(
    game_id: int,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> StreamingResponse:
    await game_service.assert_host_can_use_game(db, user, game_id)
    filename, bundle = await game_service.export_game_bundle(db, game_id)
    content = json.dumps(bundle, indent=2, ensure_ascii=False).encode()
    return StreamingResponse(
        io.BytesIO(content),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/games/import", status_code=201)
async def import_game(
    file: Annotated[UploadFile, File(description="buzzer/game JSON bundle")],
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    course_id: int = Query(..., description="Course to attach the imported game to"),
) -> dict:
    # Checked before the file is even read -- see ../schemas/CLAUDE.md.
    await game_service.assert_host_can_use_course(db, user, course_id)
    game = await game_service.import_game_bundle(db, user, course_id, await file.read())
    return {"game_id": game.id}


# ---------------------------------------------------------------------------
# Host-scoped roster management
# ---------------------------------------------------------------------------


@router.get("/courses/{course_id}/roster", response_model=list[RosterEntryResponse])
async def course_roster(
    course_id: int,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[CourseRoster]:
    await game_service.assert_host_can_use_course(db, user, course_id)
    return await game_service.list_roster(db, course_id)


@router.post("/courses/{course_id}/roster/import", response_model=RosterUploadResult)
async def import_course_roster(
    course_id: int,
    payload: RosterImportPayload,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> RosterUploadResult:
    await game_service.assert_host_can_use_course(db, user, course_id)
    rows = [
        {"netid": r.netid, "full_name": r.full_name, "email": r.email}
        for r in payload.rows
    ]
    result = await process_roster_rows(db, course_id, rows)
    await db.commit()
    return result


@router.patch(
    "/courses/{course_id}/roster/{roster_id}", response_model=RosterEntryResponse
)
async def patch_course_roster_entry(
    course_id: int,
    roster_id: int,
    body: RosterEntryPatch,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> CourseRoster:
    await game_service.assert_host_can_use_course(db, user, course_id)
    return await game_service.patch_roster_entry(
        db, course_id, roster_id, body.is_active, body.netid, body.full_name, body.email
    )


# ---------------------------------------------------------------------------
# Course image library (T8, docs/plans/image-support.md §8, §11)
# ---------------------------------------------------------------------------


@router.get("/courses/{course_id}/images", response_model=list[ImageResponse])
async def list_course_images(
    course_id: int,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[dict]:
    await game_service.assert_host_can_use_course(db, user, course_id)
    return await image_service.list_images(db, course_id)


@router.post(
    "/courses/{course_id}/images", response_model=ImageResponse, status_code=201
)
async def upload_course_image(
    course_id: int,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    file: UploadFile = File(...),
) -> dict:
    await game_service.assert_host_can_use_course(db, user, course_id)
    return await image_service.upload_image(db, user, course_id, file)


@router.put("/courses/{course_id}/images/{image_id}", response_model=ImageResponse)
async def replace_course_image(
    course_id: int,
    image_id: str,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    file: UploadFile = File(...),
) -> dict:
    await game_service.assert_host_can_use_course(db, user, course_id)
    return await image_service.replace_image(db, user, course_id, image_id, file)


@router.delete("/courses/{course_id}/images/{image_id}", status_code=204)
async def delete_course_image(
    course_id: int,
    image_id: str,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    await game_service.assert_host_can_use_course(db, user, course_id)
    await image_service.delete_image(db, user, course_id, image_id)
