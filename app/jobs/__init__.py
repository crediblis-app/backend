"""Background jobs.

Run `python -m app.jobs scheduler` as its own long-running process (recommended), or set
SCHEDULER_ENABLED=true to run the scheduler inside the API. Single runs for cron:
`python -m app.jobs notification-emails` and `python -m app.jobs follow-up-reminders`.
"""
