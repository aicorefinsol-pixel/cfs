"""One pass of the lead follow-up reminder job: `python manage.py lead_followup_tick`.

Calls apps.leads.reminders.notify_due_followups(), the same function the Celery beat entry
"notify-lead-followups-due" runs every minute. Safe to run any number of times: each follow-up
notifies once (unique dedup key). Useful to test reminders without a Celery worker.
"""

from django.core.management.base import BaseCommand

from apps.leads.reminders import notify_due_followups


class Command(BaseCommand):
    help = "Create in-app reminders for lead follow-ups that have come due (idempotent)."

    def handle(self, *args, **options):
        s = notify_due_followups()
        self.stdout.write(
            f"Lead follow-up tick: {s['due']} due, {s['created']} reminder(s) created, "
            f"{s['skipped']} skipped (RM inactive or without access)."
        )
