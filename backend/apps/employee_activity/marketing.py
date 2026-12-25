"""Digital Marketing employees: the content work they reported, the leads they brought in and the
leads they handed to RMs. Publishing, reach and engagement are not stored anywhere in the CRM, so
content is shown only through what they reported on their tasks, and the files there."""

from functools import cached_property

from django.db.models import Exists, OuterRef, Prefetch, Q

from apps.leads.models import Lead, LeadAssignment, LeadCall
from apps.tasks.models import Task, TaskStatus

from .core import (
    CLOSED,
    DONE,
    INFO,
    OPEN,
    STATUS,
    Action,
    Column,
    StaffActivity,
    Tab,
    View,
    finished_state,
    person,
    response_cells,
    row,
    task_files,
    work_responses,
)

CONTENT = (
    Column("title", "Work"),
    Column("reference", "Task"),
    Column("category", "Category"),
    Column("at", "Reported", "datetime"),
    Column("source", "Recorded in"),
    STATUS,
    Column("work", "Work completed", "long"),
    Column("outcome", "Outcome", "long"),
    Column("remarks", "Next action", "long"),
    Column("files", "Files", "files"),
)
LEADS = (
    Column("title", "Lead"),
    Column("reference", "Reference"),
    Column("source", "Source"),
    Column("campaign", "Campaign"),
    Column("interest", "Interest"),
    Column("at", "Added", "datetime"),
    STATUS,
    Column("rm", "RM (now)"),
)
HANDOVERS = (
    Column("title", "Lead"),
    Column("reference", "Reference"),
    Column("rm", "Given to RM"),
    Column("at", "Handed over", "datetime"),
    Column("first_call_at", "RM's first call", "datetime"),
    STATUS,
    Column("notes", "Reason", "long"),
)
_STAGE_STATE = {"UNASSIGNED": OPEN, "ASSIGNED": INFO, "CONVERTED": DONE, "CLOSED": CLOSED}


class MarketingActivity(StaffActivity):
    role, role_label = "MARKETING", "Digital Marketing"
    data_notes = (
        "Post publishing, reach and engagement are not recorded in the CRM. Content work is shown "
        "from task work reports and files.",
    )

    @cached_property
    def content(self) -> list[tuple]:
        """[(task, response or None, when)]: every work response this employee WROTE in the range,
        whoever holds the task now, and the tasks they finished in it without one."""
        out = [(r.task, r, r.created_at) for r in self.written]
        finished = (
            Task.objects.filter(self.within("completed_at"), status=TaskStatus.COMPLETED)
            # Older completions name no person. Only the assignee could complete a task, so it is
            # theirs unless somebody else wrote the response.
            .filter(
                Q(completed_by_id=self.uid)
                | Q(completed_by__isnull=True, assigned_to=self.employee)
                & ~Exists(work_responses().filter(task=OuterRef("pk")).exclude(author_id=self.uid))
            )
            .exclude(pk__in=[task.pk for task, *_ in out])
            .select_related("category")
            .prefetch_related("attachments__uploaded_by__employee")
        )
        out += [(task, None, task.completed_at) for task in finished]
        return sorted(out, key=lambda x: x[2], reverse=True)

    @cached_property
    def leads(self) -> list:
        return list(
            Lead.objects.filter(self.within("created_at"), created_by_id=self.uid)
            .select_related("original_source", "assigned_rm")
            .order_by("-created_at", "-id")
        )

    @cached_property
    def handovers(self) -> list:
        return list(
            LeadAssignment.objects.filter(self.within("assigned_at"), assigned_by_id=self.uid)
            .select_related("lead", "rm")
            .prefetch_related(
                Prefetch(
                    "calls",
                    queryset=LeadCall.objects.filter(correction__isnull=True).order_by("called_at"),
                    to_attr="real_calls",
                )
            )
            .order_by("-assigned_at", "-id")
        )

    # --- rows ---------------------------------------------------------------------------------

    def content_rows(self) -> list[dict]:
        out = []
        for task, response, at in self.content:
            told = response_cells(response) if response else {}
            out.append(
                row(
                    f"{task.pk}-{response.pk if response else 'done'}",
                    finished_state(task),
                    task.get_status_display(),
                    title=task.title,
                    reference=task.reference,
                    category=task.category.name if task.category_id else None,
                    at=at,
                    source=told.get("source"),
                    work=told.get("work"),
                    outcome=told.get("outcome"),
                    remarks=told.get("remarks"),
                    files=task_files(task),
                )
            )
        return out

    def lead_rows(self) -> list[dict]:
        out = []
        for lead in self.leads:
            source = getattr(lead, "original_source", None)
            out.append(
                row(
                    lead.pk,
                    _STAGE_STATE[lead.stage],
                    lead.get_stage_display(),
                    title=lead.name,
                    reference=lead.ref,
                    source=source.get_source_code_display() if source else None,
                    campaign=(source.campaign or None) if source else None,
                    interest=lead.product_interest or None,
                    at=lead.created_at,
                    rm=person(lead.assigned_rm),
                )
            )
        return out

    def handover_rows(self) -> list[dict]:
        out = []
        for a in self.handovers:
            called = a.real_calls[0].called_at if a.real_calls else None
            if called is not None:
                state, label = DONE, "Called by RM"
            elif a.ended_at is not None:
                state, label = CLOSED, "Reassigned before a call"
            else:
                state, label = OPEN, "No call yet"
            out.append(
                row(
                    a.pk,
                    state,
                    label,
                    title=a.lead.name,
                    reference=a.lead.ref,
                    rm=person(a.rm),
                    at=a.assigned_at,
                    first_call_at=called,
                    notes=a.reason or None,
                )
            )
        return out

    # --- the page -----------------------------------------------------------------------------

    def role_tabs(self):
        return (
            Tab(
                "content",
                "Content Work",
                (
                    View(
                        "content",
                        "Content work",
                        CONTENT,
                        self.content_rows,
                        "No content work was reported in these dates",
                        self.data_notes[0],
                    ),
                ),
            ),
            Tab(
                "leads",
                "Campaign Leads",
                (
                    View(
                        "leads",
                        "Leads added",
                        LEADS,
                        self.lead_rows,
                        "No leads were added in these dates",
                    ),
                ),
            ),
            Tab(
                "handover",
                "Lead Handover",
                (
                    View(
                        "handover",
                        "Leads given to RMs",
                        HANDOVERS,
                        self.handover_rows,
                        "No leads were handed over in these dates",
                    ),
                ),
            ),
        )

    def actions(self):
        return [
            Action(
                "content", "Work reported", [at for *_, at in self.content], "content", "content"
            ),
            Action("leads", "Leads added", [x.created_at for x in self.leads], "leads", "leads"),
            Action(
                "handover",
                "Leads handed over",
                [a.assigned_at for a in self.handovers],
                "handover",
                "handover",
            ),
        ]

    @cached_property
    def unassigned(self) -> list:
        """Leads this employee added that no RM has yet."""
        return list(
            Lead.objects.filter(created_by_id=self.uid, stage="UNASSIGNED").order_by("created_at")
        )

    def now_kpis(self):
        return [
            {
                "key": "unassigned",
                "label": "Waiting for an RM",
                "value": len(self.unassigned),
                "tone": "warning" if self.unassigned else "neutral",
                "tab": "pending",
                "view": "items",
            }
        ]

    def pending_records(self):
        return [
            self._pending_row(
                f"lead-{lead.pk}",
                "Lead without an RM",
                lead.name,
                lead.ref,
                lead.created_at,
                None,
            )
            for lead in self.unassigned
        ]
