"""RM policy v3 metrics R01-R16 (approved 18 Oct; D-07..D-15, D-24..D-26).

Each function measures ONE employee's ACTUAL for one month from the operational records; the
plan line holds the target, direction and weight (configuration, never here). Facts:
- money facts use only VERIFIED business transactions (D-26), by transaction_date in the month;
- time semantics (item J): counts of LOGGED work and response/logging delays use the server time
  (R08, R09 and R10: LeadCall.logged_at / RmActivity.logged_at; R12: IapSession.filed_at);
  facts about WHEN a business event happened use the validated event time (R05/R11 meetings:
  RmActivity.occurred_at; R15 compares the event time with the server time). The services bound
  every event time (never in the future; lead calls at most 24 h back, client activities 7 days);
- a lead call voided as a duplicate (leads.LeadCallCorrection, item I) never counts anywhere;
- every metric stores the record ids / keys it counted in its detail (item E for the snapshot
  metrics; Batch 1, 26 Oct, for R01-R04, R08, R09, R11, R12, R15; R05 since its 26 Oct change):
  ids and dates only, sorted, so a finalized month's figures can be traced to their records;
- snapshot metrics are measured as of the cutoff: R06 from activity logged before it, R13 / R16
  from the RM and active status held at it (assignment / activation history; R16 field values
  are the current ones, see r16_completeness);
- "working day" / "working hours" come from the company calendar (D-13: 09:30-18:30).
Interpretations that the policy text leaves open are stated on each metric and in
docs/KRA-RM-METRICS.md (rules of record and open decisions); they are code-level defaults the
owner can ask to change.
"""

import logging
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db.models import Min, Sum

from apps.core.timeutils import IST

from . import MetricValue, amount, count, ratio, register

DIGITAL_SOURCES = ("META_ADS", "GOOGLE_ADS", "WEBSITE")
STALE_DAYS_DEFAULT = 7
RESPONSE_SECONDS_DEFAULT = 2 * 3600
CLIENT_REQUIRED_FIELDS_DEFAULT = (
    "name",
    "mobile",
    "pan",
    "email",
    "city",
    "client_type",
    "kyc_status",
)
# Item C: the only client facts R16 can check. CLIENT_REQUIRED_FIELDS must name a subset of these.
CLIENT_FIELD_KEYS = (
    "name",
    "mobile",
    "pan",
    "email",
    "city",
    "client_type",
    "potential",
    "kyc_status",
)
CONFIG_INVALID = "CONFIG_INVALID"
PERIOD_NOT_STARTED = "PERIOD_NOT_STARTED"

logger = logging.getLogger(__name__)


class ClientFieldsConfigError(ValueError):
    """CLIENT_REQUIRED_FIELDS is malformed (item C). The message names field identifiers only."""


def client_required_fields() -> tuple:
    """The validated CLIENT_REQUIRED_FIELDS (default when the setting is absent). Raises
    ClientFieldsConfigError for a string (it would be split into characters), a non-sequence, an
    empty list, unknown or non-text names, or duplicates - never a silent 0%."""
    raw = getattr(settings, "CLIENT_REQUIRED_FIELDS", None)
    if raw is None:
        return CLIENT_REQUIRED_FIELDS_DEFAULT
    if isinstance(raw, (str, bytes)) or not isinstance(raw, (list, tuple)):
        raise ClientFieldsConfigError(
            "CLIENT_REQUIRED_FIELDS must be a list or tuple of field names, not "
            f"{type(raw).__name__}."
        )
    if not raw:
        raise ClientFieldsConfigError("CLIENT_REQUIRED_FIELDS must name at least one field.")
    unknown = sorted({str(f) for f in raw if not isinstance(f, str) or f not in CLIENT_FIELD_KEYS})
    if unknown:
        raise ClientFieldsConfigError(
            f"CLIENT_REQUIRED_FIELDS has unknown field(s) {unknown}; allowed: "
            f"{list(CLIENT_FIELD_KEYS)}."
        )
    if len(set(raw)) != len(raw):
        raise ClientFieldsConfigError("CLIENT_REQUIRED_FIELDS lists a field more than once.")
    return tuple(raw)


def _valid_calls(qs):
    """Lead calls that count: a call voided as a duplicate (item I) never does."""
    return qs.filter(correction__isnull=True)


def _collapse_calls(items):
    """Cross-source idempotency (Dec 2026). `items` = [(source, id), ...] for one RM's counted
    calls. Rows that share a crm.CallLink.canonical_key are ONE real call; unlinked rows count on
    their own. Returns (unique_count, collapsed) where collapsed lists the [source, id] rows that
    were folded into an earlier row of the same key."""
    from apps.crm.models import CallLink

    if not items:
        return 0, []
    keys = {}
    for source in {src for src, _ in items}:
        ids = [pk for src, pk in items if src == source]
        keys.update(
            {
                (source, sid): key
                for sid, key in CallLink.objects.filter(
                    source=source, source_id__in=ids
                ).values_list("source_id", "canonical_key")
            }
        )
    seen, collapsed = set(), []
    for src, pk in sorted(items):
        key = keys.get((src, pk))
        if key is None:
            continue
        if key in seen:
            collapsed.append([src, pk])
        seen.add(key)
    return len(items) - len(collapsed), collapsed


def _sourcing_call_rows(ctx, window="created_at"):
    """RM-originated sourcing calls (controlled integration, Dec 2026): a SourcingContact in CALL
    mode, called by this RM, on an RM-first / RM-raised request. WhatsApp, email and meetings are
    not calls. No duration is recorded or assumed."""
    from apps.sourcing.models import ContactMode, SourcingContact

    return SourcingContact.objects.filter(
        caller=ctx.employee,
        mode=ContactMode.CALL,
        prospect__workflow="RM_FIRST",
        **{f"{window}__gte": ctx.start, f"{window}__lt": ctx.end},
    )


def _ist_date(value):
    return value.astimezone(IST).date()


def _verified_bookings(ctx):
    """The RM's valid bookings of the period: transactions currently VERIFIED (a reversal moves a
    transaction to REVERSED, so it is excluded; SUBMITTED and REJECTED were never bookings),
    owned by the RM (`rm` = the client's RM when submitted) and dated in the period (inclusive
    dates). The single rule of record for R01-R04 and R05."""
    from apps.crm.models import BusinessTransaction, TransactionStatus

    return BusinessTransaction.objects.filter(
        rm=ctx.employee,
        status=TransactionStatus.VERIFIED,
        transaction_date__gte=ctx.period_start,
        transaction_date__lte=ctx.period_end,
    )


def _verified(ctx, bucket):
    return _verified_bookings(ctx).filter(product_category__kpi_bucket=bucket)


def _money(ctx, bucket, field="amount"):
    """R01-R04 actual = VERIFIED business of the period, from two non-overlapping sources:

    1. CFS Lead business verified by Operations / Loan / Insurance (apps.sourcing.rm_attribution):
       the verified amount of the lead, credited once to the client's RM and to the original
       creator (see that module);
    2. direct CRM business transactions (VERIFIED, not linked to any CFS Lead), exactly the former
       rule, so records that never went through a lead keep counting and history is unchanged.

    A CRM transaction that belongs to a lead is counted only through the lead (never twice)."""
    from apps.sourcing import rm_attribution

    linked = rm_attribution.lead_linked_transaction_ids()
    qs = _verified(ctx, bucket)
    if linked:
        qs = qs.exclude(pk__in=linked)
    direct_total = qs.aggregate(total=Sum(field))["total"] or 0
    ids = sorted(qs.order_by().values_list("id", flat=True))
    leads = rm_attribution.rm_lead_business(ctx.employee, bucket, ctx.period_start, ctx.period_end)
    lead_total = sum((r["amount"] for r in leads), Decimal("0"))
    lead_ids = sorted(r["prospect_id"] for r in leads)
    return amount(
        Decimal(direct_total) + lead_total,
        transactions=len(ids) + len(leads),
        basis=field,
        transaction_ids=ids,
        source="CFS_LEAD_VERIFIED + DIRECT_CRM",
        lead_ids=lead_ids,
        lead_total=str(lead_total),
        direct_total=str(direct_total),
        attribution={str(r["prospect_id"]): r["attribution"] for r in leads},
    )


@register("RM_R01", unit="INR", label="R01 SIP booked (new monthly SIP instalments, verified)")
def r01_sip(ctx):
    """Sum of the RM's VERIFIED SIP transactions (monthly instalment) dated in the period."""
    return _money(ctx, "SIP")


@register("RM_R02", unit="INR", label="R02 Lumpsum booked (MF / PMS / AIF credited, verified)")
def r02_lumpsum(ctx):
    """Sum of the RM's VERIFIED lumpsum transactions (MF / PMS / AIF) dated in the period."""
    return _money(ctx, "LUMPSUM")


@register(
    "RM_R03", unit="INR", label="R03 Insurance premium of issued policies (annualized, verified)"
)
def r03_insurance(ctx):
    """Sum of the annualised premium of the RM's VERIFIED insurance transactions dated in the
    period."""
    return _money(ctx, "INSURANCE", field="annualized_amount")


@register("RM_R04", unit="INR", label="R04 Loan disbursed (verified)")
def r04_loan(ctx):
    """Sum of the RM's VERIFIED loan disbursements dated in the period."""
    return _money(ctx, "LOAN")


def _meetings(ctx):
    """Counted meetings: meeting kinds in person or by video, not corrected, at most ONE per
    client per IST day (R11)."""
    from apps.crm.models import COUNTED_MEETING_MODES, RmActivity

    rows = RmActivity.objects.filter(
        rm=ctx.employee,
        kind__is_meeting=True,
        mode__in=COUNTED_MEETING_MODES,
        occurred_at__gte=ctx.start,
        occurred_at__lt=ctx.end,
        corrected_by__isnull=True,
    ).values_list("client_id", "occurred_at")
    return {(client_id, _ist_date(at)) for client_id, at in rows}


R05_CLOSURE_RULE = (
    "Closure = a distinct (client, product category) pair with at least one VERIFIED, "
    "non-reversed transaction of this RM dated in the period; a WON opportunity alone is not "
    "a closure."
)


def _r05_closures(ctx):
    """Closures for R05: one per distinct (client, product category), grouped in the database.
    Each closure lists every qualifying transaction id (ascending) as its evidence; the pair
    still counts once. Explicit GROUP BY / ORDER BY on the pair only, so the model's default
    ordering can never widen the grouping (the R14 defect of 24 Oct)."""
    from django.contrib.postgres.aggregates import ArrayAgg

    rows = (
        _verified_bookings(ctx)
        .values("client_id", "product_category_id")
        .annotate(transaction_ids=ArrayAgg("id", order_by="id"))
        .order_by("client_id", "product_category_id")
    )
    return [
        {
            "client_id": row["client_id"],
            "product_category_id": row["product_category_id"],
            "transaction_ids": list(row["transaction_ids"]),
        }
        for row in rows
    ]


@register("RM_R05", unit="PERCENT", label="R05 Meeting-to-closure (verified closures / meetings)")
def r05_meeting_to_closure(ctx):
    """Closures in the month / counted meetings in the month x 100 (policy v3: "Closures ÷
    meetings held"), user-selected closure definition of 26 Oct 2026 (M-11): see
    R05_CLOSURE_RULE. A WON opportunity, a lead opportunity or unverified business is not a
    closure by itself; a prospect's win counts through the converted client's verified booking.
    Not capped: above 100 % is a valid actual (the benchmark limits the credit). Zero counted
    meetings scores 0 (approved D-08 exception), not N/A. Meetings are `_meetings` (R11).

    Evidence (policy s11): the counted closures with their transaction ids, and the counted
    meeting keys [client id, IST date], both in ascending order; ids and dates only."""
    closures = _r05_closures(ctx)
    meetings = sorted([client_id, day.isoformat()] for client_id, day in _meetings(ctx))
    return ratio(
        len(closures),
        len(meetings),
        zero_when_empty=True,
        na_reason="NO_MEETINGS",
        closure_rule=R05_CLOSURE_RULE,
        closures=closures,
        meetings=meetings,
    )


@register(
    "RM_R06",
    unit="PERCENT",
    label="R06 Stale pipeline (open opportunities without follow-up > 7 days)",
)
def r06_stale_pipeline(ctx):
    """Snapshot at the cutoff: open opportunities (opened before the cutoff) whose last follow-up
    (linked client activity, or a call on the linked lead, else opening) is older than
    CRM_STALE_DAYS (policy 7). LOWER is better (plan line direction). No open opportunity: N/A.

    Batch 1 (26 Oct): the last follow-up is what was known AT THE CUTOFF - the latest linked
    activity logged (server time) before it, see _linked_followups_before. The opportunity's
    `last_activity_at` is a display field that later activity overwrites, so a recalculation after
    the month end no longer hides that month's stale opportunities."""
    from apps.crm.models import Opportunity
    from apps.leads.models import LeadCall

    stale_days = int(getattr(settings, "CRM_STALE_DAYS", STALE_DAYS_DEFAULT))
    limit = ctx.cutoff - timedelta(days=stale_days)
    from django.db.models import Q

    open_opps = list(
        Opportunity.objects.filter(
            Q(closed_at__isnull=True) | Q(closed_at__gte=ctx.cutoff),
            rm=ctx.employee,
            opened_at__lt=ctx.cutoff,
        )
    )
    # Dec 2026 lifecycle: a lead item waiting for a Not Interested decision is NOT active pipeline.
    # It has no closed_at, so its state AT THE CUTOFF is read from the append-only stage history
    # (latest change before the cutoff). A rejected request puts it back (latest = OPEN) and it
    # is measured again; converted / not-interested / won / lost items carry closed_at already.
    from apps.crm.models import OpportunityStage, OpportunityStageChange

    latest_stage: dict[int, str] = {}
    for opp_id, new_stage in (
        OpportunityStageChange.objects.filter(
            opportunity_id__in=[o.pk for o in open_opps], created_at__lt=ctx.cutoff
        )
        .order_by("created_at", "id")
        .values_list("opportunity_id", "new_stage")
    ):
        latest_stage[opp_id] = new_stage
    pending_ids = sorted(
        pk for pk, st in latest_stage.items() if st == OpportunityStage.NOT_INTERESTED_PENDING
    )
    open_opps = [o for o in open_opps if o.pk not in set(pending_ids)]
    linked = _linked_followups_before([o.pk for o in open_opps], ctx.cutoff)
    stale_ids = []
    for opp in open_opps:
        last = max(t for t in (opp.opened_at, linked.get(opp.pk)) if t)
        if opp.lead_id:
            call = (
                _valid_calls(LeadCall.objects.filter(lead_id=opp.lead_id, logged_at__lt=ctx.cutoff))
                .order_by("-logged_at")
                .values_list("logged_at", flat=True)
                .first()
            )
            if call and call > last:
                last = call
        if last < limit:
            stale_ids.append(opp.pk)
    return ratio(
        len(stale_ids),
        len(open_opps),
        na_reason="NO_OPEN_OPPORTUNITIES",
        stale_days=stale_days,
        open_opportunity_ids=sorted(o.pk for o in open_opps),
        stale_opportunity_ids=sorted(stale_ids),
        pending_closure_excluded_ids=pending_ids,
    )


def _linked_followups_before(opportunity_ids, cutoff):
    """{opportunity id: latest server `logged_at` of a client activity linked to it and logged
    before the cutoff}. Correction timing: an activity corrected by a correction logged before the
    cutoff was already superseded at the cutoff, so it does not count (the correction is its own
    row, counted if it is linked); a correction logged later cannot change what was known at the
    cutoff, so the original still counts."""
    from django.db.models import Max

    from apps.crm.models import RmActivity

    if not opportunity_ids:
        return {}
    rows = (
        RmActivity.objects.filter(opportunity_id__in=opportunity_ids, logged_at__lt=cutoff)
        .exclude(corrected_by__logged_at__lt=cutoff)
        .order_by()
        .values("opportunity_id")
        .annotate(last=Max("logged_at"))
    )
    return {row["opportunity_id"]: row["last"] for row in rows}


@register(
    "RM_R07",
    unit="COUNT",
    label="R07 New clients onboarded (KYC complete + first verified booking)",
)
def r07_new_clients(ctx):
    """A client counts ONCE, for its RM, in the month of its FIRST genuine verified business,
    provided KYC is COMPLETED by the end of that month.

    Routes to the RM (a client is counted once however many routes lead to it):
      CONVERSION    - the client was converted from a lead by this RM (ClientConversion);
      SOURCING_NEW  - the client was created from verified company-sourced business
                      (ClientEvent `client.created_from_sourcing`) and this RM was its first owner.
    A sourced request that merely LINKS an already-existing client (SourcedProspect.existing_client,
    or crm_client set by `client.business_linked`) is NOT a route: linking a lead or opening an
    opportunity never turns an existing client into a new one (Dec 2026 correction).
    First genuine verified business = the earliest of (a) a VERIFIED BusinessTransaction and
    (b) a live (not voided) SourcingEvidence that has NO linked transaction (an evidence row that
    has one is already represented by that transaction - never counted twice). A reversed
    transaction, a voided evidence row, a submitted/rejected transaction is not business.
    Existing clients with earlier business, repeat business, and Loan / Insurance client entities
    (they are not CRM clients) never count."""
    from apps.clients.models import Client, ClientAssignment, ClientEvent, KycStatus
    from apps.crm.models import BusinessTransaction, TransactionStatus
    from apps.sourcing.models import SourcingEvidence

    routes: dict[int, set] = {}
    for pk in Client.objects.filter(conversion__assigned_rm_at_conversion=ctx.employee).values_list(
        "pk", flat=True
    ):
        routes.setdefault(pk, set()).add("CONVERSION")
    created = set(
        ClientEvent.objects.filter(action="client.created_from_sourcing").values_list(
            "client_id", flat=True
        )
    )
    if created:
        first_owner = {}
        for client_id, rm_id in (
            ClientAssignment.objects.filter(client_id__in=created)
            .order_by("id")
            .values_list("client_id", "rm_id")
        ):
            first_owner.setdefault(client_id, rm_id)
        for client_id, rm_id in first_owner.items():
            if rm_id == ctx.employee.pk:
                routes.setdefault(client_id, set()).add("SOURCING_NEW")
    if not routes:
        return count(0, client_ids=[], first_verified={}, routes={})
    ids = list(routes)
    first: dict[int, object] = {}
    for cid, day in (
        BusinessTransaction.objects.filter(client_id__in=ids, status=TransactionStatus.VERIFIED)
        .order_by()
        .values("client_id")
        .annotate(d=Min("transaction_date"))
        .values_list("client_id", "d")
    ):
        first[cid] = day
    ev = (
        SourcingEvidence.objects.filter(voided_at__isnull=True, transaction__isnull=True)
        .filter(prospect__crm_client_id__in=ids)
        .order_by()
        .values("prospect__crm_client_id")
        .annotate(d=Min("event_date"))
        .values_list("prospect__crm_client_id", "d")
    )
    for cid, day in ev:
        if cid not in first or day < first[cid]:
            first[cid] = day
    eligible = []
    kyc = dict(
        Client.objects.filter(
            pk__in=ids, kyc_status=KycStatus.COMPLETED, kyc_completed_on__lte=ctx.period_end
        ).values_list("pk", "kyc_completed_on")
    )
    for cid, day in first.items():
        if cid in kyc and ctx.period_start <= day <= ctx.period_end:
            eligible.append(cid)
    eligible.sort()
    return count(
        len(eligible),
        client_ids=eligible,
        first_verified={str(c): first[c].isoformat() for c in eligible},
        routes={str(c): sorted(routes[c]) for c in eligible},
    )


def _q_verified(TransactionStatus):
    from django.db.models import Q

    return Q(transactions__status=TransactionStatus.VERIFIED)


def _working_days(ctx, until=None):
    from apps.calendars.services import working_days

    last = min(ctx.period_end, until) if until else ctx.period_end
    return working_days(ctx.period_start, last)


@register("RM_R08", unit="COUNT", label="R08 Outbound calls (lead calls + client calls)")
def r08_calls(ctx):
    """All lead calls and client call activities the RM logged in the month (target per working
    day on the plan line). The policy's '< 10 s calls do not count' cannot be applied: no call
    duration is recorded (no dialer integration) - stated, never assumed."""
    from apps.crm.models import RmActivity
    from apps.leads.models import LeadCall

    lead_call_ids = (
        sorted(
            _valid_calls(
                LeadCall.objects.filter(
                    logged_by=ctx.employee.user, logged_at__gte=ctx.start, logged_at__lt=ctx.end
                )
            )
            .order_by()
            .values_list("id", flat=True)
        )
        if ctx.employee.user_id
        else []
    )
    client_call_ids = sorted(
        RmActivity.objects.filter(
            rm=ctx.employee,
            kind__is_call=True,
            logged_at__gte=ctx.start,
            logged_at__lt=ctx.end,
            corrected_by__isnull=True,
        )
        .order_by()
        .values_list("id", flat=True)
    )
    sourcing_ids = sorted(_sourcing_call_rows(ctx).order_by().values_list("id", flat=True))
    items = (
        [("LEAD_CALL", i) for i in lead_call_ids]
        + [("RM_ACTIVITY", i) for i in client_call_ids]
        + [("SOURCING_CONTACT", i) for i in sourcing_ids]
    )
    unique, collapsed = _collapse_calls(items)
    return count(
        unique,
        lead_calls=len(lead_call_ids),
        client_calls=len(client_call_ids),
        sourcing_calls=len(sourcing_ids),
        duplicates_collapsed=collapsed,
        duration_rule="not applied: no call duration data",
        # Evidence (Batch 1): typed ids, ascending (leads.LeadCall / crm.RmActivity / sourcing
        # contact).
        lead_call_ids=lead_call_ids,
        client_activity_ids=client_call_ids,
        sourcing_contact_ids=sourcing_ids,
    )


@register(
    "RM_R09",
    unit="PERCENT",
    label="R09 Daily follow-up on digital leads (lead-days with a call / lead-days due)",
)
def r09_daily_followup(ctx):
    """Lead-days due: each working day (up to the cutoff) on which a DIGITAL-source lead was
    assigned to this RM for the whole day, the lead was not converted or closed (do-not-contact is
    only ever set by an approved closure, M-29, so the closure event covers it) and had no pending
    denial closure request with evidence (D-12: not due from the request date; due again from a
    rejection date). Covered: a call logged (server time) by this RM on that lead that IST day."""
    from apps.leads.models import LeadAssignment, LeadCall, LeadClosureRequest

    if not ctx.employee.user_id:
        return MetricValue(actual=None, na_reason="NO_LOGIN")
    if ctx.cutoff < ctx.start:  # item K: a month that has not started has nothing due yet
        return MetricValue(actual=None, na_reason=PERIOD_NOT_STARTED)
    days = _working_days(ctx, until=_ist_date(ctx.cutoff))
    assignments = list(
        LeadAssignment.objects.filter(
            rm=ctx.employee,
            lead__original_source__source_code__in=DIGITAL_SOURCES,
            assigned_at__lt=ctx.end,
        )
        .exclude(ended_at__lt=ctx.start)
        .select_related("lead")
    )
    lead_ids = {a.lead_id for a in assignments}
    calls = {
        (lead_id, _ist_date(at))
        for lead_id, at in _valid_calls(
            LeadCall.objects.filter(
                lead_id__in=lead_ids,
                logged_by=ctx.employee.user,
                logged_at__gte=ctx.start,
                logged_at__lt=ctx.end,
            )
        ).values_list("lead_id", "logged_at")
    }
    pauses = {}  # lead -> [(first paused day, first due-again day or None)]
    for req in LeadClosureRequest.objects.filter(lead_id__in=lead_ids).exclude(evidence_ref=""):
        resume = _ist_date(req.decided_at) if req.status == "REJECTED" and req.decided_at else None
        pauses.setdefault(req.lead_id, []).append((_ist_date(req.requested_at), resume))
    terminal = _terminal_days(lead_ids)
    due = covered = 0
    due_keys, covered_keys = [], []
    for a in assignments:
        start_day = _ist_date(a.assigned_at)
        end_day = _ist_date(a.ended_at) if a.ended_at else None
        stop_day = terminal.get(a.lead_id)
        for day in days:
            if day <= start_day or (end_day is not None and day >= end_day):
                continue  # only whole days under this assignment
            if stop_day is not None and day >= stop_day:
                continue  # converted / closed (do-not-contact) from that day
            if any(
                first <= day and (resume is None or day < resume)
                for first, resume in pauses.get(a.lead_id, [])
            ):
                continue  # denial evidence submitted, not (yet) rejected (D-12)
            due += 1
            due_keys.append([a.lead_id, day.isoformat()])
            if (a.lead_id, day) in calls:
                covered += 1
                covered_keys.append([a.lead_id, day.isoformat()])
    # Evidence (Batch 1): [lead id, IST date] of every lead-day due and covered, ascending.
    return ratio(
        covered,
        due,
        na_reason="NO_DIGITAL_LEAD_DAYS_DUE",
        lead_days_due=due,
        due_lead_days=sorted(due_keys),
        covered_lead_days=sorted(covered_keys),
    )


def _terminal_days(lead_ids):
    from apps.leads import actions
    from apps.leads.models import LeadEvent

    days = {}
    for lead_id, at in (
        LeadEvent.objects.filter(
            lead_id__in=lead_ids, action__in=(actions.EV_CLOSURE_APPROVED, actions.EV_CONVERTED)
        )
        .order_by("created_at")
        .values_list("lead_id", "created_at")
    ):
        days.setdefault(lead_id, _ist_date(at))
    return days


def r10_outcome(assignment, limit_seconds: int, as_of):
    """Item B (approved 23 Oct): the outcome of ONE assignment's first-response window, judged
    only from that assignment's own calls (a call by anyone else, or under another assignment,
    never counts) using server time. deadline = assigned_at + limit in WORKING time (company
    calendar). Deterministic: the outcome depends only on stored facts up to the deadline, so it
    never changes once the window is over, whenever it is recalculated.
      ON_TIME  - the first valid call was logged by the deadline;
      MISSED   - the deadline passed with no call by then (a late call is still a miss), also when
                 the lead was reassigned or closed AFTER the deadline (that miss was already due);
      RELEASED - the assignment ended BEFORE its deadline with no call: the RM no longer controlled
                 the response, so it is not judged for them. Only a REASSIGNMENT ends an
                 assignment (leads.services.assign_lead). Converting or closing the lead does not:
                 a lead converted / closed before its deadline with no call logged is MISSED
                 (deep audit 24 Oct: documented as a business decision, not changed here);
      PENDING  - the window is still open at `as_of` with no call yet."""
    from apps.calendars.services import add_working_seconds
    from apps.leads.models import LeadCall

    deadline = add_working_seconds(assignment.assigned_at, limit_seconds)
    first = (
        _valid_calls(LeadCall.objects.filter(assignment=assignment, logged_at__lte=as_of))
        .order_by("logged_at")
        .values_list("logged_at", flat=True)
        .first()
    )
    if first is not None and first <= deadline:
        return "ON_TIME", deadline
    if (
        assignment.ended_at is not None
        and assignment.ended_at < deadline
        and (first is None or first > assignment.ended_at)
    ):
        return "RELEASED", deadline
    if as_of < deadline:
        return "PENDING", deadline
    return "MISSED", deadline


def _rm_intake_assignment_ids(assignment_ids) -> set[int]:
    """RM Add Client: which of these assignments are the self-assignment of a VALID internal
    entry - an RM adding their own client, so there is no lead response to measure. All of:
      Q1 the lead's original source is RM_INTERNAL_ENTRY;
      Q2 an intake record names this lead and this assignment;
      Q3 the intake RM is the assignment's RM, and the intake actor is that RM's own user and
         the assigner;
      Q4 the intake client's conversion is of this lead, by the same RM and the same user;
      Q5 it is the lead's only assignment;
    and the database's own proof (clients 0009) shows the lead, its source, this assignment and
    the conversion were all written in the intake's transaction. Anything less is judged like any
    other assignment. Stored facts only (no time window, nothing from the current user), so a
    recalculation gives the same answer."""
    if not assignment_ids:
        return set()
    from django.db.models import Count, F

    from apps.clients.models import ClientIntake, ClientIntakeProof
    from apps.leads.models import LeadAssignment, LeadSource

    rows = list(
        ClientIntake.objects.filter(
            assignment_id__in=assignment_ids,
            lead__original_source__source_code=LeadSource.RM_INTERNAL_ENTRY,
            assignment__lead_id=F("lead_id"),
            rm_id=F("assignment__rm_id"),
            actor_id=F("assignment__assigned_by_id"),
            rm__user_id=F("actor_id"),
            client__conversion__lead_id=F("lead_id"),
            client__conversion__assigned_rm_at_conversion_id=F("rm_id"),
            client__conversion__converted_by_id=F("actor_id"),
        ).values_list(
            "assignment_id",
            "lead_id",
            "txid",
            "lead__original_source__pk",
            "client__conversion__pk",
        )
    )
    if not rows:
        return set()
    lead_ids = [row[1] for row in rows]
    sole = set(
        LeadAssignment.objects.filter(lead_id__in=lead_ids)
        .order_by()
        .values("lead_id")
        .annotate(n=Count("pk"))
        .filter(n=1)
        .values_list("lead_id", flat=True)
    )
    proofs = set(
        ClientIntakeProof.objects.filter(lead_id__in=lead_ids).values_list(
            "lead_id", "step", "row_id", "txid"
        )
    )
    return {
        assignment_id
        for assignment_id, lead_id, txid, source_id, conversion_id in rows
        if lead_id in sole
        and {
            (lead_id, "LEAD", lead_id, txid),
            (lead_id, "SOURCE", source_id, txid),
            (lead_id, "ASSIGNMENT", assignment_id, txid),
            (lead_id, "CONVERSION", conversion_id, txid),
        }
        <= proofs
    }


@register("RM_R10", unit="PERCENT", label="R10 Lead response within 2 working hours of assignment")
def r10_response(ctx):
    """Assignments made to this RM in the month (the month of assignment owns the result, even
    when the window ends in the next month); responded = ON_TIME / (ON_TIME + MISSED) per
    r10_outcome. A window still open when the metric is evaluated is PENDING: reported in the
    detail, never counted either way, and it blocks finalization of the month until judged
    (kra_engine.finalization_blockers). RELEASED assignments are listed, never counted.
    The self-assignment of a valid RM Add Client entry (_rm_intake_assignment_ids) is in no
    bucket; its id is listed under excluded_rm_intake_assignment_ids, present only when there is
    one. Every other assignment is judged exactly as before."""
    from apps.leads.models import LeadAssignment

    limit = int(getattr(settings, "RM_RESPONSE_SECONDS", RESPONSE_SECONDS_DEFAULT))
    as_of = ctx.evaluated_at
    counts = {"ON_TIME": [], "MISSED": [], "RELEASED": [], "PENDING": []}
    assignments = list(
        LeadAssignment.objects.filter(
            rm=ctx.employee, assigned_at__gte=ctx.start, assigned_at__lt=ctx.end
        ).order_by("assigned_at", "pk")
    )
    excluded = _rm_intake_assignment_ids([a.pk for a in assignments])
    for a in assignments:
        if a.pk in excluded:
            continue
        outcome, _ = r10_outcome(a, limit, as_of)
        counts[outcome].append(a.pk)
    responded, missed = len(counts["ON_TIME"]), len(counts["MISSED"])
    return ratio(
        responded,
        responded + missed,
        na_reason="NO_ASSIGNMENTS",
        pending=len(counts["PENDING"]),
        released=len(counts["RELEASED"]),
        limit_seconds=limit,
        on_time_assignment_ids=counts["ON_TIME"],
        missed_assignment_ids=counts["MISSED"],
        pending_assignment_ids=counts["PENDING"],
        released_assignment_ids=counts["RELEASED"],
        **({"excluded_rm_intake_assignment_ids": sorted(excluded)} if excluded else {}),
    )


@register("RM_R11", unit="COUNT", label="R11 Meetings (in person / video, one per client per day)")
def r11_meetings(ctx):
    """Meetings held in the period (event time): in person or by video, not corrected, at most one
    per client per IST day. Evidence (Batch 1): the counted [client id, IST date] keys, ascending
    (the same keys as the R05 denominator)."""
    meetings = sorted([client_id, day.isoformat()] for client_id, day in _meetings(ctx))
    return count(len(meetings), meetings=meetings)


@register(
    "RM_R12", unit="COUNT", label="R12 IAPs executed (min attendees, evidence filed within 48 h)"
)
def r12_iaps(ctx):
    """IAP sessions held in the period with at least the minimum attendees and their attendance
    and lead list filed within the filing window (and by the cutoff)."""
    from apps.crm.models import IapSession
    from apps.crm.services import iap_min_attendees, iap_r12_mode, iap_session_counts

    sessions = list(
        IapSession.objects.filter(
            engagement__rm=ctx.employee, held_on__gte=ctx.period_start, held_on__lte=ctx.period_end
        )
    )
    filed = [s for s in sessions if s.filed_at <= ctx.cutoff]
    counted = [s for s in filed if iap_session_counts(s, cutoff=ctx.cutoff)]
    # P1 (27 Oct 2026): read-only shadow comparison during the interim period - what R12 would
    # be under VERIFIED_ONLY. Evidence only; it never changes the actual.
    shadow = [s for s in filed if iap_session_counts(s, cutoff=ctx.cutoff, mode="VERIFIED_ONLY")]
    # Evidence (Batch 1): every session held in the period and the ones counted, ids ascending.
    # Only filed sessions exist here: a scheduled IAP is a separate record and never counts.
    return count(
        len(counted),
        sessions=len(sessions),
        min_attendees=iap_min_attendees(),
        session_ids=sorted(s.pk for s in sessions),
        counted_session_ids=sorted(s.pk for s in counted),
        counting_mode=iap_r12_mode(),
        shadow_verified_only={"count": len(shadow), "session_ids": sorted(s.pk for s in shadow)},
    )


@register(
    "RM_R13", unit="PERCENT", label="R13 Portfolio-review coverage (approved reviews / reviews due)"
)
def r13_review_coverage(ctx):
    """Due this month (D-24): the RM's active clients whose review fell due (3 months after the
    last APPROVED review, or after onboarding) on or before the month end. Completed: an
    APPROVED review dated in the month (also when the approval itself came after the cutoff,
    so approval lag never counts against the RM). No client due: N/A.

    Batch 1 (26 Oct): "the RM's active clients" are those the RM held, and that were active, AT
    THE CUTOFF (_clients_held_at: assignment and activation history), not the current owner or
    status - a reassignment or deactivation after the month no longer moves the month."""
    from apps.clients.models import Client, ReviewStatus
    from apps.clients.portfolio import review_due_date

    due_ids, done_ids = [], []
    held = _clients_held_at(ctx.employee, ctx.cutoff)
    for client in Client.objects.filter(pk__in=held, onboarded_at__lt=ctx.end).order_by("pk"):
        approved = list(
            client.reviews.filter(status=ReviewStatus.APPROVED)
            .order_by("review_date")
            .values_list("review_date", flat=True)
        )
        before = [d for d in approved if d < ctx.period_start]
        due_on = review_due_date(client, before[-1] if before else None)
        if due_on > ctx.period_end:
            continue
        due_ids.append(client.pk)
        if any(ctx.period_start <= d <= ctx.period_end for d in approved):
            done_ids.append(client.pk)
    return ratio(
        len(done_ids),
        len(due_ids),
        na_reason="NO_REVIEWS_DUE",
        due_client_ids=due_ids,
        reviewed_client_ids=done_ids,
        attribution=ATTRIBUTION_AT_CUTOFF,
    )


ATTRIBUTION_AT_CUTOFF = "RM and active status as of the cutoff (assignment / activation history)"
CLIENT_DEACTIVATED, CLIENT_REACTIVATED = "client.deactivated", "client.reactivated"


def _clients_held_at(employee, at):
    """Ids of the clients `employee` held, and that were active, at the moment `at` (the
    metric's cutoff, exclusive), from the existing history - no schema change:
    - ownership: clients.ClientAssignment (written at conversion and on every reassignment;
      assigned_at < at and not ended before at). A client with NO assignment rows (created
      outside the conversion service) falls back to its current owner;
    - active status: the latest clients.ClientEvent `client.deactivated` / `client.reactivated`
      before `at`. With none before `at`, the client was in the state its first later event
      changed (active before a later deactivation); with no such events at all, its current
      `is_active`."""
    from apps.clients.models import Client, ClientAssignment, ClientEvent

    held = set(
        ClientAssignment.objects.filter(rm=employee, assigned_at__lt=at)
        .exclude(ended_at__lt=at)
        .values_list("client_id", flat=True)
    )
    held |= set(
        Client.objects.filter(assigned_rm=employee, assignments__isnull=True).values_list(
            "pk", flat=True
        )
    )
    if not held:
        return set()
    before, after = {}, {}
    for client_id, action, created in (
        ClientEvent.objects.filter(
            client_id__in=held, action__in=(CLIENT_DEACTIVATED, CLIENT_REACTIVATED)
        )
        .order_by("created_at", "id")
        .values_list("client_id", "action", "created_at")
    ):
        if created < at:
            before[client_id] = action  # the latest before `at` wins
        else:
            after.setdefault(client_id, action)  # the first at or after `at`
    current = dict(Client.objects.filter(pk__in=held).values_list("pk", "is_active"))
    active = set()
    for client_id in held:
        if client_id in before:
            was_active = before[client_id] == CLIENT_REACTIVATED
        elif client_id in after:
            was_active = after[client_id] == CLIENT_DEACTIVATED
        else:
            was_active = current.get(client_id, False)
        if was_active:
            active.add(client_id)
    return active


@register(
    "RM_R14", unit="COUNT", label="R14 Cross-sell (existing clients buying a never-booked category)"
)
def r14_cross_sell(ctx):
    """Client-category pairs: a VERIFIED transaction in the month, for a client onboarded before
    the month, in a product category the client had never booked before (D-14).

    Deterministic rule for reversals (item H, 23 Oct): only a currently VERIFIED transaction is a
    valid booking of the month, so a booking reversed later never earns the credit (on any
    recalculation of a month that is not finalized). "Booked before" is the client's booking
    history in that category: every earlier transaction that was verified, INCLUDING ones later
    reversed (a reversal is only reachable from VERIFIED). A previous booking being reversed
    therefore never turns a later booking of the same category into a cross-sell. Submitted or
    rejected transactions were never bookings and are ignored. Finalized months are frozen."""
    from apps.crm.models import BusinessTransaction, TransactionStatus

    month = (
        BusinessTransaction.objects.filter(
            rm=ctx.employee,
            status=TransactionStatus.VERIFIED,
            transaction_date__gte=ctx.period_start,
            transaction_date__lte=ctx.period_end,
            client__onboarded_at__lt=ctx.start,
        )
        .values_list("client_id", "product_category_id")
        # Deep audit 24 Oct: clear the model's default ordering (-transaction_date, -id). With it,
        # SELECT DISTINCT also covered the ordering columns, so two bookings of the same new
        # category by one client in the month were counted as two cross-sell pairs.
        .order_by()
        .distinct()
    )
    pairs = []
    for client_id, category_id in sorted(month):
        earlier = BusinessTransaction.objects.filter(
            client_id=client_id,
            product_category_id=category_id,
            status__in=[TransactionStatus.VERIFIED, TransactionStatus.REVERSED],
            transaction_date__lt=ctx.period_start,
        ).exists()
        if not earlier:
            pairs.append([client_id, category_id])
    evidence_pairs = _r14_evidence_pairs(ctx, pairs)
    return count(
        len(pairs) + len(evidence_pairs),
        client_category_pairs=pairs,
        evidence_pairs=evidence_pairs,
    )


# Canonical product -> KPI bucket for company-sourced evidence (explicit; never free text).
EVIDENCE_PRODUCT_BUCKET = {
    "SIP": "SIP",
    "LUMPSUM": "LUMPSUM",
    "INSURANCE": "INSURANCE",
    "LOAN": "LOAN",
}


def _r14_evidence_pairs(ctx, txn_pairs):
    """Verified company-sourced evidence WITHOUT a BusinessTransaction (Dec 2026). A pair
    [client_id, bucket] counts once when the client was onboarded before the month, the evidence
    is live and dated in the month, and the client had no earlier business in that bucket (a
    verified or later-reversed transaction, or earlier live evidence). Evidence that carries a
    transaction is read through that transaction; a bucket already counted via a transaction
    pair this month is not counted again. Evidence categories are free text, so the bucket
    comes from the product only (EVIDENCE_PRODUCT_BUCKET)."""
    from apps.crm.models import BusinessTransaction, ProductCategory, TransactionStatus
    from apps.sourcing.models import SourcingEvidence

    rows = SourcingEvidence.objects.filter(
        voided_at__isnull=True,
        transaction__isnull=True,
        prospect__client_owner=ctx.employee,
        prospect__crm_client__isnull=False,
        prospect__crm_client__onboarded_at__lt=ctx.start,
        event_date__gte=ctx.period_start,
        event_date__lte=ctx.period_end,
    ).values_list("prospect__crm_client_id", "product")
    counted = {
        (cid, ProductCategory.objects.filter(pk=cat).values_list("kpi_bucket", flat=True).first())
        for cid, cat in txn_pairs
    }
    out = set()
    for cid, product in rows:
        bucket = EVIDENCE_PRODUCT_BUCKET.get(product)
        if bucket is None or (cid, bucket) in counted:
            continue
        earlier_txn = BusinessTransaction.objects.filter(
            client_id=cid,
            product_category__kpi_bucket=bucket,
            status__in=[TransactionStatus.VERIFIED, TransactionStatus.REVERSED],
            transaction_date__lt=ctx.period_start,
        ).exists()
        earlier_ev = SourcingEvidence.objects.filter(
            voided_at__isnull=True,
            prospect__crm_client_id=cid,
            product=product,
            event_date__lt=ctx.period_start,
        ).exists()
        if not earlier_txn and not earlier_ev:
            out.add((cid, bucket))
    return sorted([c, b] for c, b in out)


@register(
    "RM_R15", unit="PERCENT", label="R15 CRM same-day update (activities logged the same IST day)"
)
def r15_same_day(ctx):
    """All system activities of the month (D-15, no sample): client activities and lead calls
    whose stated time is in the month; same-day = logged (server) on the same IST date."""
    from apps.crm.models import RmActivity
    from apps.leads.models import LeadCall

    rows = [
        ("activity", pk, event, logged)
        for pk, event, logged in RmActivity.objects.filter(
            rm=ctx.employee,
            occurred_at__gte=ctx.start,
            occurred_at__lt=ctx.end,
            corrected_by__isnull=True,
        ).values_list("id", "occurred_at", "logged_at")
    ]
    if ctx.employee.user_id:
        rows += [
            ("lead_call", pk, event, logged)
            for pk, event, logged in _valid_calls(
                LeadCall.objects.filter(
                    logged_by=ctx.employee.user, called_at__gte=ctx.start, called_at__lt=ctx.end
                )
            ).values_list("id", "called_at", "logged_at")
        ]
    rows += [
        ("sourcing_contact", pk, event, logged)
        for pk, event, logged in _sourcing_call_rows(ctx, "contacted_at").values_list(
            "id", "contacted_at", "created_at"
        )
    ]
    _unique, folded = _collapse_calls(
        [
            (
                {
                    "activity": "RM_ACTIVITY",
                    "lead_call": "LEAD_CALL",
                    "sourcing_contact": "SOURCING_CONTACT",
                }[k],
                pk,
            )
            for k, pk, a, b in rows
        ]
    )
    drop = {
        (
            {
                "RM_ACTIVITY": "activity",
                "LEAD_CALL": "lead_call",
                "SOURCING_CONTACT": "sourcing_contact",
            }[src],
            pk,
        )
        for src, pk in folded
    }
    rows = [r for r in rows if (r[0], r[1]) not in drop]
    same_day = sorted([kind, pk] for kind, pk, a, b in rows if _ist_date(a) == _ist_date(b))
    not_same_day = sorted([kind, pk] for kind, pk, a, b in rows if _ist_date(a) != _ist_date(b))
    # Evidence (Batch 1): typed ids ["activity" | "lead_call", id], ascending.
    return ratio(
        len(same_day),
        len(rows),
        na_reason="NO_ACTIVITIES",
        same_day=same_day,
        not_same_day=not_same_day,
    )


@register("RM_R16", unit="PERCENT", label="R16 Client data completeness (required fields present)")
def r16_completeness(ctx):
    """The RM's active clients at the cutoff; complete = every required field present
    (CLIENT_REQUIRED_FIELDS, default Name, Mobile, PAN, Email, City, Client type, KYC status
    recorded). No client: N/A.

    Batch 1 (26 Oct): WHICH clients are audited is decided as of the cutoff (_clients_held_at:
    the RM who held them, active then).

    29 Oct 2026: WHETHER each required field was present is also decided as of the cutoff, from
    the append-only field-presence history (clients.field_history; presence only, never values),
    so a field completed or removed after the cutoff no longer changes the month. A client is
    incomplete when a required field is known to be missing, complete when all are known to be
    present. When the state of a field needed for the answer is UNKNOWN (no history row before
    the cutoff - e.g. a month before tracking started - or a change the history did not record),
    nothing is guessed: R16 is N/A FIELD_HISTORY_UNAVAILABLE with the client ids and reasons,
    and the month cannot be finalized while it stands (kra_engine.finalization_blockers)."""
    from apps.clients import field_history
    from apps.clients.models import Client

    try:
        required = client_required_fields()
    except ClientFieldsConfigError as exc:
        # Item C: never a silent 0%. N/A with the reason; the month cannot be finalized while
        # it stands (kra_engine.finalization_blockers) and `manage.py check` reports it.
        logger.error("R16 not measured: %s", exc)
        return MetricValue(actual=None, na_reason=CONFIG_INVALID, detail={"error": str(exc)})
    clients = list(
        Client.objects.filter(
            pk__in=_clients_held_at(ctx.employee, ctx.cutoff), onboarded_at__lt=ctx.cutoff
        ).order_by("pk")
    )
    states = field_history.state_at(clients, required, ctx.cutoff)
    complete_ids, incomplete_ids, unknown = [], [], {}
    for c in clients:
        known = [states[(c.pk, f)] for f in required]
        if any(present is False for present, _ in known):
            incomplete_ids.append(c.pk)  # a required field was missing: incomplete either way
        elif all(present is True for present, _ in known):
            complete_ids.append(c.pk)
        else:
            unknown[c.pk] = sorted({reason for present, reason in known if present is None})
    if unknown:
        reasons = {}
        for codes in unknown.values():
            for code in codes:
                reasons[code] = reasons.get(code, 0) + 1
        return MetricValue(
            actual=None,
            na_reason=FIELD_HISTORY_UNAVAILABLE,
            detail={
                "required_fields": list(required),
                "unavailable_client_ids": sorted(unknown),
                "unavailable_reasons": dict(sorted(reasons.items())),
                "complete_client_ids": complete_ids,
                "incomplete_client_ids": incomplete_ids,
                "attribution": ATTRIBUTION_AT_CUTOFF,
                "field_basis": R16_FIELD_BASIS,
            },
        )
    return ratio(
        len(complete_ids),
        len(clients),
        na_reason="NO_CLIENTS",
        required_fields=list(required),
        complete_client_ids=complete_ids,
        incomplete_client_ids=incomplete_ids,
        attribution=ATTRIBUTION_AT_CUTOFF,
        field_basis=R16_FIELD_BASIS,
    )


R16_FIELD_BASIS = (
    "field presence at the cutoff from the append-only field-presence history "
    "(presence only, never values)"
)
FIELD_HISTORY_UNAVAILABLE = "FIELD_HISTORY_UNAVAILABLE"


# --- calculation period semantics (24 Oct 2026) -------------------------------------------------
# Every metric is a MONTHLY KRA measure. These can also be measured truthfully for one day (the
# RM daily tracker reuses the same functions over a one-day window); the others are month to date
# only, for the stated reason (a one-day value would mislead). Shown in the metric catalogue.
DAY_MEASURABLE = frozenset(
    {
        "RM_R01",
        "RM_R02",
        "RM_R03",
        "RM_R04",
        "RM_R08",
        "RM_R09",
        "RM_R11",
        "RM_R12",
        "RM_R15",
    }
)
MONTH_ONLY_REASON = {
    "RM_R05": "A monthly ratio (verified closures / meetings).",
    "RM_R06": "A pipeline snapshot, not an activity of one day.",
    "RM_R07": "Counted in the month of the client's first verified booking (with KYC).",
    "RM_R10": "Response windows can cross days; cases stay pending until judged.",
    "RM_R13": "Portfolio reviews fall due by month.",
    "RM_R14": "Judged against bookings before the month.",
    "RM_R16": "A snapshot of client records.",
}
