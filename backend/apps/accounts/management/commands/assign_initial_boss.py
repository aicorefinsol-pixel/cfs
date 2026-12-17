"""RETIRED (Nov 2026 owner decision): the Boss role can no longer be assigned or recreated.

    python manage.py assign_initial_boss --email admin@example.com [--apply]

The command is kept only so an old runbook fails with a clear message. With or without --apply it
changes nothing and exits with an error. HR now holds the HR KPI configuration and review, Admin the
incentive configuration and the Portfolio Review decisions.
"""

from django.core.management.base import BaseCommand, CommandError

from apps.accounts import services


class Command(BaseCommand):
    help = "RETIRED: the Boss role can no longer be assigned. Always refuses; changes nothing."

    def add_arguments(self, parser):
        parser.add_argument("--email", required=True)
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Accepted for old runbooks only; it changes nothing.",
        )

    def handle(self, *args, **options):
        result = services.assign_initial_boss(email=options["email"], apply=options["apply"])
        for key in (
            "email",
            "accounts_found",
            "account_active",
            "holds_admin",
            "boss_role_exists",
            "existing_boss_holders",
        ):
            self.stdout.write(f"{key}: {result[key]}")
        if result["problems"]:
            for problem in result["problems"]:
                self.stderr.write(f"REFUSED: {problem}")
            raise CommandError("No change was made.")
        raise CommandError("No change was made.")  # unreachable guard: the role is retired
