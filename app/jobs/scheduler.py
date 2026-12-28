"""A small in-process job scheduler (asyncio, no extra service).

Each job runs in its own loop: wait until the next run time, run, log the outcome, repeat.
A failing run is logged and the next one still happens. The jobs themselves are safe to run
concurrently, so an accidental second scheduler causes no duplicates, only extra queries.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.email import get_email_sender
from app.jobs import follow_up_reminders, notification_emails
from app.modules.outbox import service as outbox
from app.modules.security import codes, rate_limit

logger = logging.getLogger(__name__)

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(UTC)


class Schedule(Protocol):
    def next_after(self, now: datetime) -> datetime: ...


@dataclass(frozen=True)
class Every:
    """Every `seconds`, counted from the end of the previous run."""

    seconds: float

    def next_after(self, now: datetime) -> datetime:
        return now + timedelta(seconds=self.seconds)


@dataclass(frozen=True)
class DailyAt:
    """Once a day at a local wall-clock time."""

    at: time
    tz: ZoneInfo

    def next_after(self, now: datetime) -> datetime:
        local = now.astimezone(self.tz)
        candidate = datetime.combine(local.date(), self.at, tzinfo=self.tz)
        if candidate <= local:
            candidate = datetime.combine(local.date() + timedelta(days=1), self.at, tzinfo=self.tz)
        return candidate.astimezone(UTC)


@dataclass(frozen=True)
class ScheduledJob:
    name: str
    schedule: Schedule
    run: Callable[[], Awaitable[object]]


class Scheduler:
    def __init__(self, jobs: Sequence[ScheduledJob], *, clock: Clock = utc_now) -> None:
        self.jobs = list(jobs)
        self._clock = clock

    async def run(self, stop: asyncio.Event) -> None:
        """Run every job on its schedule until `stop` is set."""
        for job in self.jobs:
            logger.info(
                "Scheduled %s: next run %s", job.name, job.schedule.next_after(self._clock())
            )
        await asyncio.gather(*(self._loop(job, stop) for job in self.jobs))

    async def _loop(self, job: ScheduledJob, stop: asyncio.Event) -> None:
        while not stop.is_set():
            now = self._clock()
            delay = max((job.schedule.next_after(now) - now).total_seconds(), 0)
            try:
                await asyncio.wait_for(stop.wait(), timeout=delay)
                return  # asked to stop
            except TimeoutError:
                pass
            await self.run_job(job)

    async def run_job(self, job: ScheduledJob) -> None:
        try:
            result = await job.run()
        except Exception:
            logger.exception("Job %s failed", job.name)
        else:
            logger.info("Job %s finished: %s", job.name, result)


# --------------------------------------------------------------------------- the jobs


async def send_notification_emails() -> notification_emails.RunResult:
    return await notification_emails.run_once(SessionLocal, get_email_sender())


async def send_follow_up_reminders() -> int:
    return await follow_up_reminders.run_once(SessionLocal)


async def send_account_emails() -> outbox.DeliveryResult:
    """Retry account emails whose first attempt (right after the request) failed."""
    return await outbox.deliver(SessionLocal, get_email_sender())


async def clean_up() -> dict[str, int]:
    return {
        "rate_limit_buckets": await rate_limit.purge_expired(SessionLocal),
        "sent_account_emails": await outbox.purge_sent(SessionLocal),
        "expired_email_codes": await codes.purge_expired(SessionLocal),
    }


def default_jobs() -> list[ScheduledJob]:
    return [
        ScheduledJob(
            "notification-emails",
            Every(settings.notification_email_interval_seconds),
            send_notification_emails,
        ),
        ScheduledJob(
            "account-emails",
            Every(settings.notification_email_interval_seconds),
            send_account_emails,
        ),
        ScheduledJob("clean-up", Every(3600), clean_up),
        ScheduledJob(
            "follow-up-reminders",
            DailyAt(settings.follow_up_reminder_time, ZoneInfo(settings.app_timezone)),
            send_follow_up_reminders,
        ),
    ]
