"""desktop_p1_branch_hierarchy

Revision ID: d7f1c2e3a4b5
Revises: c9d4e8a1f2b3
Create Date: 2026-12-08 23:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d7f1c2e3a4b5"
down_revision: str | Sequence[str] | None = "c9d4e8a1f2b3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "academic_branches",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("program_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["program_id"], ["academic_programs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("program_id", "code", name="uq_branch_prog_code"),
    )

    op.add_column("courses", sa.Column("branch_id", sa.UUID(), nullable=True))
    op.create_foreign_key(
        "fk_courses_branch_id_academic_branches",
        "courses",
        "academic_branches",
        ["branch_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_courses_branch_id", "courses", ["branch_id"], unique=False)

    op.add_column("users", sa.Column("branch_id", sa.UUID(), nullable=True))
    op.create_foreign_key(
        "fk_users_branch_id_academic_branches",
        "users",
        "academic_branches",
        ["branch_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_users_branch_id", "users", ["branch_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_users_branch_id", table_name="users")
    op.drop_constraint("fk_users_branch_id_academic_branches", "users", type_="foreignkey")
    op.drop_column("users", "branch_id")

    op.drop_index("ix_courses_branch_id", table_name="courses")
    op.drop_constraint("fk_courses_branch_id_academic_branches", "courses", type_="foreignkey")
    op.drop_column("courses", "branch_id")

    op.drop_table("academic_branches")
