import asyncio
from datetime import UTC, datetime, time
from zoneinfo import ZoneInfo

import pytest

from app.core.config import settings
from app.jobs import scheduler as scheduler_module
from app.jobs.__main__ import main
from app.jobs.scheduler import DailyAt, Every, ScheduledJob, Scheduler, default_jobs
from app.main import app, lifespan

LAGOS = ZoneInfo("Africa/Lagos")  # UTC+1, no daylight saving


def test_daily_at_uses_local_time() -> None:
    schedule = DailyAt(time(7, 0), LAGOS)
    before = datetime(2026, 12, 28, 5, 0, tzinfo=UTC)  # 06:00 in Lagos
    assert schedule.next_after(before) == datetime(2026, 12, 28, 6, 0, tzinfo=UTC)
    after = datetime(2026, 12, 28, 6, 0, tzinfo=UTC)  # exactly 07:00 in Lagos: run tomorrow
    assert schedule.next_after(after) == datetime(2026, 12, 29, 6, 0, tzinfo=UTC)


def test_every_counts_from_now() -> None:
    now = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
    assert Every(60).next_after(now) == datetime(2026, 12, 28, 12, 1, tzinfo=UTC)


async def test_scheduler_repeats_jobs_and_survives_failures() -> None:
    runs = {"ok": 0, "broken": 0}

    async def ok() -> str:
        runs["ok"] += 1
        return "done"

    async def broken() -> None:
        runs["broken"] += 1
        raise RuntimeError("boom")

    stop = asyncio.Event()
    scheduler = Scheduler(
        [ScheduledJob("ok", Every(0.01), ok), ScheduledJob("broken", Every(0.01), broken)]
    )
    task = asyncio.create_task(scheduler.run(stop))
    await asyncio.sleep(0.2)
    stop.set()
    await asyncio.wait_for(task, timeout=1)
    assert runs["ok"] >= 3
    assert runs["broken"] >= 3  # a failure doesn't stop later runs


async def test_stop_interrupts_a_long_wait() -> None:
    async def never() -> None:
        raise AssertionError("should not run")

    stop = asyncio.Event()
    task = asyncio.create_task(Scheduler([ScheduledJob("slow", Every(3600), never)]).run(stop))
    await asyncio.sleep(0.05)
    stop.set()
    await asyncio.wait_for(task, timeout=1)  # returns at once, no hour-long wait


def test_default_jobs_follow_settings() -> None:
    jobs = {job.name: job for job in default_jobs()}
    assert set(jobs) == {"notification-emails", "account-emails", "clean-up", "follow-up-reminders"}
    interval = Every(settings.notification_email_interval_seconds)
    assert jobs["notification-emails"].schedule == interval
    assert jobs["account-emails"].schedule == interval
    assert jobs["clean-up"].schedule == Every(3600)
    assert jobs["follow-up-reminders"].schedule == DailyAt(time(7, 0), LAGOS)


async def test_lifespan_runs_the_scheduler_only_when_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runs: list[int] = []

    async def job() -> None:
        runs.append(1)

    monkeypatch.setattr(
        scheduler_module, "default_jobs", lambda: [ScheduledJob("tick", Every(0.01), job)]
    )
    async with lifespan(app):
        await asyncio.sleep(0.05)
    assert runs == []  # disabled by default

    monkeypatch.setattr(settings, "scheduler_enabled", True)
    async with lifespan(app):
        await asyncio.sleep(0.1)
    assert len(runs) >= 2


def test_cli_rejects_unknown_jobs() -> None:
    with pytest.raises(SystemExit):
        main(["make-coffee"])


def test_unknown_timezone_is_rejected() -> None:
    from app.core.config import Settings

    with pytest.raises(ValueError, match="Unknown time zone"):
        Settings(app_timezone="Mars/Olympus_Mons", _env_file=None)
