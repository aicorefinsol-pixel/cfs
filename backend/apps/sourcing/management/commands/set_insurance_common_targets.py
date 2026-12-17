"""Apply the final Insurance quarterly common targets (11 Dec 2026) through the audited Admin
service.

    python manage.py set_insurance_common_targets --admin admin@example.com --effective 2027-01-01

Without --apply it only prints what would be added. The targets are SHARED by the other roles that
reuse I15-I18 (Decision Maker, HR, Loan, Operations), so this is deliberate and explicit: it adds a
NEW version from the chosen quarter start and never edits an earlier one or a finalised quarter."""

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from apps.sourcing import services

FINAL = {
    "I15": (Decimal("10000"), None),
    "I16": (Decimal("10000"), None),
    "I17": (Decimal("1"), Decimal("2000000")),
    "I18": (Decimal("100000"), None),
}


class Command(BaseCommand):
    help = "Add the final I15-I18 quarterly common targets as new audited versions."

    def add_arguments(self, parser):
        parser.add_argument("--admin", required=True, help="Admin user's email")
        parser.add_argument("--effective", required=True, help="First day of a quarter, YYYY-MM-DD")
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, admin, effective, apply, **opts):
        # Users sign in with their email (USERNAME_FIELD); there is no username column.
        user = get_user_model().objects.filter(email=admin).first()
        if user is None:
            raise CommandError("No such user.")
        start = date.fromisoformat(effective)
        for code, (value, ticket) in FINAL.items():
            current = services.target_for(code, start)
            same = (
                current
                and current.target_value == value
                and (code != "I17" or current.min_average_ticket == ticket)
            )
            self.stdout.write(
                f"{code}: current {current.target_value if current else None} -> {value}"
                f"{' (already set)' if same else ''}"
            )
            if apply and not same:
                services.set_target(
                    actor=user,
                    code=code,
                    effective_from=start,
                    target_value=value,
                    min_average_ticket=ticket,
                    reason="Final business decision 11 Dec 2026 (quarterly common target)",
                )
        if not apply:
            self.stdout.write("Dry run: nothing changed. Add --apply to record the new versions.")
