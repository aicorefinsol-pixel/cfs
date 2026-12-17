"""`python manage.py cfs_activation_readiness [--json] [--date YYYY-MM-DD]`

N8 (27 Oct 2026): read-only report of what each KRA plan still needs from the owner before it can
run (apps/performance/activation_readiness.py). It never writes; the output holds plan codes,
KPI codes, dates and counts only - no names, contact data or credentials.
"""

import json
from datetime import date

from django.core.management.base import BaseCommand, CommandError

from apps.performance import activation_readiness


class Command(BaseCommand):
    help = "Read-only: what each KRA plan still needs before activation (owner decisions)."

    def add_arguments(self, parser):
        parser.add_argument("--json", action="store_true", help="Machine-readable output.")
        parser.add_argument("--date", help="Report as of this date (default: today, IST).")

    def handle(self, *args, **options):
        try:
            day = date.fromisoformat(options["date"]) if options.get("date") else None
        except ValueError as error:
            raise CommandError("--date must be YYYY-MM-DD.") from error
        rows = activation_readiness.report(day)
        if options["json"]:
            self.stdout.write(json.dumps(rows, default=str, indent=2))
            return
        for row in rows:
            overdue = row["activation_overdue"]
            state = "OVERDUE (effective date passed while DRAFT)" if overdue else ""
            self.stdout.write(
                f"{row['configuration']} v{row['version']} {row['status']} "
                f"from {row['effective_from']} {state}".rstrip()
            )
            self.stdout.write(
                f"  employees resolving: {row['employees_resolving']}; defaults: "
                + (
                    ", ".join(
                        f"{d['department']}/{d['role']} from {d['effective_from']}"
                        for d in row["defaults"]
                    )
                    or "none"
                )
            )
            if row["placeholder_targets"]:
                self.stdout.write("  placeholder targets: " + ", ".join(row["placeholder_targets"]))
            if row["inactive_deduction_rules"]:
                self.stdout.write(
                    "  inactive deduction rules: " + ", ".join(row["inactive_deduction_rules"])
                )
            for problem in row["activation_problems"]:
                self.stdout.write(f"  - {problem}")
