"""What every employee's page shares: the dates, duties, pending items, logins and KRA.

A department adds its own tabs, actions and pending items by subclassing `StaffActivity`. The
overview, the page and the Excel file all read the same object, so they cannot disagree.

- `views`   : the tables of a tab. Columns travel with the rows; nothing is described twice.
- `actions` : work with a moment in time. They give both the KPI cards and the per-day table.
- `pending` : what is open NOW. It never depends on the chosen dates.

A value nobody recorded is None (a dash on screen and in Excel). It is never estimated."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from functools import cached_property

from django.db.models import Prefetch, Q
from django.utils import timezone

from apps.core.timeutils import to_ist
from apps.org.models import Employee, EmployeeDailyLogin
from apps.tasks import monitoring
from apps.tasks.models import CommentKind, Task, TaskComment, TaskSource, TaskStatus

# row states: the filter of every table, and the tone of the status shown with it
OVERDUE, OPEN, DONE, CLOSED, INFO = "OVERDUE", "OPEN", "DONE", "CLOSED", "INFO"
STATES = (OVERDUE, OPEN, DONE, CLOSED, INFO)
STATE_LABELS = {
    OVERDUE: "Overdue",
    OPEN: "Open",
    DONE: "Completed",
    CLOSED: "Closed",
    INFO: "Recorded",
}
NOW_NOTE = "The current position, whatever dates are chosen."
NOT_RECORDED = "Not recorded"


@dataclass(frozen=True)
class Column:
    """`type`: text, long, datetime, date, money, number, bool, status or files."""

    key: str
    label: str
    type: str = "text"

    def as_dict(self) -> dict:
        return {"key": self.key, "label": self.label, "type": self.type}


@dataclass(frozen=True)
class View:
    key: str
    label: str
    columns: tuple[Column, ...]
    rows: Callable[[], list[dict]]
    empty: str
    note: str = ""
    # this table's own words for a state, where the general one would mislead
    state_labels: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Tab:
    key: str
    label: str
    views: tuple[View, ...]


@dataclass(frozen=True)
class Action:
    """Recorded work: one entry in `moments` for each time it was done in the range."""

    key: str
    label: str
    moments: list
    tab: str
    view: str


def row(pk, state: str, label: str | None = None, **cells) -> dict:
    """One table row. Its status cell is `label`, or the plain word for the state."""
    return {
        "id": str(pk),
        "state": state,
        "cells": {"status": label or STATE_LABELS[state], **cells},
    }


def file_link(name: str, url: str, uploaded_by: str | None) -> dict:
    """A file the Admin opens through the owning module's own permission-checked download, and who
    uploaded it. The uploader is read from the file's record, never guessed from the task."""
    return {"name": name, "url": f"/api/v1/{url}", "by": uploaded_by or NOT_RECORDED}


def person(employee) -> str | None:
    return employee.full_name if employee is not None else None


def user_name(user) -> str | None:
    if user is None:
        return None
    employee = getattr(user, "employee", None)
    return employee.full_name if employee is not None else (user.get_full_name() or user.email)


STATUS = Column("status", "Status", "status")
DUTIES = (
    Column("title", "Responsibility"),
    Column("reference", "Reference"),
    Column("frequency", "Frequency"),
    Column("day", "Date", "date"),
    Column("deadline", "Deadline", "datetime"),
    STATUS,
    Column("completed_at", "Completed", "datetime"),
    Column("result", "Timing"),
    Column("report", "Work reported", "long"),
    Column("reported_by", "Reported by"),
    Column("files", "Files", "files"),
)
ASSIGNED = (
    Column("title", "Task"),
    Column("reference", "Reference"),
    Column("category", "Category"),
    Column("assigned_by", "Assigned by"),
    Column("assigned_at", "Assigned", "datetime"),
    Column("deadline", "Deadline", "datetime"),
    STATUS,
    Column("completed_at", "Completed", "datetime"),
    Column("result", "Timing"),
    Column("report", "Work reported", "long"),
    Column("reported_by", "Reported by"),
    Column("files", "Files", "files"),
)
REPORTS = (
    Column("title", "Task"),
    Column("reference", "Reference"),
    Column("at", "Reported", "datetime"),
    Column("source", "Recorded in"),
    Column("work", "Work completed", "long"),
    Column("outcome", "Outcome", "long"),
    Column("remarks", "Next action", "long"),
    Column("holder", "Task now with"),
    STATUS,
    Column("files", "Files", "files"),
)
PENDING = (
    Column("title", "Item"),
    Column("kind", "Type"),
    Column("reference", "Reference"),
    Column("since", "Open since", "datetime"),
    Column("due_at", "Due", "datetime"),
    STATUS,
    Column("detail", "Detail", "long"),
)
TIMING = {"ON_TIME": "On time", "LATE": "Late", "NO_DEADLINE": "No deadline"}


class StaffActivity:
    """One employee between two IST business dates, both included."""

    role = "GENERAL"
    role_label = "General"
    data_notes: tuple[str, ...] = ()

    def __init__(self, employee, first: date, last: date, now: datetime | None = None):
        self.employee, self.first, self.last = employee, first, last
        self.now = now or timezone.now()
        self.start, _ = monitoring.day_bounds(first)
        _, self.end = monitoring.day_bounds(last)
        # Never None: Django reads `field=None` as IS NULL, which would claim everybody's
        # unattributed records for an employee without a login.
        self.uid = employee.user_id or 0

    # --- small helpers ----------------------------------------------------------------------

    @property
    def today(self) -> date:
        return to_ist(self.now).date()

    def within(self, field: str) -> Q:
        return Q(**{f"{field}__gte": self.start, f"{field}__lt": self.end})

    def dated(self, field: str) -> Q:
        return Q(**{f"{field}__gte": self.first, f"{field}__lte": self.last})

    def happened(self, moment) -> bool:
        if moment is None:
            return False
        if isinstance(moment, datetime):
            return self.start <= moment < self.end
        return self.first <= moment <= self.last

    # --- duties -----------------------------------------------------------------------------

    @cached_property
    def _tasks(self) -> list:
        return tasks_of([self.employee], self.first, self.last)

    def give_tasks(self, tasks: list) -> None:
        """The overview reads everyone's tasks in one go and hands each employee their own."""
        self._tasks = tasks

    @cached_property
    def _scheduled(self) -> list[tuple]:
        """The Daily Responsibilities rule (tasks.monitoring), over every date of the range."""
        found = [
            t
            for t in self._tasks
            if t.source == TaskSource.SCHEDULED
            and t.occurrence_date is not None
            and self.first <= t.occurrence_date <= self.last
        ]
        return [(t, monitoring.activity_row(t, self.now)) for t in found]

    @cached_property
    def _assigned(self) -> list[tuple]:
        found = [
            t
            for t in self._tasks
            if t.source == TaskSource.MANUAL
            and t.assigned_at is not None
            and t.assigned_at < self.end
            and (t.status in monitoring.OPEN or (t.completed_at and t.completed_at >= self.start))
        ]
        return [(t, monitoring.assigned_row(t, self.last, self.now)) for t in found]

    def _task_cells(self, task, facts) -> dict:
        return {
            "title": task.title,
            "reference": task.reference,
            "category": task.category.name if task.category_id else None,
            "deadline": facts["deadline"],
            "completed_at": task.completed_at,
            "result": TIMING.get(facts["completion_result"]),
            **_report_cells(task),
            "files": task_files(task),
        }

    def _duty_rows(self) -> list[dict]:
        out = []
        for task, facts in self._scheduled:
            state = _task_state(task, facts["is_overdue"])
            out.append(
                row(
                    task.pk,
                    state,
                    _task_label(task, state),
                    **{**self._task_cells(task, facts), "title": _duty_name(task)},
                    frequency=_frequency(task),
                    day=task.occurrence_date,
                )
            )
        return out

    def _assigned_rows(self, only=None) -> list[dict]:
        out = []
        for task, facts in self._assigned:
            if only is not None and not only(task):
                continue
            overdue = task.status in monitoring.OPEN and facts["is_overdue"]
            state = _task_state(task, overdue)
            out.append(
                row(
                    task.pk,
                    state,
                    _task_label(task, state),
                    **self._task_cells(task, facts),
                    assigned_by=user_name(task.assigned_by),
                    assigned_at=task.assigned_at,
                )
            )
        return out

    @cached_property
    def written(self) -> list:
        """The work responses this employee WROTE in the range, whoever holds the task now."""
        return list(
            work_responses()
            .filter(self.within("created_at"), author_id=self.uid)
            .select_related(
                "author__employee", "work_report", "task__category", "task__assigned_to"
            )
            .prefetch_related("task__attachments__uploaded_by__employee")
        )

    def _report_rows(self) -> list[dict]:
        return [
            row(
                response.pk,
                finished_state(response.task),
                response.task.get_status_display(),
                title=response.task.title,
                reference=response.task.reference,
                at=response.created_at,
                holder=response.task.assigned_to.full_name,
                files=task_files(response.task),
                **response_cells(response),
            )
            for response in self.written
        ]

    @cached_property
    def duties(self) -> dict:
        """The counts of the duties due in the range, as Daily Responsibilities counts them."""
        counts = monitoring.daily_counts([facts for _, facts in self._scheduled])
        return {
            "expected": counts["total"],
            "completed": counts["completed"],
            "pending": counts["pending"],
            "overdue": counts["overdue"],
            "completed_late": counts["completed_late"],
        }

    # --- pending: open now --------------------------------------------------------------------

    def _pending_row(self, pk, kind, title, reference, since, due_at, detail=None, *, late=None):
        """`due_at` may be a date: the item is late only once that whole day has passed. `late` is
        given where the owning module has its own rule (a clock on hold, a grace period)."""
        if late is not None:
            pass
        elif isinstance(due_at, datetime):
            late = due_at < self.now
        else:
            late = due_at is not None and due_at < self.today
        return row(
            pk,
            OVERDUE if late else OPEN,
            kind=kind,
            title=title,
            reference=reference,
            since=since,
            due_at=due_at,
            detail=detail,
        )

    def _pending_tasks(self) -> list[dict]:
        out = []
        for task in self._tasks:
            if task.status not in monitoring.OPEN:
                continue
            facts = monitoring.activity_row(task, self.now)
            scheduled = task.source == TaskSource.SCHEDULED
            item = self._pending_row(
                f"task-{task.pk}",
                "Duty" if scheduled else "Assigned task",
                task.title,
                task.reference,
                task.assigned_at or task.created_at,
                facts["deadline"],
                task.blocked_reason or None,
            )
            # a clock that is paused or not started is not overdue: the SLA engine decides
            item["state"] = OVERDUE if facts["is_overdue"] else OPEN
            item["cells"]["status"] = _task_label(task, item["state"])
            out.append(item)
        return out

    def pending_records(self) -> list[dict]:
        """The role's own open records (tasks are added for everyone)."""
        return []

    @cached_property
    def pending(self) -> list[dict]:
        far = (1, datetime.max.date())

        def order(item):
            due = item["cells"]["due_at"]
            day = to_ist(due).date() if isinstance(due, datetime) else due
            return (item["state"] != OVERDUE, (0, day) if day else far, item["id"])

        return sorted([*self._pending_tasks(), *self.pending_records()], key=order)

    @property
    def pending_counts(self) -> dict:
        overdue = sum(r["state"] == OVERDUE for r in self.pending)
        return {"open": len(self.pending), "overdue": overdue}

    # --- logins -------------------------------------------------------------------------------

    @cached_property
    def logins(self) -> dict[date, datetime]:
        found = EmployeeDailyLogin.objects.filter(self.dated("work_date"), employee=self.employee)
        return {f.work_date: f.first_login_at for f in found}

    # --- what a department adds -----------------------------------------------------------------

    def role_tabs(self) -> tuple[Tab, ...]:
        return ()

    def actions(self) -> list[Action]:
        return []

    def now_kpis(self) -> list[dict]:
        """Current-state cards: [{key, label, value, tone, tab, view}]."""
        return []

    # --- the page -----------------------------------------------------------------------------

    @cached_property
    def tabs(self) -> tuple[Tab, ...]:
        duties = Tab(
            "duties",
            "Duties",
            (
                View(
                    "scheduled",
                    "Scheduled duties",
                    DUTIES,
                    self._duty_rows,
                    "No duties were scheduled in these dates",
                ),
                View(
                    "assigned",
                    "Assigned tasks",
                    ASSIGNED,
                    self._assigned_rows,
                    "No assigned tasks in these dates",
                    "Tasks completed in these dates, and those still open.",
                ),
                View(
                    "reports",
                    "Work reports",
                    REPORTS,
                    self._report_rows,
                    "No work was reported in these dates",
                    "Written by this employee, even when the task is now with somebody else.",
                ),
            ),
        )
        pending = Tab(
            "pending",
            "Pending",
            (
                View(
                    "items",
                    "Pending items",
                    PENDING,
                    lambda: self.pending,
                    "Nothing is pending",
                    NOW_NOTE,
                ),
            ),
        )
        return (duties, *self.role_tabs(), pending)

    @cached_property
    def _actions(self) -> list[Action]:
        return self.actions()

    @cached_property
    def kpis(self) -> list[dict]:
        """Every card. `value` counts recorded work in the range unless `now` is true."""
        done = [
            {
                "key": a.key,
                "label": a.label,
                "value": len(a.moments),
                "now": False,
                "tone": "neutral",
                "tab": a.tab,
                "view": a.view,
            }
            for a in self._actions
        ]
        return done + [
            {"now": True, **k, "tone": k.get("tone", "neutral")} for k in self.now_kpis()
        ]

    @cached_property
    def headline(self) -> list[dict]:
        """The two or three figures the overview shows for this role."""
        done = [k for k in self.kpis if not k["now"]][:2]
        current = [k for k in self.kpis if k["now"]][:1]
        return [
            {"label": k["label"], "value": k["value"], "target": None, "tone": k["tone"]}
            for k in done + current
        ]

    @cached_property
    def daily(self) -> list[dict]:
        """One line per date: the first login, the duties and each recorded action."""
        duties: dict[date, list] = {}
        for task, facts in self._scheduled:
            duties.setdefault(task.occurrence_date, []).append(facts)
        done = {a.key: _per_day(a.moments) for a in self._actions}
        out, day = [], self.last
        while day >= self.first:
            counts = monitoring.daily_counts(duties.get(day, []))
            out.append(
                {
                    "date": day,
                    "first_login_at": self.logins.get(day),
                    "duties_completed": counts["completed"],
                    "duties_expected": counts["total"],
                    "actions": {key: days.get(day, 0) for key, days in done.items()},
                }
            )
            day -= timedelta(days=1)
        return out


def _per_day(moments) -> dict[date, int]:
    counts: dict[date, int] = {}
    for moment in moments:
        day = to_ist(moment).date() if isinstance(moment, datetime) else moment
        counts[day] = counts.get(day, 0) + 1
    return counts


def _duty_name(task) -> str:
    """Without the date the scheduler appends: the row has its own Date column."""
    return task.schedule.title if task.schedule_id else task.title


def _frequency(task) -> str | None:
    return task.schedule.get_frequency_display().split(" (")[0] if task.schedule_id else None


def _task_state(task, overdue: bool) -> str:
    if task.status == TaskStatus.COMPLETED:
        return DONE
    return OVERDUE if overdue else OPEN


def _task_label(task, state: str) -> str:
    return STATE_LABELS[OVERDUE] if state == OVERDUE else task.get_status_display()


def report_of(response) -> object | None:
    """The three-field work report of a work response, or None for an older one-text response."""
    return getattr(response, "work_report", None)


def response_cells(response) -> dict:
    """A work report has its three fields; an older response is one comment and says so."""
    report = report_of(response)
    return {
        "source": "Work report" if report else "Comment",
        "work": report.work_completed if report else response.body,
        "outcome": report.outcome if report else None,
        "remarks": report.remarks if report else None,
    }


def finished_state(task) -> str:
    return {TaskStatus.COMPLETED: DONE, TaskStatus.CANCELLED: CLOSED}.get(task.status, OPEN)


def _report_cells(task) -> dict:
    """The latest work response and its author, who need not be the task's present assignee."""
    if not task.responses:
        return {"report": None, "reported_by": None}
    latest = task.responses[0]
    report = report_of(latest)
    parts = (report.work_completed, report.outcome, report.remarks) if report else (latest.body,)
    source = "work report" if report else "comment"
    return {
        "report": " | ".join(p.strip() for p in parts if p and p.strip()) or None,
        "reported_by": f"{user_name(latest.author)} ({source})",
    }


def work_responses():
    """What people wrote when they completed a task, newest first. The comment is the record: it
    has the author and the completion time, and the work report (if any) hangs on it."""
    return (
        TaskComment.objects.filter(kind=CommentKind.WORK_RESPONSE)
        .select_related("author__employee", "work_report")
        .order_by("-created_at", "-id")
    )


def task_files(task) -> list[dict]:
    return [
        file_link(
            a.original_filename,
            f"tasks/{task.pk}/attachments/{a.pk}/download/",
            user_name(a.uploaded_by),
        )
        for a in task.attachments.all()
    ]


def tasks_of(employees, first: date, last: date) -> list:
    """Every task the page needs, in one query (plus prefetches): the scheduled duties of the
    range, the assigned tasks finished in it, and everything still open."""
    start, _ = monitoring.day_bounds(first)
    _, end = monitoring.day_bounds(last)
    return list(
        Task.objects.filter(assigned_to__in=employees)
        .exclude(status=TaskStatus.CANCELLED)
        .filter(
            Q(status__in=monitoring.OPEN)
            | Q(source=TaskSource.SCHEDULED, occurrence_date__gte=first, occurrence_date__lte=last)
            | Q(completed_at__gte=start, completed_at__lt=end)
            | Q(source=TaskSource.MANUAL, assigned_at__lt=end, completed_at__gte=start)
        )
        .select_related(
            "responsibility", "schedule", "category", "department", "created_by", "assigned_to"
        )
        .select_related("assigned_by__employee")
        .prefetch_related(
            "sla_clocks",
            "attachments__uploaded_by__employee",
            Prefetch("comments", queryset=work_responses(), to_attr="responses"),
        )
        .order_by("-occurrence_date", "-assigned_at", "-id")
    )


def active_employees(department_id=None, employee_id=None) -> list:
    qs = Employee.objects.filter(is_active=True)
    if department_id is not None:
        qs = qs.filter(department_id=department_id)
    if employee_id is not None:
        qs = qs.filter(pk=employee_id)
    return list(
        qs.select_related("user", "department")
        .prefetch_related("user__groups")
        .order_by("full_name", "id")
    )
