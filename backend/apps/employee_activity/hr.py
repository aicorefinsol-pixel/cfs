"""HR employees: hiring requirements, IAP events and outreach, and their own login record."""

from datetime import timedelta
from functools import cached_property

from django.db.models import Q

from apps.hr_hiring import services as hiring
from apps.hr_hiring.models import Closure, Requirement, RequirementStatus, StageRecord
from apps.hr_iap.models import EventStatus, HrIapEvent, PreIapCall, PreIapProspect
from apps.hr_iap.services import HELD_FAMILY
from apps.hr_performance.models import IapEntry, RevisionState
from apps.leave import services as leave
from apps.performance import daily_progress
from apps.performance.target_resolution import employed_on

from .core import (
    CLOSED,
    DONE,
    INFO,
    NOT_RECORDED,
    OPEN,
    OVERDUE,
    STATUS,
    Action,
    Column,
    StaffActivity,
    Tab,
    View,
    file_link,
    person,
    row,
    user_name,
)

HIRING = (
    Column("title", "Position"),
    Column("reference", "Reference"),
    Column("department", "For department"),
    Column("filled", "Filled / vacancies"),
    Column("stage", "Next stage (now)"),
    Column("done", "Stages done by this employee"),
    Column("started_at", "Started", "datetime"),
    Column("due_at", "Due", "datetime"),
    STATUS,
    Column("completed_at", "Completed", "datetime"),
    Column("files", "Evidence", "files"),
)
EVENTS = (
    Column("title", "Organisation"),
    Column("contact", "Contact person"),
    Column("planned", "Planned date", "date"),
    Column("held", "Held on", "date"),
    STATUS,
    Column("expected", "Expected", "number"),
    Column("attended", "Attended", "number"),
    Column("handed_over_at", "Leads handed over", "datetime"),
    Column("notes", "Notes", "long"),
    Column("files", "Evidence", "files"),
)
CALLS = (
    Column("title", "Organisation"),
    Column("contact", "Contact person"),
    Column("at", "Called", "datetime"),
    STATUS,
    Column("notes", "Notes", "long"),
    Column("next_due", "Next follow-up", "datetime"),
)
SUBMISSIONS = (
    Column("title", "IAP"),
    Column("held", "Held on", "date"),
    Column("attended", "Attendees", "number"),
    Column("qualified", "Qualified leads", "number"),
    Column("appointments", "Appointments", "number"),
    STATUS,
    Column("notes", "Notes", "long"),
    Column("files", "Evidence", "files"),
)
ATTENDANCE = (
    Column("title", "Day"),
    Column("day", "Date", "date"),
    STATUS,
    Column("first_login_at", "First login", "datetime"),
    Column("logout", "Logout"),
    Column("hours", "Hours worked"),
)
REVISION_STATE = {
    RevisionState.APPROVED: DONE,
    RevisionState.SUBMITTED: OPEN,
    RevisionState.DRAFT: OPEN,
}
LOGIN_LABELS = {DONE: "Logged in", OPEN: "No login recorded", INFO: "Other days"}


class HrActivity(StaffActivity):
    role, role_label = "HR", "Human Resources"
    data_notes = (
        "A login shows that the employee opened the CRM that day. It is not attendance: logout "
        "time and hours worked are not recorded.",
    )

    @cached_property
    def stages(self) -> list:
        return list(
            StageRecord.objects.filter(self.within("completed_at"), completed_by=self.employee)
        )

    @cached_property
    def closures(self) -> list:
        return list(Closure.objects.filter(self.within("recorded_at"), recorded_by=self.employee))

    @cached_property
    def requirements(self) -> list:
        """Open now and theirs, or worked on by them in the range."""
        worked = {s.requirement_id for s in self.stages} | {c.requirement_id for c in self.closures}
        owned = Q(hr_owner=self.employee) & (
            Q(status=RequirementStatus.ACTIVE)
            | self.within("initiated_at")
            | self.within("completed_at")
            | self.within("cancelled_at")
        )
        return list(
            Requirement.objects.filter(owned | Q(pk__in=worked))
            .select_related("department", "matrix")
            .prefetch_related("stages", "evidence__uploaded_by", "closures")
            .order_by("-id")
        )

    @cached_property
    def events(self) -> list:
        return list(
            HrIapEvent.objects.filter(hr_owner=self.employee)
            .filter(
                self.dated("event_date")
                | self.dated("actual_date")
                | Q(status__in=(EventStatus.DATE_PENDING, EventStatus.DATE_CONFIRMED))
            )
            .prefetch_related("evidence__uploaded_by__employee")
            .order_by("-event_date", "-id")
        )

    @cached_property
    def held(self) -> list:
        """A planned date is not a held IAP: only a recorded session counts."""
        return [e for e in self.events if e.status in HELD_FAMILY and self.happened(e.actual_date)]

    @cached_property
    def calls(self) -> list:
        return list(
            PreIapCall.objects.filter(self.within("called_at"), created_by_id=self.uid)
            .select_related("prospect")
            .order_by("-called_at", "-id")
        )

    @cached_property
    def submissions(self) -> list:
        """HR's own monthly IAP submission: the version that counts (approved), or is waiting."""
        return list(
            IapEntry.objects.filter(
                self.dated("held_on"),
                revision__month__employee=self.employee,
                revision__state__in=tuple(REVISION_STATE),
                removed=False,
            )
            .select_related("revision")
            .prefetch_related(
                "evidence__uploaded_by__employee", "revision__evidence__uploaded_by__employee"
            )
            .order_by("-held_on", "-id")
        )

    # --- rows ---------------------------------------------------------------------------------

    def _hiring_state(self, view: dict) -> tuple[str, str]:
        return {
            "CANCELLED": (CLOSED, "Cancelled"),
            "DONE_LATE": (DONE, "Completed late"),
            "DONE": (DONE, "Completed"),
            "ON_HOLD": (OPEN, "On hold"),
            "OVERDUE": (OVERDUE, "Overdue"),
        }.get(view["state"], (OPEN, "In progress"))

    def hiring_rows(self) -> list[dict]:
        out = []
        for r in self.requirements:
            state, label = self._hiring_state(hiring.sla_view(r, self.now))
            upcoming = hiring.next_stage(r) if r.status == RequirementStatus.ACTIVE else None
            mine = [
                s.get_stage_display()
                for s in r.stages.all()
                if s.completed_by_id == self.employee.pk
            ]
            out.append(
                row(
                    r.pk,
                    state,
                    label,
                    title=r.title,
                    reference=r.ref,
                    department=r.department.name,
                    filled=f"{sum(c.count for c in r.closures.all())} / {r.vacancies}",
                    stage=_stage_label(upcoming),
                    done=", ".join(mine) or None,
                    started_at=r.initiated_at,
                    due_at=r.due_at,
                    completed_at=r.completed_at,
                    files=[
                        file_link(
                            e.original_filename,
                            f"hr-hiring/evidence/{e.pk}/download/",
                            person(e.uploaded_by),
                        )
                        for e in r.evidence.all()
                    ],
                )
            )
        return out

    def _event_late(self, event) -> bool:
        """Confirmed for a day that has passed, with no session recorded."""
        planned = event.event_date
        return (
            event.status == EventStatus.DATE_CONFIRMED
            and planned is not None
            and planned < self.today
        )

    def event_rows(self) -> list[dict]:
        out = []
        for e in self.events:
            if e.status in HELD_FAMILY:
                state, label = DONE, e.get_status_display()
            elif e.status == EventStatus.CANCELLED:
                state, label = CLOSED, "Cancelled"
            elif self._event_late(e):
                state, label = OVERDUE, "Session not recorded"
            else:
                state, label = OPEN, e.get_status_display()
            out.append(
                row(
                    e.pk,
                    state,
                    label,
                    title=e.org_name,
                    contact=e.contact_person or None,
                    planned=e.event_date,
                    held=e.actual_date,
                    expected=e.expected_attendees,
                    attended=e.actual_attendees,
                    handed_over_at=e.handed_over_at,
                    notes=e.session_notes or e.cancel_reason or None,
                    files=[
                        file_link(
                            x.original_filename,
                            f"hr-iap/evidence/{x.pk}/download/",
                            user_name(x.uploaded_by),
                        )
                        for x in e.evidence.all()
                    ],
                )
            )
        return out

    def call_rows(self) -> list[dict]:
        return [
            row(
                c.pk,
                INFO,
                c.get_outcome_display(),
                title=c.prospect.org_name,
                contact=c.prospect.contact_person or None,
                at=c.called_at,
                notes=c.notes or None,
                next_due=c.next_followup_at,
            )
            for c in self.calls
        ]

    @staticmethod
    def _submission_file(evidence, scope: str) -> dict:
        return file_link(
            evidence.original_filename + scope,
            f"hr-performance/evidence/{evidence.pk}/download/",
            user_name(evidence.uploaded_by),
        )

    def submission_rows(self) -> list[dict]:
        return [
            row(
                e.pk,
                REVISION_STATE[e.revision.state],
                e.revision.get_state_display(),
                title=f"IAP of {e.held_on:%d %b %Y}",
                held=e.held_on,
                attended=e.attendees,
                qualified=e.qualified_leads,
                appointments=e.appointments,
                notes=e.notes or None,
                files=[self._submission_file(x, "") for x in e.evidence.all() if not x.removed]
                # filed for the month's submission as a whole, not for one IAP
                + [
                    self._submission_file(x, " (whole submission)")
                    for x in e.revision.evidence.all()
                    if x.entry_id is None and not x.removed
                ],
            )
            for e in self.submissions
        ]

    def attendance_rows(self) -> list[dict]:
        calendar = leave.load_calendar_facts("COMPANY")
        away, _ = daily_progress.approved_leave_reductions(self.employee, self.first, self.last)
        out, day = [], min(self.last, self.today)
        while day >= self.first:
            login = self.logins.get(day)
            if login is not None:
                state, label = DONE, "Logged in"
            elif not employed_on(self.employee, day):
                state, label = INFO, "Not employed"
            elif not calendar.is_working_day(day):
                state, label = INFO, "Non-working day"
            elif away.get(day, 0) >= 1:
                state, label = INFO, "Approved leave"
            else:
                state, label = OPEN, "No login recorded"
            out.append(
                row(
                    day.isoformat(),
                    state,
                    label,
                    title=f"{day:%A}",
                    day=day,
                    first_login_at=login,
                    logout=NOT_RECORDED,
                    hours=NOT_RECORDED,
                )
            )
            day -= timedelta(days=1)
        return out

    # --- the page -----------------------------------------------------------------------------

    def role_tabs(self):
        return (
            Tab(
                "hiring",
                "Hiring",
                (
                    View(
                        "requirements",
                        "Hiring requirements",
                        HIRING,
                        self.hiring_rows,
                        "No hiring work in these dates",
                        "Requirements open now, and those worked on in these dates.",
                    ),
                ),
            ),
            Tab(
                "iaps",
                "IAPs",
                (
                    View(
                        "events",
                        "IAP events",
                        EVENTS,
                        self.event_rows,
                        "No IAP events in these dates",
                        "Planned or held in these dates, and events still waiting to be held.",
                    ),
                    View(
                        "calls",
                        "Outreach calls",
                        CALLS,
                        self.call_rows,
                        "No outreach calls in these dates",
                    ),
                    View(
                        "submissions",
                        "Monthly submission",
                        SUBMISSIONS,
                        self.submission_rows,
                        "No IAPs were submitted for these dates",
                    ),
                ),
            ),
            Tab(
                "attendance",
                "Login & Attendance",
                (
                    View(
                        "days",
                        "Login record",
                        ATTENDANCE,
                        self.attendance_rows,
                        "No days to show yet",
                        self.data_notes[0],
                        LOGIN_LABELS,
                    ),
                ),
            ),
        )

    def actions(self):
        positions = [c.recorded_at for c in self.closures for _ in range(c.count)]
        return [
            Action(
                "stages",
                "Hiring stages done",
                [s.completed_at for s in self.stages],
                "hiring",
                "requirements",
            ),
            Action("positions", "Positions filled", positions, "hiring", "requirements"),
            Action("iaps", "IAPs held", [e.actual_date for e in self.held], "iaps", "events"),
            Action("calls", "Outreach calls", [c.called_at for c in self.calls], "iaps", "calls"),
        ]

    @cached_property
    def _open_requirements(self) -> list[tuple]:
        """[(requirement, overdue)] of the open requirements this employee owns."""
        return [
            (r, self._hiring_state(hiring.sla_view(r, self.now))[0] == OVERDUE)
            for r in self.requirements
            if r.status == RequirementStatus.ACTIVE and r.hr_owner_id == self.employee.pk
        ]

    def now_kpis(self):
        late = sum(late for _, late in self._open_requirements)
        coming = [e for e in self.events if e.status not in HELD_FAMILY]
        coming = [e for e in coming if e.status != EventStatus.CANCELLED]
        return [
            {
                "key": "open_requirements",
                "label": "Open requirements",
                "value": len(self._open_requirements),
                "tab": "hiring",
                "view": "requirements",
            },
            {
                "key": "late",
                "label": "Requirements overdue",
                "value": late,
                "tone": "error" if late else "neutral",
                "tab": "hiring",
                "view": "requirements",
            },
            {
                "key": "open_events",
                "label": "IAPs to be held",
                "value": len(coming),
                "tab": "iaps",
                "view": "events",
            },
        ]

    def pending_records(self):
        out = []
        for r, late in self._open_requirements:
            item = self._pending_row(
                f"hiring-{r.pk}",
                "Hiring requirement",
                r.title,
                r.ref,
                r.initiated_at,
                r.due_at,
                _stage_label(hiring.next_stage(r)),
                late=late,  # a requirement on hold is not late: the hiring clock decides
            )
            out.append(item)
        for e in self.events:
            if e.status in (EventStatus.DATE_PENDING, EventStatus.DATE_CONFIRMED):
                out.append(
                    self._pending_row(
                        f"iap-{e.pk}",
                        "IAP event",
                        e.org_name,
                        None,
                        e.created_at,
                        e.event_date,
                        e.get_status_display(),
                    )
                )
        prospects = PreIapProspect.objects.filter(
            owner=self.employee, status="OPEN", next_followup_at__isnull=False
        )
        for p in prospects:
            out.append(
                self._pending_row(
                    f"outreach-{p.pk}",
                    "Outreach follow-up",
                    p.org_name,
                    None,
                    p.created_at,
                    p.next_followup_at,
                )
            )
        return out


def _stage_label(stage) -> str | None:
    from apps.hr_hiring.models import Stage

    return Stage(stage).label if stage else None
