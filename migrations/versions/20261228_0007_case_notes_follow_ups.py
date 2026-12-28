"""case notes, follow-ups, and staff-confirmed booking payments

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-28

Also adds the `completed` booking status (a plain string column, so no schema change).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MODES = ("home_visit", "clinic", "teleconsultation")
NOTE_STATUSES = ("submitted", "returned", "reviewed")
FOLLOW_UP_STATUSES = ("pending", "completed", "cancelled")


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
    return sa.Enum(*values, name=name, native_enum=False, length=20)


def _fk(table: str, column: str, target: str, ondelete: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=op.f(f"fk_{table}_{column}_{target}"), ondelete=ondelete
    )


def upgrade() -> None:
    with op.batch_alter_table("bookings") as batch:
        batch.add_column(sa.Column("payment_confirmed_by_id", sa.Uuid(), nullable=True))
        batch.add_column(
            sa.Column("payment_confirmed_at", sa.DateTime(timezone=True), nullable=True)
        )
        batch.add_column(sa.Column("payment_note", sa.String(length=300), nullable=True))
        batch.create_foreign_key(
            op.f("fk_bookings_payment_confirmed_by_id_users"),
            "users",
            ["payment_confirmed_by_id"],
            ["id"],
            ondelete="SET NULL",
        )

    op.create_table(
        "case_notes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("booking_id", sa.Uuid(), nullable=False),
        sa.Column("professional_id", sa.Uuid(), nullable=False),
        sa.Column("consulted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("mode", _enum("consultation_mode", MODES), nullable=False),
        sa.Column("presenting_complaint", sa.Text(), nullable=False),
        sa.Column("history", sa.Text(), nullable=True),
        sa.Column("examination", sa.Text(), nullable=True),
        sa.Column("assessment", sa.Text(), nullable=False),
        sa.Column("plan", sa.Text(), nullable=False),
        sa.Column("prescriptions", sa.Text(), nullable=True),
        sa.Column("follow_up_in_days", sa.Integer(), nullable=True),
        sa.Column("status", _enum("case_note_status", NOTE_STATUSES), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("review_comment", sa.String(length=1000), nullable=True),
        sa.Column("reviewed_by_id", sa.Uuid(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        _fk("case_notes", "booking_id", "bookings", "RESTRICT"),
        _fk("case_notes", "professional_id", "professional_profiles", "RESTRICT"),
        _fk("case_notes", "reviewed_by_id", "users", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_case_notes")),
        sa.UniqueConstraint("booking_id", name=op.f("uq_case_notes_booking_id")),
    )
    for column in ("professional_id", "status"):
        op.create_index(op.f(f"ix_case_notes_{column}"), "case_notes", [column])

    op.create_table(
        "follow_ups",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("booking_id", sa.Uuid(), nullable=False),
        sa.Column("due_on", sa.Date(), nullable=False),
        sa.Column("purpose", sa.String(length=500), nullable=False),
        sa.Column("status", _enum("follow_up_status", FOLLOW_UP_STATUSES), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=True),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("closed_by_id", sa.Uuid(), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        _fk("follow_ups", "booking_id", "bookings", "CASCADE"),
        _fk("follow_ups", "created_by_id", "users", "SET NULL"),
        _fk("follow_ups", "closed_by_id", "users", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_follow_ups")),
    )
    for column in ("booking_id", "due_on", "status"):
        op.create_index(op.f(f"ix_follow_ups_{column}"), "follow_ups", [column])


def downgrade() -> None:
    for column in ("status", "due_on", "booking_id"):
        op.drop_index(op.f(f"ix_follow_ups_{column}"), table_name="follow_ups")
    op.drop_table("follow_ups")
    for column in ("status", "professional_id"):
        op.drop_index(op.f(f"ix_case_notes_{column}"), table_name="case_notes")
    op.drop_table("case_notes")
    with op.batch_alter_table("bookings") as batch:
        batch.drop_constraint(op.f("fk_bookings_payment_confirmed_by_id_users"), type_="foreignkey")
        batch.drop_column("payment_note")
        batch.drop_column("payment_confirmed_at")
        batch.drop_column("payment_confirmed_by_id")
