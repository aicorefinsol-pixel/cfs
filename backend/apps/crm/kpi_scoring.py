"""Read-only KPI scoring status of one RM pipeline item (21 Dec 2026).

Shows the RM, on the pipeline detail page, what the EXISTING RM KPI/KRA configuration does with
the three pipeline activities. It creates, changes and scores nothing and has NO formula of its
own: the earned points are the live KRA preview (performance.kra_preview.month_preview, the same
engine the RM dashboard uses, never the official score).

Mapping, from the audited configuration (performance.metrics.rm, seeded plan RM_KRA):
- Log a Call       -> RM_R08 "Outbound calls": every non-voided lead call and client call activity
                      the RM logged; rows linked as ONE call (crm.CallLink) count once.
- Meeting Follow-up-> RM_R11 "Meetings": only a crm.RmActivity meeting kind, in person or video,
                      logged for a CLIENT, one per client per IST day. Booking, rescheduling and
                      "Meeting held" on the appointment create no activity and earn nothing. A
                      meeting with a LEAD has no KPI rule at all (RmActivity needs a client).
- Product Proposal -> no RM KPI measures proposals; reported as not configured, never as points.
"""

from django.db.models import Q

from apps.core.timeutils import to_ist
from apps.leads.models import LeadCall

from . import perms
from .models import COUNTED_MEETING_MODES, CallLink, RmActivity
from .pipeline import _need_work, _own_opportunity, _party_appointments

CALL_METRIC = "RM_R08"
MEETING_METRIC = "RM_R11"
PROPOSAL_KEYWORDS = ("proposal", "proposed")

COUNTED = "COUNTED"
NOT_COUNTED = "NOT_COUNTED"
NO_KPI_RULE = "NO_KPI_RULE"
NOT_CONFIGURED = "NOT_CONFIGURED"
PLANNED = "PLANNED"


def _kpi_block(preview: dict | None, code: str) -> dict | None:
    if not preview:
        return None
    line = next((r for r in preview.get("lines", []) if r.get("metric_code") == code), None)
    if line is None:
        return None
    return {
        "metric_code": code,
        "kpi": line.get("kpi"),
        "label": line.get("label"),
        "weight": line.get("weight"),
        "unit": line.get("unit"),
        "target": (line.get("target") or {}).get("effective"),
        "actual": line.get("actual"),
        "achievement_pct": line.get("achievement_pct"),
        "score_pct": line.get("score_pct"),
        "points": line.get("points"),
        "status": line.get("status"),
        "status_reason": line.get("status_reason") or line.get("na_reason") or "",
    }


def _plan_has_proposal_kpi(preview: dict | None) -> bool:
    for line in (preview or {}).get("lines", []):
        text = f"{line.get('label') or ''} {line.get('kpi') or ''}".lower()
        if any(word in text for word in PROPOSAL_KEYWORDS):
            return True
    return False


def _call_rows(opp, actor):
    rows = []
    if opp.lead_id:
        for c in LeadCall.objects.filter(lead_id=opp.lead_id).order_by("-logged_at"):
            rows.append(
                {
                    "source": "LEAD_CALL",
                    "id": c.pk,
                    "at": c.called_at,
                    "voided": hasattr(c, "correction"),
                    "mine": c.logged_by_id == actor.pk,
                }
            )
    if opp.client_id:
        acts = RmActivity.objects.filter(
            client_id=opp.client_id, rm_id=opp.rm_id, kind__is_call=True
        ).order_by("-occurred_at")
        for a in acts:
            rows.append(
                {
                    "source": "RM_ACTIVITY",
                    "id": a.pk,
                    "at": a.occurred_at,
                    "voided": hasattr(a, "corrected_by"),
                    "mine": True,
                }
            )
    return rows


def _voided_activity_ids(ids):
    return set(RmActivity.objects.filter(corrects_id__in=ids).values_list("corrects_id", flat=True))


def scoring(actor, opportunity_id, now=None) -> dict:
    from apps.performance import kra_preview

    _need_work(actor)
    opp = _own_opportunity(actor, opportunity_id, lock=False)
    employee = actor.employee
    from django.utils import timezone

    now = now or timezone.now()
    ist = to_ist(now)
    try:
        preview = kra_preview.month_preview(employee, ist.year, ist.month, now=now)
    except Exception:  # the engine must never break the page
        preview = None
    plan = (preview or {}).get("plan")
    plan_ok = bool(plan) and (preview or {}).get("total", {}).get("state") != "NOT_AVAILABLE"

    # --- Log a Call -> R08
    rows = _call_rows(opp, actor)
    act_ids = [r["id"] for r in rows if r["source"] == "RM_ACTIVITY"]
    voided_acts = _voided_activity_ids(act_ids)
    keys = {
        (s, i): k
        for s, i, k in CallLink.objects.filter(
            Q(
                source="LEAD_CALL",
                source_id__in=[r["id"] for r in rows if r["source"] == "LEAD_CALL"],
            )
            | Q(source="RM_ACTIVITY", source_id__in=act_ids)
        ).values_list("source", "source_id", "canonical_key")
    }
    seen_keys = set()
    calls = []
    for r in sorted(rows, key=lambda x: (x["source"], x["id"])):
        key = keys.get((r["source"], r["id"]))
        if r["voided"] or (r["source"] == "RM_ACTIVITY" and r["id"] in voided_acts):
            status, why = NOT_COUNTED, "Voided as a duplicate or corrected; never counted."
        elif not r["mine"]:
            status, why = NOT_COUNTED, "Logged by another employee; it counts for that employee."
        elif key is not None and key in seen_keys:
            status, why = NOT_COUNTED, "Linked to another row as one real call; counted once."
        else:
            status, why = COUNTED, "Counts once towards Outbound calls (R08)."
            if key is not None:
                seen_keys.add(key)
        calls.append({**r, "at": r["at"], "status": status, "reason": why, "metric": CALL_METRIC})
    for c in calls:
        c.pop("voided", None)
        c.pop("mine", None)

    # --- Meeting Follow-up -> R11
    meetings = []
    for a in _party_appointments(opp).order_by("-starts_at", "-id"):
        item = {"id": a.pk, "starts_at": a.starts_at, "status": a.status, "metric": MEETING_METRIC}
        if a.status == "SCHEDULED":
            item.update(score_status=PLANNED, reason="Planned: a booking earns no points.")
        elif a.status in ("NOT_HELD", "CANCELLED"):
            item.update(score_status=NOT_COUNTED, reason="Did not happen: earns no points.")
        elif not opp.client_id:
            item.update(
                score_status=NO_KPI_RULE,
                reason=(
                    "No KPI rule scores a meeting with a lead: Meetings (R11) counts logged "
                    "client meetings only."
                ),
            )
        else:
            day = to_ist(a.starts_at).date()
            match = [
                m
                for m in RmActivity.objects.filter(
                    client_id=opp.client_id,
                    rm_id=opp.rm_id,
                    kind__is_meeting=True,
                    mode__in=COUNTED_MEETING_MODES,
                    corrected_by__isnull=True,
                )
                if to_ist(m.occurred_at).date() == day
            ]
            if match:
                item.update(
                    score_status=COUNTED,
                    activity_id=match[0].pk,
                    reason="A logged in-person/video client meeting exists for this day: "
                    "counts once towards Meetings (R11).",
                )
            else:
                item.update(
                    score_status=NOT_COUNTED,
                    reason=(
                        "'Meeting held' completes the appointment only. No meeting activity is "
                        "logged for this client on this day, so Meetings (R11) is not credited."
                    ),
                )
        meetings.append(item)

    # --- Product Proposal -> not configured
    has_kpi = _plan_has_proposal_kpi(preview)
    proposals = [
        {
            "id": p.pk,
            "product": p.product,
            "response": p.response,
            "score_status": NOT_CONFIGURED,
            "reason": "No RM KPI measures product proposals, so no points are given.",
        }
        for p in opp.proposals.all()
    ]
    return {
        "official": False,
        "note": (preview or {}).get("note", ""),
        "plan": plan,
        "plan_resolved": plan_ok,
        "month": f"{ist.year}-{ist.month:02d}",
        "calls": {"kpi": _kpi_block(preview, CALL_METRIC), "items": calls},
        "meetings": {"kpi": _kpi_block(preview, MEETING_METRIC), "items": meetings},
        "proposals": {
            "kpi": None,
            "configured": has_kpi,
            "reason": (
                "No Product Proposal KPI exists in the RM plan; proposals earn no points."
                if not has_kpi
                else "A proposal-named KPI exists in the plan; it is not scored from this page."
            ),
            "items": proposals,
        },
        "perm": perms.WORK_OWN_ACTIVITIES,
    }
