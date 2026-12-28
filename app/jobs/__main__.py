"""Background jobs.

python -m app.jobs scheduler             # long-running: runs every job on its schedule
python -m app.jobs notification-emails   # run one job once (e.g. from cron)
python -m app.jobs follow-up-reminders
python -m app.jobs account-emails        # retry account emails that failed
python -m app.jobs clean-up              # expired counters and codes, old sent emails
"""

import argparse
import asyncio
import contextlib
import logging
import signal

from app.core.database import engine
from app.jobs.scheduler import Scheduler, default_jobs

logger = logging.getLogger("app.jobs")


async def _run_scheduler() -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        # Not available on Windows; Ctrl+C still stops the process there.
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop.set)
    try:
        await Scheduler(default_jobs()).run(stop)
    finally:
        await engine.dispose()


async def _run_once(name: str) -> None:
    scheduler = Scheduler(default_jobs())
    job = next(j for j in scheduler.jobs if j.name == name)
    try:
        await scheduler.run_job(job)
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> None:
    names = [job.name for job in default_jobs()]
    parser = argparse.ArgumentParser(prog="python -m app.jobs", description="Background jobs")
    parser.add_argument(
        "job", choices=["scheduler", *names], help="'scheduler', or one job to run once"
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(_run_scheduler() if args.job == "scheduler" else _run_once(args.job))


if __name__ == "__main__":
    main()
