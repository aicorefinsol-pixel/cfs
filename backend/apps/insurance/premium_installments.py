"""Recurring insurance-premium instalment schedules, payment recording and reminders.

This is deliberately separate from the policy-expiry renewal workflow:
- the term's contractual renewal_date is the first recurring premium due date / recurrence anchor;
- instalments repeat at the selected premium frequency before expiry_date; when the first renewal_date equals expiry_date, that boundary date is included as the current term's renewal premium;
- policy renewal cases and payment instalments share the same contractual due-date anchor, but record different work;
- annual premium is split across the frequencies within each policy year;
- historical dues created for existing records start UNVERIFIED, never assumed paid or unpaid;
- legacy recurring terms without a recorded renewal_date are skipped rather than assigned guessed dates;
- reminders go only to the policy's responsible employee with valid Insurance access.
"""

from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from apps.notifications.models import Notification, NotificationKind

from . import renewal_dates, scope
from .access import has_insurance_access
from .errors import (
    InsuranceAccessDenied,
    InsurancePolicyNotFound,
    InsuranceRecordVersionConflict,
    InsuranceStateConflict,
)
from .models import (
    InsurancePolicy,
    InsurancePolicyEvent,
    InsurancePolicyTerm,
    PremiumInstallment,
    PremiumInstallmentReminder,
)

CENT = Decimal("0.01")
REMINDER_MILESTONES = (30, 15, 7, 1, 0)


def _expected_rows(term: InsurancePolicyTerm) -> list[dict]:
    """Build the recurrence, including expiry only when it is the first due date.

    This captures policies where the contractual Renewal Date is the term's expiry date,
    without adding a 61st payment to a multi-year monthly schedule whose anchor is the start.
    """
    frequency = term.premium_frequency
    if frequency == InsurancePolicyTerm.Frequency.SINGLE:
        due_dates = [term.start_date]
        cycles_per_year = 1
    else:
        months = renewal_dates.cycle_months(frequency)
        # The first recurring premium due date is explicit contract data. Never infer it
        # from start_date or expiry_date for legacy terms where it was not recorded.
        anchor = term.renewal_date
        if months is None or anchor is None:
            return []
        cycles_per_year = 12 // months
        anchor_day = anchor.day
        due_dates = []
        due = anchor
        while due < term.expiry_date:
            due_dates.append(due)
            due = renewal_dates.add_months(due, months, anchor_day)
        # A common one-year policy stores Renewal Date == Expiry Date: that is the
        # current term's renewal premium due. Include it only when it is the first
        # scheduled date; later recurrence hits at expiry belong to the next term.
        if not due_dates and anchor == term.expiry_date:
            due_dates.append(anchor)

    annual = Decimal(term.premium_amount).quantize(CENT, rounding=ROUND_HALF_UP)
    base = (annual / Decimal(cycles_per_year)).quantize(CENT, rounding=ROUND_HALF_UP)
    today = timezone.localdate()
    output = []
    for first in range(0, len(due_dates), cycles_per_year):
        block = due_dates[first : first + cycles_per_year]
        running = Decimal("0.00")
        for offset, due in enumerate(block):
            # Correct the final instalment in each policy year for rounding pennies.
            amount = annual - running if len(block) == cycles_per_year and offset == len(block) - 1 else base
            running += amount
            output.append(
                {
                    "sequence": first + offset + 1,
                    "due_date": due,
                    "amount_due": amount.quantize(CENT),
                    "status": (
                        PremiumInstallment.Status.UNVERIFIED
                        if due < today
                        else PremiumInstallment.Status.PENDING
                    ),
                }
            )
    return output


def ensure_term_schedule(term: InsurancePolicyTerm, *, actor=None) -> list[PremiumInstallment]:
    """Create missing rows or reconcile un-paid rows, preserving paid evidence."""
    term = InsurancePolicyTerm.objects.select_for_update().get(pk=term.pk)
    expected = _expected_rows(term)
    existing = list(term.premium_installments.select_for_update().order_by("sequence"))
    by_sequence = {row.sequence: row for row in existing}
    changed = []
    result = []

    # A schedule cannot silently move an already-paid instalment.
    for values in expected:
        row = by_sequence.get(values["sequence"])
        if row and row.status in (
            PremiumInstallment.Status.PAID,
            PremiumInstallment.Status.UNVERIFIED,
        ) and (
            row.due_date != values["due_date"] or row.amount_due != values["amount_due"]
        ):
            raise InsuranceStateConflict(
                "A premium schedule with paid or unverified historical instalments cannot be "
                "shifted. Verify those payments or contact an Insurance Manager to review the "
                "policy history."
            )

    for values in expected:
        row = by_sequence.get(values["sequence"])
        if row is None:
            row = PremiumInstallment.objects.create(
                term=term,
                created_by=actor or term.created_by,
                **values,
            )
            result.append(row)
            changed.append(
                {
                    "sequence": row.sequence,
                    "due_date": row.due_date.isoformat(),
                    "amount_due": str(row.amount_due),
                    "status": row.status,
                    "change": "created",
                }
            )
            continue

        if row.status == PremiumInstallment.Status.PAID:
            result.append(row)
            continue

        before = {
            "due_date": row.due_date.isoformat(),
            "amount_due": str(row.amount_due),
            "status": row.status,
        }
        new_status = values["status"] if row.status == PremiumInstallment.Status.VOID else row.status
        updates = (
            row.due_date != values["due_date"]
            or row.amount_due != values["amount_due"]
            or row.status != new_status
        )
        if updates:
            row.due_date = values["due_date"]
            row.amount_due = values["amount_due"]
            row.status = new_status
            row.version += 1
            row.schedule_version += 1
            row.save(
                update_fields=[
                    "due_date",
                    "amount_due",
                    "status",
                    "version",
                    "schedule_version",
                    "updated_at",
                ]
            )
            changed.append(
                {
                    "sequence": row.sequence,
                    "old": before,
                    "new": {
                        "due_date": row.due_date.isoformat(),
                        "amount_due": str(row.amount_due),
                        "status": row.status,
                    },
                }
            )
        result.append(row)

    expected_sequences = {item["sequence"] for item in expected}
    for row in existing:
        if row.sequence in expected_sequences or row.status in (
            PremiumInstallment.Status.PAID,
            PremiumInstallment.Status.VOID,
        ):
            continue
        before = {"due_date": row.due_date.isoformat(), "status": row.status}
        row.status = PremiumInstallment.Status.VOID
        row.version += 1
        row.schedule_version += 1
        row.save(update_fields=["status", "version", "schedule_version", "updated_at"])
        changed.append({"sequence": row.sequence, "old": before, "new": {"status": "VOID"}})

    if changed:
        InsurancePolicyEvent.objects.create(
            policy=term.policy,
            term=term,
            event_type="PREMIUM_SCHEDULE_UPDATED",
            actor=actor or term.created_by,
            changes={"frequency": term.premium_frequency, "changes": changed},
        )
    return result


@transaction.atomic
def ensure_current_policy_schedules(*, actor=None) -> dict:
    """Idempotent catch-up for current terms that existed before this feature."""
    if actor is None:
        from apps.recurring.generator import scheduler_user

        actor = scheduler_user()
    term_ids = list(
        InsurancePolicy.objects.filter(
            status__in=(InsurancePolicy.Status.ACTIVE, InsurancePolicy.Status.LAPSED),
            current_term__isnull=False,
        ).values_list("current_term_id", flat=True)
    )
    created = 0
    for term_id in term_ids:
        term = InsurancePolicyTerm.objects.select_related("policy", "created_by").get(pk=term_id)
        existing_sequences = set(
            term.premium_installments.values_list("sequence", flat=True)
        )
        try:
            rows = ensure_term_schedule(term, actor=actor)
        except InsuranceStateConflict:
            # A paid history is authoritative. A changed anchor is left for manual review.
            continue
        created += sum(row.sequence not in existing_sequences for row in rows)
    return {"installments_created": created}


def schedule_for_policy(actor, policy_id: int):
    """Return the current term's schedule, scoped exactly like the policy detail API."""
    if not has_insurance_access(actor):
        raise InsuranceAccessDenied()
    policy = (
        scope.policies(actor)
        .select_related("current_term")
        .filter(pk=policy_id)
        .first()
    )
    if policy is None:
        raise InsurancePolicyNotFound()
    term = policy.current_term
    if term is None:
        return None, []
    rows = term.premium_installments.exclude(status=PremiumInstallment.Status.VOID).order_by(
        "sequence"
    )
    return term, list(rows)


def _paid_date(raw, term) -> date:
    today = timezone.localdate()
    if raw in (None, ""):
        return today
    if isinstance(raw, date):
        value = raw
    else:
        try:
            value = date.fromisoformat(str(raw).strip())
        except ValueError:
            from apps.core.errors import FieldValidationError

            raise FieldValidationError(fields={"paid_on": ["Use the format YYYY-MM-DD."]}) from None
    if value > today:
        from apps.core.errors import FieldValidationError

        raise FieldValidationError(fields={"paid_on": ["Cannot be in the future."]})
    if value < term.start_date:
        from apps.core.errors import FieldValidationError

        raise FieldValidationError(fields={"paid_on": ["Cannot be before the policy term starts."]})
    return value


@transaction.atomic
def mark_installment_paid(
    *,
    actor,
    installment_id: int,
    version: int,
    paid_on=None,
    payment_reference: str = "",
    notes: str = "",
) -> PremiumInstallment:
    if not has_insurance_access(actor):
        raise InsuranceAccessDenied()
    row = (
        PremiumInstallment.objects.select_for_update()
        .select_related("term__policy", "term__policy__client")
        .filter(term__policy_id__in=scope.policies(actor).values("pk"))
        .filter(pk=installment_id)
        .first()
    )
    if row is None:
        raise InsurancePolicyNotFound()
    if row.version != version:
        raise InsuranceRecordVersionConflict()
    if row.status not in (
        PremiumInstallment.Status.PENDING,
        PremiumInstallment.Status.UNVERIFIED,
    ):
        raise InsuranceStateConflict("Only a pending or unverified instalment can be marked paid.")

    from apps.core.errors import FieldValidationError

    reference = (payment_reference or "").strip()
    note = (notes or "").strip()
    if len(reference) > 120:
        raise FieldValidationError(fields={"payment_reference": ["At most 120 characters."]})
    if len(note) > 1000:
        raise FieldValidationError(fields={"notes": ["At most 1000 characters."]})
    if row.status == PremiumInstallment.Status.UNVERIFIED:
        evidence_errors = {}
        if paid_on in (None, ""):
            evidence_errors["paid_on"] = ["Enter the actual historical payment date to verify this instalment."]
        if not reference and not note:
            evidence_errors["payment_reference"] = [
                "Enter a receipt / transaction reference or a verification note for historical payments."
            ]
        if evidence_errors:
            raise FieldValidationError(fields=evidence_errors)

    row.status = PremiumInstallment.Status.PAID
    row.paid_on = _paid_date(paid_on, row.term)
    row.payment_reference = reference
    row.payment_notes = note
    row.paid_by = actor
    row.version += 1
    row.save(
        update_fields=[
            "status",
            "paid_on",
            "payment_reference",
            "payment_notes",
            "paid_by",
            "version",
            "updated_at",
        ]
    )
    InsurancePolicyEvent.objects.create(
        policy=row.term.policy,
        term=row.term,
        event_type="PREMIUM_INSTALLMENT_PAID",
        actor=actor,
        changes={
            "installment_id": row.pk,
            "sequence": row.sequence,
            "due_date": row.due_date.isoformat(),
            "amount": str(row.amount_due),
            "paid_on": row.paid_on.isoformat(),
            "payment_reference": reference,
            "notes": note,
        },
    )
    return row


def _milestone(days: int) -> int | None:
    if days < 0 or days > REMINDER_MILESTONES[0]:
        return None
    reached = [milestone for milestone in REMINDER_MILESTONES if days <= milestone]
    return min(reached) if reached else None


def _notify(recipient, title: str, body: str, dedup_key: str) -> bool:
    _, created = Notification.objects.get_or_create(
        dedup_key=dedup_key[:120],
        defaults={
            "recipient": recipient,
            "kind": NotificationKind.INS_PREM_DUE,
            "title": title[:200],
            "body": body,
        },
    )
    return created


def send_installment_reminders(now=None) -> dict:
    """Send one latest reached milestone for each pending instalment, at most once."""
    now = now or timezone.now()
    today = timezone.localdate(now)
    candidates = PremiumInstallment.objects.filter(
        status=PremiumInstallment.Status.PENDING,
        due_date__gte=today,
        due_date__lte=today + timedelta(days=REMINDER_MILESTONES[0]),
        term__policy__status=InsurancePolicy.Status.ACTIVE,
        term__policy__current_term_id=F("term_id"),
    ).select_related(
        "term__policy__client",
        "term__policy__responsible_employee__user",
    )
    sent = skipped = 0
    for candidate in candidates.iterator():
        with transaction.atomic():
            row = (
                PremiumInstallment.objects.select_for_update(of=("self",))
                .select_related(
                    "term__policy__client",
                    "term__policy__responsible_employee__user",
                )
                .filter(pk=candidate.pk, status=PremiumInstallment.Status.PENDING)
                .first()
            )
            if row is None:
                continue
            days = (row.due_date - today).days
            milestone = _milestone(days)
            if milestone is None or days < 0:
                # Overdue dues stay visible in the schedule; they are not sent a misleading
                # "due today" notification by this pre-due reminder workflow.
                continue
            if PremiumInstallmentReminder.objects.filter(
                installment=row, milestone=milestone, schedule_version=row.schedule_version
            ).exists():
                continue

            employee = row.term.policy.responsible_employee
            user = employee.user if employee and employee.is_active else None
            detail = ""
            outcome = "SENT"
            if user is None or not user.is_active or not has_insurance_access(user):
                outcome = "SKIPPED"
                detail = "No active responsible employee with Insurance access."
                recipient = None
            else:
                recipient = user
                title = f"Premium instalment due in {days} day(s): {row.term.policy.client.name}"
                body = (
                    f"Instalment #{row.sequence} for policy {row.term.policy_number} is due on "
                    f"{row.due_date:%d %b %Y}. Amount: ₹{row.amount_due}. "
                    "Open Insurance > Policies to record the payment."
                )
                sent += _notify(
                    user,
                    title,
                    body,
                    f"ins-premium:{row.pk}:{row.schedule_version}:{milestone}",
                )
            try:
                with transaction.atomic():
                    PremiumInstallmentReminder.objects.create(
                        installment=row,
                        milestone=milestone,
                        schedule_version=row.schedule_version,
                        outcome=outcome,
                        detail=detail,
                        recipient=recipient,
                    )
                skipped += outcome == "SKIPPED"
            except IntegrityError:
                # A concurrent scheduler may have inserted the unique ledger row first.
                continue
    return {"installment_reminders_sent": sent, "installment_reminders_skipped": skipped}
