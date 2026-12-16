"""professionals: profiles and private documents

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PROFESSIONS = (
    "medical_doctor", "nurse", "midwife", "physiotherapist", "pharmacist",
    "medical_lab_scientist", "dentist", "optometrist", "dietitian", "psychologist",
    "community_health_worker", "other",
)  # fmt: skip
STATUSES = ("pending", "verified", "approved", "rejected", "suspended")
DOCUMENT_KINDS = ("licence", "certificate", "government_id", "cv", "other")


def _timestamps() -> list[sa.Column[object]]:
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def _enum(name: str, values: Sequence[str]) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, length=30)


def upgrade() -> None:
    op.create_table(
        "professional_profiles",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("profession", _enum("profession", PROFESSIONS), nullable=False),
        sa.Column("license_number", sa.String(length=50), nullable=False),
        sa.Column("years_of_experience", sa.Integer(), nullable=False),
        sa.Column("workplace", sa.String(length=200), nullable=True),
        sa.Column("state_id", sa.Integer(), nullable=False),
        sa.Column("lga_id", sa.Integer(), nullable=True),
        sa.Column("address", sa.String(length=300), nullable=False),
        sa.Column("bio", sa.Text(), nullable=True),
        sa.Column("status", _enum("professional_status", STATUSES), nullable=False),
        sa.Column("status_note", sa.String(length=500), nullable=True),
        sa.Column("verified_by_id", sa.Uuid(), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_by_id", sa.Uuid(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["approved_by_id"],
            ["users.id"],
            name=op.f("fk_professional_profiles_approved_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["lga_id"],
            ["lgas.id"],
            name=op.f("fk_professional_profiles_lga_id_lgas"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["state_id"],
            ["states.id"],
            name=op.f("fk_professional_profiles_state_id_states"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_professional_profiles_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["verified_by_id"],
            ["users.id"],
            name=op.f("fk_professional_profiles_verified_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_professional_profiles")),
        sa.UniqueConstraint("user_id", name=op.f("uq_professional_profiles_user_id")),
    )
    op.create_index(
        op.f("ix_professional_profiles_profession"), "professional_profiles", ["profession"]
    )
    op.create_index(
        op.f("ix_professional_profiles_state_id"), "professional_profiles", ["state_id"]
    )
    op.create_index(op.f("ix_professional_profiles_status"), "professional_profiles", ["status"])

    op.create_table(
        "professional_documents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("kind", _enum("document_kind", DOCUMENT_KINDS), nullable=False),
        sa.Column("key", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=50), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["professional_profiles.id"],
            name=op.f("fk_professional_documents_profile_id_professional_profiles"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_professional_documents")),
        sa.UniqueConstraint("key", name=op.f("uq_professional_documents_key")),
    )
    op.create_index(
        op.f("ix_professional_documents_profile_id"), "professional_documents", ["profile_id"]
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_professional_documents_profile_id"), table_name="professional_documents")
    op.drop_table("professional_documents")
    op.drop_index(op.f("ix_professional_profiles_status"), table_name="professional_profiles")
    op.drop_index(op.f("ix_professional_profiles_state_id"), table_name="professional_profiles")
    op.drop_index(op.f("ix_professional_profiles_profession"), table_name="professional_profiles")
    op.drop_table("professional_profiles")
