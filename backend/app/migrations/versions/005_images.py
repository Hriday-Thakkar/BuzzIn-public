"""Add the images table (course-scoped image library, T8)

Revision ID: 005
Revises: 004
Create Date: 2026-10-02

See docs/plans/image-support.md §6. The image bytes go in a MEDIUMBLOB column,
written out explicitly here: autogenerate would produce a 64 KB BLOB.

WARNING: downgrade() drops the table and every stored image with it. The images
can't be recovered from anywhere else.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "005"
down_revision: Union[str, None] = "004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "images",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "course_id", sa.Integer(), sa.ForeignKey("courses.id"), nullable=False
        ),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("content_type", sa.String(50), nullable=False),
        sa.Column(
            "data",
            sa.LargeBinary().with_variant(mysql.MEDIUMBLOB(), "mysql"),
            nullable=False,
        ),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column(
            "created_by",
            sa.String(36),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now()),
    )
    op.create_index("ix_images_course_id", "images", ["course_id"])


def downgrade() -> None:
    # Destroys every stored image (see the module docstring). Dropping the table
    # drops its indexes too; dropping ix_images_course_id first fails on MySQL
    # (error 1553: the course_id foreign key needs it).
    op.drop_table("images")
