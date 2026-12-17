"""Close a past business date of Daily Progress (default: yesterday, IST).

    python manage.py capture_daily_progress [--date YYYY-MM-DD]
    python manage.py capture_daily_progress --date YYYY-MM-DD --correct --employee ID \
        --operator EMAIL --reason "why the closed figures were wrong"

Closing is idempotent: an employee who already has a snapshot for the date is left unchanged.
`--correct` appends the NEXT revision of one employee's closed day from the current calculation
(the earlier revision is never changed); it needs --employee, a --reason and --operator (the named,
active person who corrects; they must hold performance.manage_performance or
performance.finalize_performance; the system user is refused), and refuses when the current
figures equal the closed ones or the month's KRA is FINALIZED. The automatic close is the
Celery task performance.daily_progress_day_close (see performance.daily_close_schedule); this
command is for a manual close or a correction.
"""

from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils.dateparse import parse_date

from apps.accounts.models import User
from apps.core.errors import AppError
from apps.core.timeutils import now_ist
from apps.org.models import Employee
from apps.performance.daily_progress import append_correction, capture_day
from apps.recurring.generator import scheduler_user


class Command(BaseCommand):
    help = "Write the Daily Progress day-close snapshots for a past business date."

    def add_arguments(self, parser):
        parser.add_argument("--date", help="Business date YYYY-MM-DD (default: yesterday, IST).")
        parser.add_argument("--correct", action="store_true", help="Append a correction revision.")
        parser.add_argument("--employee", type=int, help="With --correct: the employee id.")
        parser.add_argument("--reason", help="With --correct: why the closed figures are wrong.")
        parser.add_argument("--operator", help="With --correct: email of the person correcting.")

    def handle(self, *args, **options):
        day = parse_date(options["date"]) if options.get("date") else None
        if options.get("date") and day is None:
            raise CommandError("Use --date YYYY-MM-DD.")
        day = day or now_ist().date() - timedelta(days=1)
        try:
            if options["correct"]:
                employee = Employee.objects.filter(pk=options.get("employee")).first()
                if employee is None:
                    raise CommandError("--correct needs --employee with an existing employee id.")
                operator = User.objects.filter(
                    email__iexact=(options.get("operator") or "").strip()
                ).first()
                if not (options.get("operator") or "").strip() or operator is None:
                    raise CommandError("--correct needs --operator with an existing user's email.")
                row = append_correction(
                    actor=operator,
                    employee=employee,
                    day=day,
                    reason=options.get("reason") or "",
                )
                self.stdout.write(
                    f"{day}: revision {row.revision} written for employee {row.employee_id}."
                )
                return
            result = capture_day(day, actor=scheduler_user())
        except AppError as error:
            raise CommandError(error.message) from error
        self.stdout.write(
            f"{result['date']}: {result['written']} written, {result['existing']} already "
            f"closed, {result['no_plan']} without a plan, {result['error']} failed."
        )
