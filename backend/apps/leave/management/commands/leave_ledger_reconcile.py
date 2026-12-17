"""Leave Phase 3: a READ-ONLY dry-run report of the verified entitlements that would need a ledger
credit. There is no apply mode: posting the historical credits is a separate, separately approved
step. The command only reads (SELECT) and writes nothing."""

from django.core.management.base import BaseCommand

from apps.leave import ledger_services


class Command(BaseCommand):
    help = "Dry run: which verified annual or manual entitlements still need a ledger credit."

    def handle(self, *args, **options):
        out = self.stdout.write
        report = ledger_services.reconciliation_report()
        out("== Leave ledger reconciliation (DRY RUN: nothing is written)")
        totals = report["totals"]
        out(f"  would post a credit for {totals['missing_credit']} current verified entitlement(s)")
        for item in report["would_post"]:
            out(
                f"    entitlement {item['entitlement']}: {item['employee']} {item['leave_type']} "
                f"year {item['year_start']} {item['days']} day(s) from {item['effective_date']} "
                f"(key {item['idempotency_key']})"
            )
        out(f"  already credited: {totals['already_credited']}")
        out(f"  superseded (no credit of their own): {totals['superseded']}")
        out(f"  revoked (no credit): {totals['revoked']}")
        out(f"  monthly, excluded until Phase 6: {totals['excluded_monthly']}")
        out(f"  anomalies: {totals['anomalies']}")
        for item in report["anomalies"]:
            out(f"    entitlement {item['entitlement']}: {item['problem']}")
        out("  No apply mode exists: posting these credits needs its own approval.")
