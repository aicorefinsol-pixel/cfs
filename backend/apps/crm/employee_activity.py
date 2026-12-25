"""Employee Activity inside the CFS Monitor (Dec 2026). Read-only; Admin only.

What one RM actually did between two IST dates, read from the records the RM already creates. No
table is added and nothing is written. The counting rules are the ones the KRA engine and the RM
daily tracker use, so the Admin never sees a figure here that disagrees with them:

- CALLS (R08): lead calls (leads.LeadCall), client call activities (crm.RmActivity) and RM-first
  Business Lead calls (sourcing.SourcingContact), by the server time they were LOGGED. A call voided
  as a duplicate or corrected never counts, and rows linked as one real call (crm.CallLink) count
  once. A follow-up is never a call.
- MEETINGS (R11): meeting activities in person or by video, one per client per IST day, by the time
  they took place. Telephonic and same-day repeats, bookings (crm.RmAppointment) and Business Lead
  meetings are listed but never counted towards the target.
- FOLLOW-UPS: by the date they are DUE, never by the date the call was made. See `follow_ups`.
- TARGETS: apps.performance.target_resolution. Not configured = None (shown as a dash), never 0.
- RESPONSIBILITIES: the CFS Monitor's own rule (SCHEDULED tasks of the date, cancelled excluded).

docs/EMPLOYEE-ACTIVITY.md holds the field mapping and the known gaps."""

from datetime import date, datetime, timedelta
from functools import cached_property

from django.utils import timezone

from apps.calendars.services import working_days
from apps.core.errors import FieldValidationError
from apps.core.timeutils import to_ist
from apps.performance import metrics as registry
from apps.performance import target_resolution as tr
from apps.performance.services import _period_window, month_bounds

from . import perms, pipeline
from .models import (
    COUNTED_MEETING_MODES,
    AppointmentStatus,
    MeetingMode,
    Opportunity,
    OpportunityEvent,
    OpportunityProposal,
    OpportunityStage,
    RmActivity,
    RmAppointment,
)

MAX_RANGE_DAYS = 93
EARLIEST_DATE = date(2020, 1, 1)
CALLS_METRIC, MEETINGS_METRIC = "RM_R08", "RM_R11"

LEAD, CLIENT = "LEAD", "CLIENT"
PARTIES = (LEAD, CLIENT)

# follow-up states
OVERDUE, DUE_TODAY, UPCOMING = "OVERDUE", "DUE_TODAY", "UPCOMING"
COMPLETED, RESCHEDULED, CANCELLED = "COMPLETED", "RESCHEDULED", "CANCELLED"
# COMPLETED = recorded as done. INFERRED = nobody recorded it as done, but the employee recorded a
# later contact with the same lead / client. It is never added to, or shown as, COMPLETED.
INFERRED = "COMPLETED_INFERRED"
FOLLOW_UP_STATES = (OVERDUE, DUE_TODAY, UPCOMING, COMPLETED, INFERRED, RESCHEDULED, CANCELLED)
OPEN_STATES = (OVERDUE, DUE_TODAY, UPCOMING)
DUE_IN_RANGE, OPEN_NOW = "DUE_IN_RANGE", "OPEN_NOW"
FOLLOW_UP_SCOPES = (DUE_IN_RANGE, OPEN_NOW)
_BUCKET_STATE = {"overdue": OVERDUE, "today": DUE_TODAY, "upcoming": UPCOMING}

# target states of a range (target_resolution's states, plus these)
NO_WORKING_DAYS, MONTHLY_TARGET_ONLY = "NO_WORKING_DAYS", "MONTHLY_TARGET_ONLY"

# pipeline outcome of a row
P_OPEN, P_CONVERTED, P_CLOSED = "OPEN", "CONVERTED", "CLOSED"


def monitored_employees(department_id=None, employee_id=None) -> list:
    """Active employees whose active login does RM work, by name (dashboards.rms_overview's rule on
    the activity permission). A superuser reports every permission and is not an RM."""
    from apps.org.models import Employee

    qs = Employee.objects.filter(is_active=True, user__is_active=True, user__is_superuser=False)
    if department_id is not None:
        qs = qs.filter(department_id=department_id)
    if employee_id is not None:
        qs = qs.filter(pk=employee_id)
    qs = qs.select_related("user", "department").order_by("full_name", "id")
    return [e for e in qs if e.user.has_perm(perms.WORK_OWN_ACTIVITIES)]


def check_range(date_from: date | None, date_to: date | None, now: datetime) -> tuple[date, date]:
    """Default today. One date alone means that single day."""
    today = to_ist(now).date()
    first = date_from or date_to or today
    last = date_to or date_from or today
    if first < EARLIEST_DATE:
        raise FieldValidationError(fields={"date_from": ["Choose a date from 2020 onwards."]})
    if last < first:
        raise FieldValidationError(fields={"date_to": ["The end date is before the start date."]})
    if (last - first).days + 1 > MAX_RANGE_DAYS:
        raise FieldValidationError(
            fields={"date_to": [f"Choose at most {MAX_RANGE_DAYS} days at a time."]}
        )
    return first, last


def _day(value) -> date:
    return to_ist(value).date()


def _target(value, state) -> dict:
    return {"value": None if value is None else float(value), "state": state}


class EmployeeActivity:
    """One employee, one IST date range. Every list is read once and reused by the counts, the
    daily breakdown, the tabs and the export, so they cannot disagree."""

    def __init__(self, employee, first: date, last: date, now: datetime | None = None):
        self.employee, self.first, self.last = employee, first, last
        self.now = now or timezone.now()
        self.today = to_ist(self.now).date()
        self.start, self.end = _period_window(first, last)

    @cached_property
    def _ctx(self):
        return registry.MetricContext(
            employee=self.employee,
            period_start=self.first,
            period_end=self.last,
            start=self.start,
            end=self.end,
            cutoff=min(self.now, self.end),
            now=self.now,
        )

    @property
    def days(self) -> list[date]:
        return [self.first + timedelta(days=i) for i in range((self.last - self.first).days + 1)]

    # --- calls --------------------------------------------------------------------------------

    @cached_property
    def calls(self) -> list[dict]:
        """Newest first. `counted` is False only for a row that is the same real call as another."""
        from apps.leads.models import LeadCall
        from apps.performance.metrics.rm import (
            _collapse_calls,
            _sourcing_call_rows,
            _valid_calls,
        )

        rows = []
        if self.employee.user_id:
            for c in _valid_calls(
                LeadCall.objects.filter(
                    logged_by_id=self.employee.user_id,
                    logged_at__gte=self.start,
                    logged_at__lt=self.end,
                )
            ).select_related("lead"):
                rows.append(
                    {
                        "source": "LEAD_CALL",
                        "id": c.pk,
                        "party": LEAD,
                        "party_id": c.lead_id,
                        "party_ref": c.lead.ref,
                        "party_name": c.lead.name,
                        "at": c.called_at,
                        "logged_at": c.logged_at,
                        "outcome": c.get_outcome_display(),
                        "outcome_code": c.outcome,
                        "notes": c.notes,
                        "next_followup_at": c.next_followup_at,
                        "followup_status": self._followup_state("LEAD_CALL", c.pk),
                    }
                )
        for a in RmActivity.objects.filter(
            rm=self.employee,
            kind__is_call=True,
            corrected_by__isnull=True,
            logged_at__gte=self.start,
            logged_at__lt=self.end,
        ).select_related("client"):
            rows.append(
                {
                    "source": "RM_ACTIVITY",
                    "id": a.pk,
                    "party": CLIENT,
                    "party_id": a.client_id,
                    "party_ref": a.client.client_code,
                    "party_name": a.client.name,
                    "at": a.occurred_at,
                    "logged_at": a.logged_at,
                    "outcome": a.outcome,
                    "outcome_code": "",  # typed in the employee's own words
                    "notes": a.notes,
                    "next_followup_at": a.next_followup_at,
                    "followup_status": self._followup_state("RM_ACTIVITY", a.pk),
                }
            )
        for c in _sourcing_call_rows(self._ctx).select_related("prospect__existing_client"):
            rows.append(
                {
                    "source": "SOURCING_CONTACT",
                    "id": c.pk,
                    **_prospect_party(c.prospect),
                    "at": c.contacted_at,
                    "logged_at": c.created_at,
                    "outcome": c.get_outcome_display(),
                    "outcome_code": c.outcome,
                    "notes": c.notes,
                    "next_followup_at": c.next_followup_at,
                    "followup_status": self._sourcing_state(c.prospect_id, c.next_followup_at),
                }
            )
        _, collapsed = _collapse_calls([(r["source"], r["id"]) for r in rows])
        repeats = {tuple(item) for item in collapsed}
        for r in rows:
            r["employee_name"] = self.employee.full_name
            r["counted"] = (r["source"], r["id"]) not in repeats
        rows.sort(key=lambda r: (r["logged_at"], r["source"], r["id"]), reverse=True)
        return rows

    # --- meetings -----------------------------------------------------------------------------

    @cached_property
    def meetings(self) -> list[dict]:
        """Newest first: logged meetings, bookings and Business Lead meetings. A completed client
        booking is left out when the meeting itself was logged for that client on that day: the
        logged meeting is the record of it."""
        from apps.sourcing.models import ContactMode, SourcingContact

        rows, seen, logged_days = [], set(), set()
        for a in (
            RmActivity.objects.filter(
                rm=self.employee,
                kind__is_meeting=True,
                corrected_by__isnull=True,
                occurred_at__gte=self.start,
                occurred_at__lt=self.end,
            )
            .select_related("client", "kind")
            .order_by("occurred_at", "id")
        ):
            key = (a.client_id, _day(a.occurred_at))
            counted = a.mode in COUNTED_MEETING_MODES and key not in seen
            if counted:
                seen.add(key)
            logged_days.add(key)
            rows.append(
                {
                    "source": "RM_ACTIVITY",
                    "id": a.pk,
                    "party": CLIENT,
                    "party_id": a.client_id,
                    "party_ref": a.client.client_code,
                    "party_name": a.client.name,
                    "at": a.occurred_at,
                    "kind": a.kind.name,
                    "mode": MeetingMode(a.mode).label if a.mode else "",
                    "status": "HELD",
                    "purpose": a.purpose,
                    "outcome": a.outcome,
                    "notes": a.notes,
                    "next_followup_at": a.next_followup_at,
                    "followup_status": self._followup_state("RM_ACTIVITY", a.pk),
                    "counted": counted,
                }
            )
        for a in RmAppointment.objects.filter(
            rm=self.employee, starts_at__gte=self.start, starts_at__lt=self.end
        ).select_related("client", "lead"):
            if (
                a.status == AppointmentStatus.COMPLETED
                and (a.client_id, _day(a.starts_at)) in logged_days
            ):
                continue
            party = _client_party(a.client) if a.client_id else _lead_party(a.lead)
            rows.append(
                {
                    "source": "APPOINTMENT",
                    "id": a.pk,
                    **party,
                    "at": a.starts_at,
                    "kind": "Booked meeting",
                    "mode": MeetingMode(a.mode).label,
                    "status": "HELD" if a.status == AppointmentStatus.COMPLETED else a.status,
                    "purpose": a.purpose,
                    "outcome": "",  # a booking stores no outcome, held or not
                    "cancel_reason": a.cancel_reason,
                    "notes": a.notes,
                    "next_followup_at": None,
                    "followup_status": "",
                    "counted": False,
                }
            )
        for c in SourcingContact.objects.filter(
            caller=self.employee,
            mode=ContactMode.MEETING,
            contacted_at__gte=self.start,
            contacted_at__lt=self.end,
        ).select_related("prospect__existing_client"):
            rows.append(
                {
                    "source": "SOURCING_CONTACT",
                    "id": c.pk,
                    **_prospect_party(c.prospect),
                    "at": c.contacted_at,
                    "kind": "Business Lead meeting",
                    "mode": "",
                    "status": "HELD",
                    "purpose": "",
                    "outcome": c.get_outcome_display(),
                    "notes": c.notes,
                    "next_followup_at": c.next_followup_at,
                    "followup_status": self._sourcing_state(c.prospect_id, c.next_followup_at),
                    "counted": False,
                }
            )
        for r in rows:
            r.setdefault("cancel_reason", "")
        rows.sort(key=lambda r: (r["at"], r["source"], r["id"]), reverse=True)
        return rows

    # --- follow-ups ---------------------------------------------------------------------------

    @cached_property
    def all_follow_ups(self) -> list[dict]:
        """Every follow-up this employee set, whatever its due date, with its state NOW.

        Business Lead follow-ups carry their own status, and a pipeline follow-up booked as a
        meeting has the booking's. For every other lead and client follow-up completion is not
        stored, so it is read from what happened next on the same lead / client, by this employee:
        a later recorded contact = COMPLETED_INFERRED (with the time of that contact, and never a
        completion time); a later follow-up date set without a contact = RESCHEDULED; no longer
        theirs to do (lead converted, closed or reassigned, client reassigned or deactivated,
        pipeline item closed) = CANCELLED, with the reason; otherwise it is open: OVERDUE once its
        time has passed, else DUE_TODAY or UPCOMING."""
        rows = [
            *self._timeline_follow_ups(),
            *(self._sourcing_row(f) for f in self._sourcing_followups),
        ]
        rows.sort(key=lambda r: (r["due_at"], r["source"], r["id"]))
        return rows

    def _timeline_follow_ups(self) -> list[dict]:
        from apps.clients.models import Client
        from apps.leads.models import LeadCall, LeadStage

        emp, items = self.employee, []

        def add(key, stamp, contact, source, pk, due=None, note="", **rest):
            items.append(
                {
                    "key": key,
                    "stamp": stamp,
                    "contact": contact,
                    "source": source,
                    "id": pk,
                    "due_at": due,
                    "note": note,
                    **rest,
                }
            )

        calls = (
            list(
                LeadCall.objects.filter(
                    logged_by_id=emp.user_id, correction__isnull=True
                ).select_related("lead", "assignment")
            )
            if emp.user_id
            else []
        )
        activities = list(
            RmActivity.objects.filter(rm=emp, corrected_by__isnull=True).select_related("client")
        )
        opps = {
            o.pk: o for o in Opportunity.objects.filter(rm=emp).select_related("client", "lead")
        }
        proposals = OpportunityProposal.objects.filter(
            opportunity__in=opps, responded_at__isnull=False
        )
        events = list(
            OpportunityEvent.objects.filter(
                opportunity__in=opps, kind__in=("FOLLOWUP_SET", "MEETING_HELD")
            )
        )
        lead_ids = {c.lead_id for c in calls} | {o.lead_id for o in opps.values() if o.lead_id}
        # a converted lead and its client are one party: a client call answers the lead follow-up
        became = dict(
            Client.objects.filter(source_lead_id__in=lead_ids).values_list("source_lead_id", "pk")
        )

        def lead_key(lead_id):
            return (CLIENT, became[lead_id]) if lead_id in became else (LEAD, lead_id)

        for c in calls:
            stage, gone = c.lead.stage, ""
            if stage == LeadStage.CONVERTED:
                gone = "Lead converted to a client"
            elif stage == LeadStage.CLOSED:
                gone = "Lead closed"
            elif c.assignment.ended_at is not None:
                gone = "Lead reassigned"
            add(
                lead_key(c.lead_id),
                c.logged_at,
                True,
                "LEAD_CALL",
                c.pk,
                c.next_followup_at,
                c.notes,
                who=_lead_party(c.lead),
                gone=gone,
            )
        for a in activities:
            add(
                (CLIENT, a.client_id),
                a.logged_at,
                True,
                "RM_ACTIVITY",
                a.pk,
                a.next_followup_at,
                a.notes or a.outcome,
                who=_client_party(a.client),
                gone=self._client_gone(a.client),
            )

        def of_opp(opp):
            key = (CLIENT, opp.client_id) if opp.client_id else lead_key(opp.lead_id)
            who = _client_party(opp.client) if opp.client_id else _lead_party(opp.lead)
            gone = "Pipeline item closed" if opp.closed_at else ""
            if not gone and opp.client_id:
                gone = self._client_gone(opp.client)
            return key, who, gone

        for p in proposals:
            key, who, gone = of_opp(opps[p.opportunity_id])
            note = p.notes or p.objection
            add(
                key,
                p.responded_at,
                True,
                "PROPOSAL",
                p.pk,
                p.next_followup_at,
                note,
                who=who,
                gone=gone,
            )
        appointments = {
            a.pk: a.status
            for a in RmAppointment.objects.filter(
                pk__in=[e.detail["appointment"] for e in events if e.detail.get("appointment")]
            )
        }
        for e in events:
            key, who, gone = of_opp(opps[e.opportunity_id])
            held = e.kind == "MEETING_HELD"
            due = None if held else e.detail.get("due_at")
            add(
                key,
                e.created_at,
                held,
                "PIPELINE",
                e.pk,
                datetime.fromisoformat(due) if due else None,
                e.note,
                who=who,
                gone=gone,
                appointment=appointments.get(e.detail.get("appointment")),
                appointment_id=e.detail.get("appointment"),
            )

        held_at = {
            e.detail.get("appointment"): e.created_at for e in events if e.kind == "MEETING_HELD"
        }
        items.sort(key=lambda i: (i["stamp"], i["source"], i["id"]))
        following, out = {}, []
        for item in reversed(items):  # newest first: `following` is what happened next
            nxt = following.get(item["key"])
            following[item["key"]] = item
            if item["due_at"] is None:
                continue
            completed_at, later_contact, reason = None, None, ""
            if item.get("appointment") == AppointmentStatus.COMPLETED:
                state = COMPLETED
                completed_at = held_at.get(item["appointment_id"])
            elif item.get("appointment") == AppointmentStatus.CANCELLED:
                state, reason = CANCELLED, "Meeting cancelled"
            elif nxt is not None:
                if nxt["contact"]:
                    state, later_contact = INFERRED, nxt["stamp"]
                else:
                    state, reason = RESCHEDULED, "A later follow-up date was set"
            elif item["gone"]:
                state, reason = CANCELLED, item["gone"]
            else:
                state = self._open_state(item["due_at"])
            out.append(
                {
                    "source": item["source"],
                    "id": item["id"],
                    **item["who"],
                    "set_at": item["stamp"],
                    "due_at": item["due_at"],
                    "status": state,
                    "completed_at": completed_at,
                    "later_contact_at": later_contact,
                    "reason": reason,
                    "notes": item["note"],
                }
            )
        return out

    def _client_gone(self, client) -> str:
        if client.assigned_rm_id != self.employee.pk:
            return "Client reassigned"
        return "" if client.is_active else "Client deactivated"

    def _open_state(self, due) -> str:
        return _BUCKET_STATE[pipeline._bucket(due, self.now)]

    @cached_property
    def _sourcing_followups(self) -> list:
        from apps.sourcing.models import SourcingFollowUp

        return list(
            SourcingFollowUp.objects.filter(assigned_employee=self.employee).select_related(
                "prospect__existing_client"
            )
        )

    def _sourcing_row(self, f) -> dict:
        from apps.sourcing.models import OPEN_STATUSES, FollowUpStatus

        state, reason = f.status, f.reschedule_reason
        if f.status == FollowUpStatus.PENDING:
            if f.prospect.status in OPEN_STATUSES:
                state = self._open_state(f.due_at)
            else:
                state, reason = CANCELLED, "Business Lead closed"
        return {
            "source": "SOURCING_FOLLOWUP",
            "id": f.pk,
            **_prospect_party(f.prospect),
            "set_at": f.created_at,
            "due_at": f.due_at,
            "status": state,
            "completed_at": f.closed_at if state == COMPLETED else None,
            "later_contact_at": None,
            "reason": reason,
            "notes": f.outcome or f.note,
        }

    @cached_property
    def _states(self) -> dict:
        return {(r["source"], r["id"]): r["status"] for r in self.all_follow_ups}

    def _followup_state(self, source, pk) -> str:
        return self._states.get((source, pk), "")

    def _sourcing_state(self, prospect_id, due_at) -> str:
        """The follow-up a Business Lead contact opened: same lead, same time."""
        if due_at is None:
            return ""
        found = [
            f
            for f in self._sourcing_followups
            if f.prospect_id == prospect_id and f.due_at == due_at
        ]
        return self._followup_state("SOURCING_FOLLOWUP", found[-1].pk) if found else ""

    def follow_ups(self, *, status: str | None = None, scope: str = DUE_IN_RANGE) -> list:
        """Those DUE in the range or, with scope OPEN_NOW, every one still open whatever its due
        date (so an old overdue follow-up, or one planned for next week, can be seen too)."""
        return [
            r
            for r in self.all_follow_ups
            if (
                r["status"] in OPEN_STATES
                if scope == OPEN_NOW
                else self.start <= r["due_at"] < self.end
            )
            and (status is None or r["status"] == status)
        ]

    # --- pipeline -----------------------------------------------------------------------------

    @cached_property
    def pipeline(self) -> list[dict]:
        """What the employee holds now (every open item), plus the items converted or closed in the
        range. One row per lead / client item: a lead's pipeline record is shown on the lead's own
        row, and a Business Lead opened from a pipeline item is not listed again."""
        rows = self._lead_rows() + self._opportunity_rows() + self._prospect_rows()
        order = {P_OPEN: 0, P_CONVERTED: 1, P_CLOSED: 2}
        far = self.end + timedelta(days=36500)
        rows.sort(key=lambda r: (order[r["result"]], r["next_followup_at"] or far, r["ref"]))
        return rows

    def _in_range(self, day: date | None) -> bool:
        return day is not None and self.first <= day <= self.last

    @cached_property
    def _opps(self) -> list:
        return list(
            Opportunity.objects.filter(rm=self.employee).select_related(
                "client", "lead", "product_category"
            )
        )

    def _lead_rows(self) -> list[dict]:
        from apps.leads.models import TERMINAL_STAGES, Lead, LeadCall, LeadStage
        from apps.leads.selectors import with_open_followup
        from apps.performance.metrics.rm import _terminal_days

        leads = list(with_open_followup(Lead.objects.filter(assigned_rm=self.employee)))
        ended = _terminal_days([x.pk for x in leads if x.stage in TERMINAL_STAGES])
        leads = [
            x for x in leads if x.stage not in TERMINAL_STAGES or self._in_range(ended.get(x.pk))
        ]
        calls = LeadCall.objects.in_bulk([x.fu_call_id for x in leads if x.fu_call_id])
        items = {o.lead_id: o for o in self._opps if pipeline._kind(o) == pipeline.ORIGIN_DM_LEAD}
        latest = pipeline._latest_records([o for o in items.values() if o.stage == "OPEN"])
        rows = []
        for lead in leads:
            call, opp = calls.get(lead.fu_call_id), items.get(lead.pk)
            stage, due = lead.get_stage_display(), lead.fu_at
            if opp is not None and lead.stage not in TERMINAL_STAGES:
                stage = (
                    "Interested - in pipeline"
                    if opp.stage == OpportunityStage.OPEN
                    else opp.get_stage_display()
                )
                if opp.pk in latest:
                    due = latest[opp.pk][1]
            result = {LeadStage.CONVERTED: P_CONVERTED, LeadStage.CLOSED: P_CLOSED}.get(
                lead.stage, P_OPEN
            )
            rows.append(
                {
                    "kind": "LEAD",
                    "id": lead.pk,
                    "ref": lead.ref,
                    "name": lead.name,
                    "stage": stage,
                    "result": result,
                    "assigned_at": lead.assigned_at,
                    "closed_on": ended.get(lead.pk),
                    "last_outcome": call.get_outcome_display() if call else "",
                    "last_note": call.notes if call else "",
                    "last_contact_at": call.called_at if call else None,
                    "next_followup_at": due if result == P_OPEN else None,
                }
            )
        return rows

    def _opportunity_rows(self) -> list[dict]:
        opps = [
            o
            for o in self._opps
            if o.client_id
            and pipeline._kind(o) == pipeline.ORIGIN_CLIENT
            and (o.closed_at is None or self._in_range(_day(o.closed_at)))
        ]
        latest = pipeline._latest_records(opps)
        last = {}
        for a in RmActivity.objects.filter(
            opportunity__in=opps, corrected_by__isnull=True
        ).order_by("logged_at", "id"):
            last[a.opportunity_id] = a
        rows = []
        for o in opps:
            act, is_open = last.get(o.pk), o.closed_at is None
            won = o.stage == OpportunityStage.WON
            rows.append(
                {
                    "kind": "CLIENT_OPPORTUNITY",
                    "id": o.pk,
                    "ref": o.client.client_code,
                    "name": o.client.name,
                    "stage": o.get_stage_display(),
                    "result": P_OPEN if is_open else (P_CONVERTED if won else P_CLOSED),
                    "assigned_at": o.opened_at,
                    "closed_on": None if is_open else _day(o.closed_at),
                    "last_outcome": act.outcome if act else "",
                    "last_note": (act.notes if act else "") or o.notes,
                    "last_contact_at": act.occurred_at if act else None,
                    "next_followup_at": latest.get(o.pk, (None, None))[1] if is_open else None,
                }
            )
        return rows

    def _prospect_rows(self) -> list[dict]:
        from apps.sourcing import stages
        from apps.sourcing.models import (
            OPEN_STATUSES,
            FollowUpStatus,
            SourcedProspect,
            SourcingContact,
            SourcingStatus,
        )

        prospects = [
            p
            for p in SourcedProspect.objects.filter(
                assigned_rm=self.employee, workflow="RM_FIRST", parent__isnull=True
            ).exclude(origin="PIPELINE")
            if p.status in OPEN_STATUSES or (p.closed_at and self._in_range(_day(p.closed_at)))
        ]
        last = {}
        for c in SourcingContact.objects.filter(prospect__in=prospects).order_by(
            "contacted_at", "id"
        ):
            last[c.prospect_id] = c
        due = {}
        for f in self._sourcing_followups:
            if f.status == FollowUpStatus.PENDING:
                due[f.prospect_id] = min(f.due_at, due.get(f.prospect_id, f.due_at))
        rows = []
        for p in prospects:
            contact, is_open = last.get(p.pk), p.status in OPEN_STATUSES
            done = p.status == SourcingStatus.COMPLETED
            rows.append(
                {
                    "kind": "BUSINESS_LEAD",
                    "id": p.pk,
                    "ref": p.lead_no,
                    "name": p.name,
                    "stage": stages.label(p.product, p.stage),
                    "result": P_OPEN if is_open else (P_CONVERTED if done else P_CLOSED),
                    "assigned_at": p.created_at,
                    "closed_on": None if is_open else _day(p.closed_at),
                    "last_outcome": contact.get_outcome_display() if contact else "",
                    "last_note": contact.notes if contact else "",
                    "last_contact_at": contact.contacted_at if contact else None,
                    "next_followup_at": due.get(p.pk) if is_open else None,
                }
            )
        return rows

    # --- portfolio ----------------------------------------------------------------------------

    def clients(self, viewer) -> list[dict]:
        """The clients assigned to the employee NOW, with their review position from the existing
        review schedule. Identity, KYC and review dates only: no PAN, contact details or values."""
        from apps.clients import selectors

        position = {
            r["client"]: r
            for r in selectors.review_schedule(viewer, {"rm": self.employee.pk})
            if r["assigned_rm"] == self.employee.pk
        }
        rows = []
        for c in (
            selectors.visible_clients(viewer)
            .filter(assigned_rm=self.employee)
            .order_by("-is_active", "name", "id")
        ):
            r = position.get(c.pk)
            rows.append(
                {
                    "id": c.pk,
                    "client_code": c.client_code,
                    "name": c.name,
                    "is_active": c.is_active,
                    "kyc_status": c.get_kyc_status_display(),
                    "last_approved_review_date": r["last_approved_review_date"] if r else None,
                    "review_due_on": r["due_on"] if r else None,
                    "review_state": r["state"] if r else "inactive",
                    "open_review": r["open_review"] if r else None,
                }
            )
        return rows

    @cached_property
    def client_count(self) -> int:
        from apps.clients.models import Client

        return Client.objects.filter(assigned_rm=self.employee, is_active=True).count()

    @cached_property
    def reviews(self) -> list[dict]:
        """Portfolio reviews dated in the range that this employee submitted (or drafted). Only an
        APPROVED review is a completed one (R13)."""
        from django.db.models import Q

        from apps.clients.models import PortfolioReview, ReviewStatus

        if not self.employee.user_id:
            return []
        user = self.employee.user_id
        return [
            {
                "id": r.pk,
                "client_id": r.client_id,
                "client_code": r.client.client_code,
                "client_name": r.client.name,
                "review_date": r.review_date,
                "status": r.status,
                "status_label": r.get_status_display(),
                "submitted_at": r.submitted_at,
                "decided_at": r.decided_at,
                "completed": r.status == ReviewStatus.APPROVED,
            }
            for r in PortfolioReview.objects.filter(
                Q(submitted_by=user) | Q(submitted_by__isnull=True, created_by=user),
                review_date__gte=self.first,
                review_date__lte=self.last,
            ).select_related("client")
        ]

    # --- targets and responsibilities ---------------------------------------------------------

    @cached_property
    def _day_targets(self) -> dict[str, dict[date, tuple]]:
        """{metric: {day: (value | None, state)}} for the days up to today."""
        elapsed = [d for d in self.days if d <= self.today]
        out = {CALLS_METRIC: {}, MEETINGS_METRIC: {}}
        if not elapsed:
            return out
        open_days = set(working_days(elapsed[0], elapsed[-1]))
        months = {}
        for day in elapsed:
            month = (day.year, day.month)
            if month not in months:
                months[month] = tr.resolve_targets(self.employee, month_bounds(*month)[1])
            for code, days in out.items():
                t = months[month].for_metric(code)
                if t.state != tr.CONFIGURED:
                    days[day] = (None, t.state)
                elif t.basis != tr.PER_WORKING_DAY:
                    days[day] = (None, MONTHLY_TARGET_ONLY)
                elif day in open_days and tr.employed_on(self.employee, day):
                    days[day] = (t.value, tr.CONFIGURED)
                else:
                    days[day] = (None, NO_WORKING_DAYS)
        return out

    def target(self, code: str) -> dict:
        """The target of the working days of the range up to today. A month without a configured
        target makes the whole range unavailable: a partial sum would look like a lower target."""
        states = self._day_targets[code].values()
        missing = [s for _, s in states if s not in (tr.CONFIGURED, NO_WORKING_DAYS)]
        if missing:
            return _target(None, missing[0])
        values = [v for v, _ in states if v is not None]
        return _target(sum(values), tr.CONFIGURED) if values else _target(None, NO_WORKING_DAYS)

    @cached_property
    def _responsibilities(self) -> dict[date, list[int]]:
        """{day: [completed, expected]} for the days up to today."""
        from apps.tasks.models import Task, TaskSource, TaskStatus

        out = {}
        for day, status in (
            Task.objects.filter(
                source=TaskSource.SCHEDULED,
                assigned_to=self.employee,
                occurrence_date__gte=self.first,
                occurrence_date__lte=min(self.last, self.today),
            )
            .exclude(status=TaskStatus.CANCELLED)
            .values_list("occurrence_date", "status")
        ):
            pair = out.setdefault(day, [0, 0])
            pair[0] += status == TaskStatus.COMPLETED
            pair[1] += 1
        return out

    # --- summary and daily breakdown ----------------------------------------------------------

    @staticmethod
    def _call_counts(rows) -> dict:
        counted = [r for r in rows if r["counted"]]
        lead = sum(r["party"] == LEAD for r in counted)
        return {"total": len(counted), "lead": lead, "client": len(counted) - lead}

    def summary(self) -> dict:
        due = self.follow_ups()
        done = [sum(p[i] for p in self._responsibilities.values()) for i in (0, 1)]
        results = [r["result"] for r in self.pipeline]
        by_status = {}
        for r in self.reviews:
            by_status[r["status"]] = by_status.get(r["status"], 0) + 1
        return {
            "calls": {**self._call_counts(self.calls), "target": self.target(CALLS_METRIC)},
            "meetings": {
                "completed": sum(r["counted"] for r in self.meetings),
                "recorded": sum(r["status"] == "HELD" for r in self.meetings),
                "target": self.target(MEETINGS_METRIC),
            },
            "follow_ups": {
                "due": len(due),
                **{
                    state.lower(): sum(r["status"] == state for r in due)
                    for state in FOLLOW_UP_STATES
                },
                # the open position now, whatever the due date: independent of the chosen dates
                **{
                    f"{state.lower()}_now": sum(r["status"] == state for r in self.all_follow_ups)
                    for state in OPEN_STATES
                },
            },
            "responsibilities": {"completed": done[0], "expected": done[1] or None},
            "pipeline": {
                "open": results.count(P_OPEN),
                "converted": results.count(P_CONVERTED),
                "closed": results.count(P_CLOSED),
            },
            "portfolio": {
                "clients": self.client_count,
                "reviews": len(self.reviews),
                "reviews_completed": sum(r["completed"] for r in self.reviews),
                "by_status": by_status,
            },
        }

    def insights(self, viewer) -> dict:
        """The figures at the top of each tab, over every row of the tab (not one page of it)."""
        from collections import Counter

        def people(rows):
            return len({(r["party"], r["party_ref"]) for r in rows})

        calls = [r for r in self.calls if r["counted"]]
        coded = Counter((r["outcome_code"], r["outcome"]) for r in calls if r["outcome_code"])
        held = [r for r in self.meetings if r["status"] == "HELD"]
        meetings = Counter(r["status"] for r in self.meetings)
        still_open = [r for r in self.pipeline if r["result"] == P_OPEN]
        stages = Counter(r["stage"] for r in still_open)
        reviews = Counter(r["review_state"] for r in self.clients(viewer))
        return {
            "calls": {
                "people": people(calls),
                "with_follow_up": sum(r["next_followup_at"] is not None for r in calls),
                "by_outcome": [
                    {"code": code, "label": label, "count": n}
                    for (code, label), n in coded.most_common()
                ],
            },
            "meetings": {
                "people": people(held),
                "held": meetings["HELD"],
                "scheduled": meetings["SCHEDULED"],
                "not_held": meetings["NOT_HELD"],
                "cancelled": meetings["CANCELLED"],
            },
            "pipeline": {
                "overdue": sum(
                    r["next_followup_at"] is not None and r["next_followup_at"] < self.now
                    for r in still_open
                ),
                "no_follow_up": sum(r["next_followup_at"] is None for r in still_open),
                "by_stage": [{"label": s, "count": n} for s, n in stages.most_common()],
            },
            "portfolio": {
                key: reviews[key] for key in ("overdue", "due", "in_progress", "submitted")
            },
        }

    def daily(self) -> list[dict]:
        """One row per date of the range, newest first. The columns add up to the summary."""
        calls, meetings, due, reviews = {}, {}, {}, {}
        for r in self.calls:
            calls.setdefault(_day(r["logged_at"]), []).append(r)
        for r in self.meetings:
            meetings[_day(r["at"])] = meetings.get(_day(r["at"]), 0) + r["counted"]
        for r in self.follow_ups():
            due.setdefault(_day(r["due_at"]), []).append(r["status"])
        for r in self.reviews:
            reviews[r["review_date"]] = reviews.get(r["review_date"], 0) + r["completed"]
        rows = []
        for day in reversed(self.days):
            count = self._call_counts(calls.get(day, []))
            done, expected = self._responsibilities.get(day, (0, 0))
            states = due.get(day, [])
            none = (None, "FUTURE")
            rows.append(
                {
                    "date": day,
                    "calls": count["total"],
                    "lead_calls": count["lead"],
                    "client_calls": count["client"],
                    "calls_target": _target(*self._day_targets[CALLS_METRIC].get(day, none)),
                    "meetings": meetings.get(day, 0),
                    "meetings_target": _target(*self._day_targets[MEETINGS_METRIC].get(day, none)),
                    "follow_ups_due": len(states),
                    "follow_ups_completed": states.count(COMPLETED),
                    "follow_ups_completed_inferred": states.count(INFERRED),
                    "follow_ups_overdue": states.count(OVERDUE),
                    "responsibilities_completed": done,
                    "responsibilities_expected": expected or None,
                    "reviews_completed": reviews.get(day, 0),
                }
            )
        return rows


# --- who a record is about ----------------------------------------------------------------------


def _lead_party(lead) -> dict:
    return {"party": LEAD, "party_id": lead.pk, "party_ref": lead.ref, "party_name": lead.name}


def _client_party(client) -> dict:
    return {
        "party": CLIENT,
        "party_id": client.pk,
        "party_ref": client.client_code,
        "party_name": client.name,
    }


def _prospect_party(prospect) -> dict:
    """A Business Lead raised for an existing CFS client is work with that client."""
    if prospect.existing_client_id:
        return _client_party(prospect.existing_client)
    return {
        "party": LEAD,
        "party_id": prospect.pk,
        "party_ref": prospect.lead_no,
        "party_name": prospect.name,
    }
