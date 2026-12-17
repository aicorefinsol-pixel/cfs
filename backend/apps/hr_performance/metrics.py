"""HR_H05, HR_H06 and HR_H07: HR's IAP metrics, measured ONLY from the APPROVED baseline submission.

Safety gate: unless settings.HR_PERFORMANCE_SCORING_ENABLED is True, every metric returns "not
applicable" with a pending marker. That marker makes the KRA engine block finalization (the same
way it treats any pending measurement) and keeps the line out of the points, instead of scoring a
rule the owner has not confirmed. The still-open definitions are listed in the implementation
report (H05 qualifying IAP and minimum attendees, H07 qualified-lead and consent definition, H06
first-three-IAP calibration, the zero-IAP and zero-lead behaviour).

When the flag is on:
- no approved baseline -> N/A (NO_APPROVED_SUBMISSION) with pending = 1 (a month cannot finalize
  on a missing submission; a recommended default pending decision D-09);
- an approved baseline with a SUBMITTED correction waiting -> measured from the baseline, with
  pending = 1 so the month cannot finalize while a correction awaits the Admin;
- a pending, draft or rejected submission is never counted."""

from django.conf import settings

from apps.hr_iap import metrics as _events_metrics
from apps.performance.metrics import EXTRA_MONTH_ONLY_REASON, MetricValue, count, ratio, register

from .models import Revision, RevisionState


def _event_based(ctx) -> bool:
    from apps.hr_iap import services as _iap

    return _iap.event_based_for(ctx.period_start)


HR_METRIC_CODES = ("HR_H05", "HR_H06", "HR_H07")

_MONTH_ONLY = (
    "Measured from HR's approved monthly IAP submission, so it exists only for a whole month."
)
EXTRA_MONTH_ONLY_REASON.update({code: _MONTH_ONLY for code in HR_METRIC_CODES})


def _gated() -> MetricValue:
    return MetricValue(
        actual=None,
        na_reason="HR_RULES_NOT_CONFIRMED",
        detail={"pending": 1, "gated": True},
    )


def _state(ctx):
    """(baseline, correction_waiting). Reads the database; never writes."""
    base = Revision.objects.filter(
        month__employee=ctx.employee,
        month__year=ctx.period_start.year,
        month__month=ctx.period_start.month,
    )
    baseline = base.filter(state=RevisionState.APPROVED).first()
    waiting = base.filter(state=RevisionState.SUBMITTED).exists()
    return baseline, waiting


def _entries(baseline: Revision):
    return list(baseline.entries.filter(removed=False))


def _with_pending(value: MetricValue, waiting: bool, baseline: Revision) -> MetricValue:
    value.detail = {
        **value.detail,
        "revision": baseline.pk,
        "revision_no": baseline.revision_no,
        "pending": 1 if waiting else 0,
        "correction_waiting": waiting,
    }
    return value


def _missing(waiting: bool) -> MetricValue:
    return MetricValue(
        actual=None,
        na_reason="NO_APPROVED_SUBMISSION",
        detail={"pending": 1, "correction_waiting": waiting},
    )


@register("HR_H05", unit="COUNT", label="H05 IAPs led by HR (approved monthly submission)")
def h05_iaps_led(ctx):
    """Number of IAP entries in the month's APPROVED HR submission. Which IAPs qualify (minimum
    attendees, who led) is an open owner decision, so every listed IAP counts for now."""
    if not settings.HR_PERFORMANCE_SCORING_ENABLED:
        return _gated()
    if _event_based(ctx):  # explicit effective-period switch: never mixed with manual values
        return _events_metrics.h05(ctx)
    baseline, waiting = _state(ctx)
    if baseline is None:
        return _missing(waiting)
    return _with_pending(count(len(_entries(baseline))), waiting, baseline)


@register(
    "HR_H06", unit="COUNT", label="H06 Average attendees per IAP (approved monthly submission)"
)
def h06_avg_attendees(ctx):
    """Total attendees / number of IAPs in the APPROVED submission. Not applicable when no IAP was
    held (the zero-IAP rule is an open owner decision)."""
    if not settings.HR_PERFORMANCE_SCORING_ENABLED:
        return _gated()
    if _event_based(ctx):  # explicit effective-period switch: never mixed with manual values
        return _events_metrics.h06(ctx)
    baseline, waiting = _state(ctx)
    if baseline is None:
        return _missing(waiting)
    entries = _entries(baseline)
    value = ratio(
        sum(e.attendees for e in entries),
        len(entries),
        percent=False,
        na_reason="NO_IAP_HELD",
        iap_count=len(entries),
    )
    return _with_pending(value, waiting, baseline)


@register(
    "HR_H07", unit="PERCENT", label="H07 IAP lead-to-appointment rate (approved monthly submission)"
)
def h07_lead_to_appointment(ctx):
    """Appointments / qualified leads x 100 in the APPROVED submission. Not applicable when there
    were no qualified leads (open owner decision); the qualified-lead definition is also open."""
    if not settings.HR_PERFORMANCE_SCORING_ENABLED:
        return _gated()
    if _event_based(ctx):  # explicit effective-period switch: never mixed with manual values
        return _events_metrics.h07(ctx)
    baseline, waiting = _state(ctx)
    if baseline is None:
        return _missing(waiting)
    entries = _entries(baseline)
    value = ratio(
        sum(e.appointments for e in entries),
        sum(e.qualified_leads for e in entries),
        na_reason="NO_QUALIFIED_LEADS",
    )
    return _with_pending(value, waiting, baseline)
