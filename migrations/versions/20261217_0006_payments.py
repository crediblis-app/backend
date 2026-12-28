"""payments

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-17

Also adds the `paid` booking status. Booking status is a plain string column (no database
enum or CHECK constraint), so that needs no schema change.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATUSES = ("pending", "success", "failed")


def _fk(column: str, target: str, ondelete: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=op.f(f"fk_payments_{column}_{target}"), ondelete=ondelete
    )


def upgrade() -> None:
    op.create_table(
        "payments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("booking_id", sa.Uuid(), nullable=False),
        sa.Column("payer_id", sa.Uuid(), nullable=True),
        sa.Column("reference", sa.String(length=64), nullable=False),
        sa.Column("amount_kobo", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=3), server_default="NGN", nullable=False),
        sa.Column(
            "status",
            sa.Enum(*STATUSES, name="payment_status", native_enum=False, length=20),
            nullable=False,
        ),
        sa.Column("authorization_url", sa.String(length=500), nullable=True),
        sa.Column("access_code", sa.String(length=100), nullable=True),
        sa.Column("gateway_id", sa.String(length=50), nullable=True),
        sa.Column("channel", sa.String(length=30), nullable=True),
        sa.Column("gateway_response", sa.String(length=300), nullable=True),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("needs_review", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("review_reason", sa.String(length=300), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        _fk("booking_id", "bookings", "RESTRICT"),
        _fk("payer_id", "users", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payments")),
        sa.UniqueConstraint("reference", name=op.f("uq_payments_reference")),
    )
    for column in ("booking_id", "payer_id", "status", "needs_review"):
        op.create_index(op.f(f"ix_payments_{column}"), "payments", [column])


def downgrade() -> None:
    for column in ("needs_review", "status", "payer_id", "booking_id"):
        op.drop_index(op.f(f"ix_payments_{column}"), table_name="payments")
    op.drop_table("payments")
