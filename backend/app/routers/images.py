"""
Public image serving (T8, docs/plans/image-support.md §11).

`GET /api/images/{image_id}` has no auth: `<img>` can't send the Bearer token, so
the unguessable UUIDv4 is the capability. It never uses `get_db`: a hot image is
served from image_service's in-process caches with no DB work, and a miss uses one
short single-flight session.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import Response

from ..common.exceptions import NotFoundError
from ..schemas.image_refs import UUID_RE
from ..services import image_service

router = APIRouter(prefix="/images", tags=["images"])


def _etag_matches(header: str | None, etag: str) -> bool:
    """If-None-Match: `*`, or a comma-separated list of (possibly weak) tags."""
    if not header:
        return False
    if header.strip() == "*":
        return True
    for tag in header.split(","):
        tag = tag.strip()
        if tag.startswith("W/"):
            tag = tag[2:]
        if tag == etag:
            return True
    return False


@router.get("/{image_id}")
async def serve_image(image_id: str, request: Request) -> Response:
    if not UUID_RE.match(image_id):
        raise NotFoundError("Image not found")  # no DB work for junk ids

    sha256, _ = await image_service.get_image_meta(image_id)
    if _etag_matches(request.headers.get("if-none-match"), f'"{sha256}"'):
        return Response(
            status_code=304,
            headers={"ETag": f'"{sha256}"', "Cache-Control": "no-cache"},
        )

    # The bytes lookup returns the sha256 and type it actually loaded, so a replace
    # landing in between can't pair new bytes with the old ETag.
    sha256, content_type, data = await image_service.get_image_bytes(image_id, sha256)
    return Response(
        content=data,
        media_type=content_type,
        headers={
            "ETag": f'"{sha256}"',
            "Cache-Control": "no-cache",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "inline",
        },
    )
