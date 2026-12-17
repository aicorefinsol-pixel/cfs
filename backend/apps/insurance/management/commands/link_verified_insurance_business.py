"""READ ONLY reconciliation of CRM business and the Insurance Client List.

This command used to link verified Insurance business to Insurance clients automatically. That
was removed (owner rule, Dec 2026): a CRM record is linked only through an Insurance work item
decided by an independent reviewer (apps.insurance.work). It now only counts, printing no name,
number or reference:
- verified Insurance business records that are not linked (they wait for identity review);
- existing links with no recorded identity verification (kept unchanged, not treated as
  verified for Digital Marketing holders).
"""

from django.core.management.base import BaseCommand, CommandError

from apps.insurance import business_link
from apps.insurance.models import InsuranceBusinessReceipt


class Command(BaseCommand):
    help = "Read only: count unlinked Insurance business and links nobody verified."

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Refused: records are never linked automatically.",
        )

    def handle(self, *args, **options):
        from apps.crm.models import BusinessTransaction, KpiBucket, TransactionStatus

        if options["apply"]:
            raise CommandError(
                "Automatic linking was removed. Nothing was written. Each link needs an "
                "independent identity verification."
            )
        linked = InsuranceBusinessReceipt.objects.filter(source_transaction__isnull=False).values(
            "source_transaction_id"
        )
        waiting = (
            BusinessTransaction.objects.filter(
                status=TransactionStatus.VERIFIED,
                product_category__kpi_bucket=KpiBucket.INSURANCE,
            )
            .exclude(pk__in=linked)
            .count()
        )
        self.stdout.write(f"Verified Insurance business records not linked: {waiting}")
        self.stdout.write(
            "Existing links without identity verification: "
            f"{business_link.unverified_receipts().count()}"
        )
        self.stdout.write("Read only: nothing was written.")
