"""Run a background job once: `python -m app.jobs <job>`."""

import argparse
import asyncio
import logging

from app.core.database import SessionLocal, engine
from app.core.email import get_email_sender
from app.jobs import follow_up_reminders, notification_emails

logger = logging.getLogger("app.jobs")

JOBS = {
    "notification-emails": "Email unread notifications (run every minute)",
    "follow-up-reminders": "Remind staff about due follow-ups (run daily)",
}


async def _run(job: str) -> None:
    try:
        if job == "notification-emails":
            result = await notification_emails.run_once(SessionLocal, get_email_sender())
            logger.info("notification-emails: %s", result)
        elif job == "follow-up-reminders":
            count = await follow_up_reminders.run_once(SessionLocal)
            logger.info("follow-up-reminders: %d follow-ups included", count)
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.jobs", description=__doc__)
    jobs = parser.add_subparsers(dest="job", required=True)
    for name, help_text in JOBS.items():
        jobs.add_parser(name, help=help_text)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    asyncio.run(_run(args.job))


if __name__ == "__main__":
    main()
