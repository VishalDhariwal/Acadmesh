"""phase8_schema_foundation

Revision ID: c9d4e8a1f2b3
Revises: b2e83f3a5dfe
Create Date: 2026-12-08 22:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "c9d4e8a1f2b3"
down_revision: str | Sequence[str] | None = "b2e83f3a5dfe"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Embedding & chunking provenance on embedding_models
    op.add_column(
        "embedding_models",
        sa.Column(
            "normalize_embeddings",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
    )
    op.add_column(
        "embedding_models",
        sa.Column(
            "chunking_config_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column(
        "embedding_models",
        sa.Column(
            "pipeline_version",
            sa.String(length=32),
            server_default=sa.text("'1.0.0'"),
            nullable=False,
        ),
    )

    # 2. Academic years progression order
    op.add_column(
        "academic_years",
        sa.Column("progression_order", sa.SmallInteger(), nullable=True),
    )

    # 3. Courses: session, section, approval workflow, local personal marker
    op.add_column(
        "courses",
        sa.Column("academic_session", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "courses",
        sa.Column("section", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "courses",
        sa.Column(
            "approval_status",
            sa.String(length=32),
            server_default=sa.text("'approved'"),
            nullable=False,
        ),
    )
    op.add_column(
        "courses",
        sa.Column(
            "is_local_personal",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_courses_approval_status",
        "courses",
        "approval_status IN ('approved', 'pending_review', 'rejected')",
    )
    op.create_index(
        "ix_courses_semester_approval",
        "courses",
        ["university_id", "program_id", "semester_id", "approval_status"],
        unique=False,
    )

    # 4. Users: student academic profile & preferred knowledge source
    op.add_column("users", sa.Column("program_id", sa.UUID(), nullable=True))
    op.add_column("users", sa.Column("admission_batch_year", sa.SmallInteger(), nullable=True))
    op.add_column("users", sa.Column("current_academic_year_id", sa.UUID(), nullable=True))
    op.add_column("users", sa.Column("current_year_of_study", sa.SmallInteger(), nullable=True))
    op.add_column("users", sa.Column("current_semester_number", sa.SmallInteger(), nullable=True))
    op.add_column(
        "users",
        sa.Column(
            "preferred_knowledge_source",
            sa.String(length=32),
            server_default=sa.text("'shared'"),
            nullable=False,
        ),
    )
    op.create_foreign_key(
        "fk_users_program_id_academic_programs",
        "users",
        "academic_programs",
        ["program_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_users_current_academic_year_id_academic_years",
        "users",
        "academic_years",
        ["current_academic_year_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_check_constraint(
        "ck_users_knowledge_source",
        "users",
        "preferred_knowledge_source IN ('shared', 'local', 'both')",
    )
    op.create_check_constraint(
        "ck_users_current_semester",
        "users",
        "current_semester_number IS NULL OR (current_semester_number BETWEEN 1 AND 16)",
    )
    op.create_check_constraint(
        "ck_users_current_year_of_study",
        "users",
        "current_year_of_study IS NULL OR (current_year_of_study BETWEEN 1 AND 10)",
    )
    op.create_index(
        "ix_users_academic_profile",
        "users",
        ["university_id", "program_id", "current_semester_number"],
        unique=False,
    )

    # 5. Documents: optional instructor & course section metadata
    op.add_column("documents", sa.Column("instructor_name", sa.String(length=255), nullable=True))
    op.add_column("documents", sa.Column("course_section", sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.drop_column("documents", "course_section")
    op.drop_column("documents", "instructor_name")

    op.drop_index("ix_users_academic_profile", table_name="users")
    op.drop_constraint("ck_users_current_year_of_study", "users", type_="check")
    op.drop_constraint("ck_users_current_semester", "users", type_="check")
    op.drop_constraint("ck_users_knowledge_source", "users", type_="check")
    op.drop_constraint(
        "fk_users_current_academic_year_id_academic_years", "users", type_="foreignkey"
    )
    op.drop_constraint("fk_users_program_id_academic_programs", "users", type_="foreignkey")
    op.drop_column("users", "preferred_knowledge_source")
    op.drop_column("users", "current_semester_number")
    op.drop_column("users", "current_year_of_study")
    op.drop_column("users", "current_academic_year_id")
    op.drop_column("users", "admission_batch_year")
    op.drop_column("users", "program_id")

    op.drop_index("ix_courses_semester_approval", table_name="courses")
    op.drop_constraint("ck_courses_approval_status", "courses", type_="check")
    op.drop_column("courses", "is_local_personal")
    op.drop_column("courses", "approval_status")
    op.drop_column("courses", "section")
    op.drop_column("courses", "academic_session")

    op.drop_column("academic_years", "progression_order")

    op.drop_column("embedding_models", "pipeline_version")
    op.drop_column("embedding_models", "chunking_config_json")
    op.drop_column("embedding_models", "normalize_embeddings")
