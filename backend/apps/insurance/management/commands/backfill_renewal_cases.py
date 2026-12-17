"""Create renewal cases for history that predates renewal management (3 Nov 2026).

Dry run by default (prints what would be created); --apply writes. Additive only: existing
cases, terms, policies and events are never changed or deleted; rerunning is safe (unique term).

1. Completed renewals: every term already renewed (it has a renewal term) and without a case
   gets a closed RENEWED case: due date = its expiry date, renewal term = the next term,
   renewed_on = that term's recorded renewal date. The employee who did it is not recorded in
   the history, so the outcome owner stays empty ("Unassigned" in employee reports).
2. Optional --open-from YYYY-MM-DD: open cases (no task, no notification) for current terms of
   active / lapsed policies expiring from that date that have no case and are beyond the
   scheduler's own catch-up window. A Patch 1 decline is carried over as a DECLINED case.
"""

from datetime import date, timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.insurance import renewal_services as rs
from apps.insurance.models import (
    InsurancePolicy,
    InsurancePolicyTerm,
    RenewalCase,
    RenewalCaseStatus,
)


class Command(BaseCommand):
    help = "Backfill renewal cases for earlier renewals (dry run unless --apply)."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Write the cases.")
        parser.add_argument(
            "--open-from",
            dest="open_from",
            default=None,
            help="Also open cases for current terms expiring from this date.",
        )

    def handle(self, *args, **options):
        from apps.recurring.generator import scheduler_user

        apply = options["apply"]
        open_from = None
        if options["open_from"]:
            try:
                open_from = date.fromisoformat(options["open_from"])
            except ValueError:
                raise CommandError("--open-from must be YYYY-MM-DD") from None
        actor = scheduler_user()
        renewed = (
            InsurancePolicyTerm.objects.filter(
                renewed_into__isnull=False, renewal_case__isnull=True
            )
            .select_related("policy")
            .order_by("renewal_due", "id")
            .distinct()
        )
        current = InsurancePolicy.objects.none()
        if open_from is not None:
            today = timezone.localdate()
            current = InsurancePolicy.objects.filter(
                status__in=(InsurancePolicy.Status.ACTIVE, InsurancePolicy.Status.LAPSED),
                current_term__renewal_due__gte=open_from,
                current_term__renewal_due__lt=today - timedelta(days=rs.CASE_CATCH_UP_DAYS),
                current_term__renewal_case__isnull=True,
            ).order_by("current_term__renewal_due", "id")
        self.stdout.write(f"Renewed terms without a case: {renewed.count()}")
        self.stdout.write(f"Current terms to open (--open-from): {current.count()}")
        if not apply:
            self.stdout.write("Dry run: nothing written. Add --apply to create the cases.")
            return
        made = opened = 0
        for term in list(renewed):
            with transaction.atomic():
                InsurancePolicy.objects.select_for_update(of=("self",)).get(pk=term.policy_id)
                if RenewalCase.objects.filter(term=term).exists():
                    continue
                new = term.renewed_into.order_by("sequence").first()
                renewed_on = new.renewed_on or timezone.localtime(new.created_at).date()
                case = RenewalCase.objects.create(
                    policy_id=term.policy_id,
                    term=term,
                    due_date=term.effective_renewal_date,
                    status=RenewalCaseStatus.RENEWED,
                    renewal_term=new,
                    renewed_on=renewed_on,
                    closed_at=new.created_at,
                    closed_by_id=new.created_by_id,
                )
                rs._event(
                    case,
                    "BACKFILLED",
                    actor,
                    {
                        "status": "RENEWED",
                        "renewal_term_id": new.pk,
                        "renewed_on": renewed_on.isoformat(),
                    },
                )
                made += 1
        for policy_id in list(current.values_list("id", flat=True)):
            with transaction.atomic():
                policy = (
                    InsurancePolicy.objects.select_for_update(of=("self",))
                    .select_related("current_term", "responsible_employee__user")
                    .get(pk=policy_id)
                )
                _, created = rs.open_case(
                    policy, policy.current_term, actor=actor, source="backfill"
                )
                opened += created
        self.stdout.write(
            self.style.SUCCESS(f"Created {made} renewed case(s) and opened {opened} case(s).")
        )
