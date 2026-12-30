"""Backfill recurring premium instalment schedules for existing insurance policy terms.

Dry run by default. Historical unpaid dues are created as UNVERIFIED, never assumed paid.
Terms are generated from the contractual renewal_date + premium_frequency; a first due date
equal to expiry_date is included, while later recurrence dates at expiry belong to the next term.
Terms with missing or incorrect policy dates are not guessed. Existing paid rows and schedule
history are preserved.
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.insurance import premium_installments
from apps.insurance.models import InsurancePolicy, InsurancePolicyTerm


class Command(BaseCommand):
    help = "Backfill recurring premium instalments (dry run unless --apply)."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Write the instalment schedules.")

    def handle(self, *args, **options):
        apply = options["apply"]
        terms = InsurancePolicyTerm.objects.filter(
            policy__status__in=(InsurancePolicy.Status.ACTIVE, InsurancePolicy.Status.LAPSED)
        ).select_related("policy", "created_by").order_by("policy_id", "sequence")

        eligible = skipped = to_add = 0
        work = []
        for term in terms.iterator():
            expected = premium_installments._expected_rows(term)
            if not expected:
                skipped += 1
                continue
            existing = set(term.premium_installments.values_list("sequence", flat=True))
            missing = [item for item in expected if item["sequence"] not in existing]
            eligible += 1
            to_add += len(missing)
            if missing:
                work.append(term.pk)

        self.stdout.write(f"Eligible policy terms: {eligible}")
        self.stdout.write(f"Terms without a usable recurring schedule: {skipped}")
        self.stdout.write(f"Instalment rows to create: {to_add}")
        if not apply:
            self.stdout.write("Dry run only: nothing written. Re-run with --apply to backfill.")
            return

        from apps.recurring.generator import scheduler_user

        actor = scheduler_user()
        created = 0
        for term_id in work:
            with transaction.atomic():
                term = InsurancePolicyTerm.objects.select_for_update().select_related(
                    "policy", "created_by"
                ).get(pk=term_id)
                before_sequences = set(
                    term.premium_installments.values_list("sequence", flat=True)
                )
                rows = premium_installments.ensure_term_schedule(term, actor=actor)
                created += sum(row.sequence not in before_sequences for row in rows)

        self.stdout.write(self.style.SUCCESS(f"Created {created} instalment row(s)."))
