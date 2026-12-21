"""Seed for the task / navigation browser tests (frontend/e2e/department-nav-and-tasks.spec.ts).

Run after seed_redemption.py, against the same throw-away database (the name must contain "e2e"):

    DJANGO_SETTINGS_MODULE=config.settings.e2e DATABASE_URL=postgres://.../cfs_ops_e2e \
        python e2e/seed_task_workflows.py

It gives e2e.ops2 two DAILY responsibilities and runs the generator once, so the Received tab shows
two generated "Daily / scheduled responsibilities" of different responsibilities. Made-up data only.
"""

import os
import sys

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.e2e")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import django  # noqa: E402

django.setup()

from datetime import time  # noqa: E402

from django.conf import settings  # noqa: E402
from django.utils import timezone  # noqa: E402

DATABASE = settings.DATABASES["default"]["NAME"]
if "e2e" not in str(DATABASE):
    sys.exit(f"Refusing to seed database {DATABASE!r}: its name must contain 'e2e'.")

from apps.accounts.models import User  # noqa: E402
from apps.org.models import Department, Employee  # noqa: E402
from apps.recurring import generator  # noqa: E402
from apps.recurring.models import (  # noqa: E402
    RecurringSchedule,
    Responsibility,
    ResponsibilityOwner,
)
from apps.tasks.models import TaskCategory  # noqa: E402

DEPARTMENT_ADMINS = {
    "e2e.admin.ops@example.com": ("E2E Admin Ops", "OPS"),
    "e2e.admin.hr@example.com": ("E2E Admin HR", "HR"),
    "e2e.admin.ins@example.com": ("E2E Admin Insurance", "INS"),
    "e2e.admin.loan@example.com": ("E2E Admin Loan", "LOAN"),
}


def make_department_admins():
    """Admin logins filed in a department, to prove the menu rule: no department = full menu,
    an Admin assigned to a department follows that department's restrictions."""
    import os

    from django.contrib.auth.models import Group

    from apps.accounts.tests.factories import UserFactory
    from apps.org.tests.factories import EmployeeFactory

    password = os.environ.get("E2E_PASSWORD")
    if not password:
        raise RuntimeError("Set E2E_PASSWORD before running the E2E seed script.")
    for email, (full_name, code) in DEPARTMENT_ADMINS.items():
        if User.objects.filter(email=email).exists():
            continue
        first, _, last = full_name.partition(" ")
        user = UserFactory(email=email, first_name=first, last_name=last, password=password)
        user.groups.set(Group.objects.filter(name="Admin"))
        assert user.groups.count() == 1, email
        EmployeeFactory(
            user=user,
            email=email,
            full_name=full_name,
            department=Department.objects.get(code=code),
        )


DUTIES = (("E2E_FEED_UPLOAD", "E2E Feed Upload"), ("E2E_MAIL_CHECK", "E2E Mail Check"))


def make_marketing_employee():
    """An employee record for e2e.dm (the base seed gives it none), so tasks can be assigned."""
    from django.contrib.auth.models import Group

    from apps.org.tests.factories import EmployeeFactory

    user = User.objects.get(email="e2e.dm@example.com")
    # the base seed gives this login only lead permissions; tasks need the Employee role too
    user.groups.add(Group.objects.get(name="Employee"))
    if Employee.objects.filter(user=user).exists():
        return
    EmployeeFactory(
        user=user,
        email=user.email,
        full_name="E2E Marketing",
        department=Department.objects.get(code="DM"),
    )


def main():
    make_marketing_employee()
    make_department_admins()
    if Responsibility.objects.filter(code=DUTIES[0][0]).exists():
        print("E2E task data already seeded; nothing to do.")
        return
    owner = Employee.objects.get(email="e2e.ops2@example.com")
    admin = User.objects.get(email="e2e.admin@example.com")
    department = Department.objects.get(code="OPS")
    category = TaskCategory.objects.filter(is_active=True).first()
    today = timezone.localdate()
    for code, name in DUTIES:
        responsibility = Responsibility.objects.create(
            code=code, name=name, department=department, category=category, priority="LOW"
        )
        ResponsibilityOwner.objects.create(
            responsibility=responsibility,
            employee=owner,
            effective_from=today,
            assigned_by=admin,
        )
        RecurringSchedule.objects.create(
            responsibility=responsibility,
            title=name,
            frequency="DAILY",
            run_time=time(0, 1),
            non_working_day_policy="NEXT_WORKING_DAY",
            effective_from=today,
        )
    summary = generator.generate_due_occurrences()
    print(f"Seeded {len(DUTIES)} responsibilities in {DATABASE}; generator: {summary}")


if __name__ == "__main__":
    main()
