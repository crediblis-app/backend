"""bookings and referrals

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SEXES = ("male", "female")
BOOKING_STATUSES = ("pending", "referred", "awaiting_payment", "cancelled")
REFERRAL_STATUSES = ("pending", "accepted", "declined", "withdrawn")
ACTIVE_REFERRAL = sa.text("status IN ('pending', 'accepted')")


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


def _fk(table: str, column: str, target: str, ondelete: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=op.f(f"fk_{table}_{column}_{target}"), ondelete=ondelete
    )


def upgrade() -> None:
    op.create_table(
        "bookings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("reference", sa.String(length=12), nullable=False),
        sa.Column("patient_id", sa.Uuid(), nullable=False),
        sa.Column("service_id", sa.Uuid(), nullable=True),
        sa.Column("complaint", sa.Text(), nullable=True),
        sa.Column("full_name", sa.String(length=150), nullable=False),
        sa.Column("sex", _enum("sex", SEXES), nullable=False),
        sa.Column("age", sa.Integer(), nullable=False),
        sa.Column("phone_number", sa.String(length=20), nullable=False),
        sa.Column("state_id", sa.Integer(), nullable=False),
        sa.Column("lga_id", sa.Integer(), nullable=False),
        sa.Column("address", sa.String(length=300), nullable=True),
        sa.Column("status", _enum("booking_status", BOOKING_STATUSES), nullable=False),
        sa.Column("fee_kobo", sa.Integer(), nullable=True),
        sa.Column("cancelled_by_id", sa.Uuid(), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancellation_reason", sa.String(length=500), nullable=True),
        *_timestamps(),
        _fk("bookings", "patient_id", "users", "RESTRICT"),
        _fk("bookings", "service_id", "services", "RESTRICT"),
        _fk("bookings", "state_id", "states", "RESTRICT"),
        _fk("bookings", "lga_id", "lgas", "RESTRICT"),
        _fk("bookings", "cancelled_by_id", "users", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bookings")),
        sa.UniqueConstraint("reference", name=op.f("uq_bookings_reference")),
    )
    for column in ("patient_id", "service_id", "state_id", "status"):
        op.create_index(op.f(f"ix_bookings_{column}"), "bookings", [column])

    op.create_table(
        "referrals",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("booking_id", sa.Uuid(), nullable=False),
        sa.Column("professional_id", sa.Uuid(), nullable=False),
        sa.Column("referred_by_id", sa.Uuid(), nullable=True),
        sa.Column("status", _enum("referral_status", REFERRAL_STATUSES), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("response_reason", sa.String(length=500), nullable=True),
        sa.Column("responded_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        _fk("referrals", "booking_id", "bookings", "CASCADE"),
        _fk("referrals", "professional_id", "professional_profiles", "RESTRICT"),
        _fk("referrals", "referred_by_id", "users", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_referrals")),
    )
    for column in ("booking_id", "professional_id", "status"):
        op.create_index(op.f(f"ix_referrals_{column}"), "referrals", [column])
    # At most one pending/accepted referral per booking.
    op.create_index(
        "uq_referrals_active_booking",
        "referrals",
        ["booking_id"],
        unique=True,
        postgresql_where=ACTIVE_REFERRAL,
        sqlite_where=ACTIVE_REFERRAL,
    )


def downgrade() -> None:
    op.drop_index("uq_referrals_active_booking", table_name="referrals")
    for column in ("status", "professional_id", "booking_id"):
        op.drop_index(op.f(f"ix_referrals_{column}"), table_name="referrals")
    op.drop_table("referrals")
    for column in ("status", "state_id", "service_id", "patient_id"):
        op.drop_index(op.f(f"ix_bookings_{column}"), table_name="bookings")
    op.drop_table("bookings")
