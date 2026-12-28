"""Daily reminder to staff about follow-ups that are due (or overdue and never reminded).

One notification per state, sent to the staff covering it. Each follow-up is included once;
rescheduling it resets the reminder.
"""

import logging
from collections import defaultdict
from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.clock import local_today
from app.modules.follow_ups.models import FollowUp, FollowUpStatus
from app.modules.notifications import service as notifications
from app.modules.notifications.types import NotificationType

logger = logging.getLogger(__name__)


async def run_once(
    session_factory: async_sessionmaker[AsyncSession], *, today: date | None = None
) -> int:
    """Returns how many follow-ups were included in reminders."""
    today = today or local_today()
    async with session_factory() as db:
        due = list(
            await db.scalars(
                select(FollowUp)
                .where(
                    FollowUp.status == FollowUpStatus.PENDING,
                    FollowUp.due_on <= today,
                    FollowUp.reminded_at.is_(None),
                )
                .with_for_update(skip_locked=True, of=FollowUp)
            )
        )
        by_state: dict[int, list[FollowUp]] = defaultdict(list)
        for follow_up in due:
            by_state[follow_up.booking.state_id].append(follow_up)

        now = datetime.now(UTC)
        for state_id, items in by_state.items():
            count = len(items)
            notifications.notify(
                db,
                await notifications.staff_for_state(db, state_id),
                NotificationType.FOLLOW_UPS_DUE,
                f"{count} follow-up{'s' if count != 1 else ''} due",
                "Open the follow-ups list to contact the patients.",
                entity=("follow_ups", "due"),
            )
            for follow_up in items:
                follow_up.reminded_at = now
        await db.commit()
    return len(due)
