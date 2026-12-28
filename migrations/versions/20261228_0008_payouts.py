"""professional earnings, payouts and payout accounts

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EARNING_STATUSES = ("unpaid", "paid")
METHODS = ("bank_transfer", "cash", "mobile_money", "other")
PAYOUT_STATUSES = ("recorded", "voided")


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
    op.create_table(
        "payout_accounts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("professional_id", sa.Uuid(), nullable=False),
        sa.Column("bank_name", sa.String(length=100), nullable=False),
        sa.Column("account_number", sa.String(length=10), nullable=False),
        sa.Column("account_name", sa.String(length=150), nullable=False),
        *_timestamps(),
        _fk("payout_accounts", "professional_id", "professional_profiles", "CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payout_accounts")),
        sa.UniqueConstraint("professional_id", name=op.f("uq_payout_accounts_professional_id")),
    )

    op.create_table(
        "payouts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("professional_id", sa.Uuid(), nullable=False),
        sa.Column("amount_kobo", sa.Integer(), nullable=False),
        sa.Column("method", _enum("payout_method", METHODS), nullable=False),
        sa.Column("reference", sa.String(length=100), nullable=True),
        sa.Column("paid_on", sa.Date(), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("bank_name", sa.String(length=100), nullable=True),
        sa.Column("account_number", sa.String(length=10), nullable=True),
        sa.Column("account_name", sa.String(length=150), nullable=True),
        sa.Column("status", _enum("payout_status", PAYOUT_STATUSES), nullable=False),
        sa.Column("recorded_by_id", sa.Uuid(), nullable=True),
        sa.Column("voided_by_id", sa.Uuid(), nullable=True),
        sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("void_reason", sa.String(length=500), nullable=True),
        *_timestamps(),
        _fk("payouts", "professional_id", "professional_profiles", "RESTRICT"),
        _fk("payouts", "recorded_by_id", "users", "SET NULL"),
        _fk("payouts", "voided_by_id", "users", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payouts")),
    )
    for column in ("professional_id", "status"):
        op.create_index(op.f(f"ix_payouts_{column}"), "payouts", [column])

    op.create_table(
        "professional_earnings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("professional_id", sa.Uuid(), nullable=False),
        sa.Column("booking_id", sa.Uuid(), nullable=False),
        sa.Column("amount_kobo", sa.Integer(), nullable=False),
        sa.Column("status", _enum("earning_status", EARNING_STATUSES), nullable=False),
        sa.Column("payout_id", sa.Uuid(), nullable=True),
        sa.Column("adjusted_by_id", sa.Uuid(), nullable=True),
        sa.Column("adjustment_note", sa.String(length=300), nullable=True),
        *_timestamps(),
        _fk("professional_earnings", "professional_id", "professional_profiles", "RESTRICT"),
        _fk("professional_earnings", "booking_id", "bookings", "RESTRICT"),
        _fk("professional_earnings", "payout_id", "payouts", "SET NULL"),
        _fk("professional_earnings", "adjusted_by_id", "users", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_professional_earnings")),
        sa.UniqueConstraint("booking_id", name=op.f("uq_professional_earnings_booking_id")),
    )
    for column in ("professional_id", "status", "payout_id"):
        op.create_index(
            op.f(f"ix_professional_earnings_{column}"), "professional_earnings", [column]
        )


def downgrade() -> None:
    for column in ("payout_id", "status", "professional_id"):
        op.drop_index(
            op.f(f"ix_professional_earnings_{column}"), table_name="professional_earnings"
        )
    op.drop_table("professional_earnings")
    for column in ("status", "professional_id"):
        op.drop_index(op.f(f"ix_payouts_{column}"), table_name="payouts")
    op.drop_table("payouts")
    op.drop_table("payout_accounts")
