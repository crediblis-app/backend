"""Background jobs, run as commands by cron or the hosting platform's scheduler.

python -m app.jobs notification-emails   # every minute
python -m app.jobs follow-up-reminders   # once a day, e.g. 07:00 Africa/Lagos
"""
