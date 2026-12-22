from __future__ import annotations

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy import DateTime, ForeignKey, Integer, String, func
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base

# MEDIUMBLOB (16 MB) on MySQL; a plain BLOB would cap at 64 KB.
_ImageBytes = sa.LargeBinary().with_variant(mysql.MEDIUMBLOB(), "mysql")


class Image(Base):
    """
    One image in a course's image library (T8, docs/plans/image-support.md §6).

    `data` is deferred so listing a course's images never loads the bytes. With the
    async engine, reading `image.data` on a row loaded without `undefer(Image.data)`
    raises MissingGreenlet instead of lazy-loading, so every path that needs the
    bytes must ask for them in its query.
    """

    __tablename__ = "images"

    # Lowercase UUIDv4, generated server-side; also the public handle in /api/images/{id}.
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    course_id: Mapped[int] = mapped_column(
        ForeignKey("courses.id"), nullable=False, index=True
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(50), nullable=False)
    data: Mapped[bytes] = mapped_column(_ImageBytes, nullable=False, deferred=True)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    width: Mapped[int] = mapped_column(Integer, nullable=False)
    height: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    # SET NULL so deleting a user (DELETE /api/admin/users/{id}) keeps working.
    created_by: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
