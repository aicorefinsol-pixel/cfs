"""Event-derived H05-H07 (used by apps.hr_performance.metrics for months at or after the
event-based effective date, and only while HR_PERFORMANCE_SCORING_ENABLED is on)."""

from datetime import timedelta
from decimal import Decimal
from fractions import Fraction

from apps.crm.models import RmAppointment
from apps.performance.metrics import MetricValue, ratio

from . import services
from .models import HrIapEvent, Participant

H07_WINDOW_DAYS = 14  # calendar days after the actual event date (approved HR IAP rule)


def _events(ctx):
    return list(
        HrIapEvent.objects.filter(
            hr_owner=ctx.employee,
            status__in=services.HELD_FAMILY,
            actual_date__gte=ctx.period_start,
            actual_date__lte=ctx.period_end,
        ).order_by("actual_date", "actual_start", "id")
    )


def h05(ctx) -> MetricValue:
    credit, eligible, missing = Decimal("0"), 0, 0
    for event in _events(ctx):
        ok, c, _ = services.h05_facts(event)
        credit += c
        eligible += 1 if ok else 0
        missing += 1 if event.handed_over_at is None else 0
    return MetricValue(
        actual=Fraction(credit),
        detail={
            "credit": str(credit),
            "eligible_events": eligible,
            "events_missing_evidence": missing,
            "source": "hr_iap_events",
        },
    )


def h06(ctx) -> MetricValue:
    events = [e for e in _events(ctx) if e.actual_attendees is not None]
    return ratio(
        sum(e.actual_attendees for e in events),
        len(events),
        percent=False,
        na_reason="NO_IAP_HELD",
        iap_count=len(events),
        source="hr_iap_events",
    )


def h07(ctx) -> MetricValue:
    qualified = list(
        Participant.objects.filter(
            event__in=_events(ctx), row_error="", icp_fit=True, consent=True
        ).select_related("event")
    )
    hits = 0
    for p in qualified:
        if p.lead_id is None:
            continue
        start = p.event.actual_date
        window_end = start + timedelta(days=H07_WINDOW_DAYS)
        booked = RmAppointment.objects.filter(lead_id=p.lead_id).values_list(
            "created_at", flat=True
        )
        from apps.core.timeutils import to_ist

        if any(start <= to_ist(c).date() <= window_end for c in booked):
            hits += 1
    return ratio(hits, len(qualified), na_reason="NO_QUALIFIED_LEADS", source="hr_iap_events")
