"""Insurance employees: only what an Admin may already open elsewhere.

The Insurance module's own records (prospects and their contacts and follow-ups, clients, policies,
renewal cases, RM business items) are closed to everyone without the Insurance role, Admin included
(`apps/insurance/access.py`, an owner decision). Nothing is read from them here, not even a count.

What is shown comes from records an Admin already reads: the shared lead (its contacts, follow-ups
and quotations, `sourcing`) and the ordinary tasks, among them the task of each renewal case. That
task names the case number and the expiry date, and never the client."""

from functools import cached_property

from apps.insurance.renewal_services import TASK_CATEGORY_CODE
from apps.sourcing.models import InsuranceQuotation, Product, QuoteDecision
from apps.tasks import monitoring
from apps.tasks.models import TaskStatus

from .core import (
    ASSIGNED,
    CLOSED,
    DONE,
    INFO,
    OPEN,
    STATUS,
    Action,
    Column,
    Tab,
    View,
    file_link,
    row,
    user_name,
)
from .leads import CONTACTS, LEADS, LEADS_NOTE, LeadWork

PRIVATE_NOTE = (
    "Prospects, clients, policies and renewal cases are open to the Insurance team only. They are "
    "not shown or counted here."
)
QUOTATIONS = (
    Column("title", "Client"),
    Column("reference", "Lead"),
    Column("version", "Version"),
    Column("insurer", "Insurer"),
    Column("type", "Insurance type"),
    Column("premium", "Quoted premium", "money"),
    Column("prepared_at", "Prepared", "datetime"),
    Column("shared_at", "Shared", "datetime"),
    STATUS,
    Column("notes", "Client's reason", "long"),
    Column("files", "Quotation", "files"),
)
_DECISION = {
    QuoteDecision.PENDING: OPEN,
    QuoteDecision.ACCEPTED: DONE,
    QuoteDecision.REVISE: INFO,
    QuoteDecision.DECLINED: CLOSED,
}


def _is_renewal(task) -> bool:
    return task.category_id is not None and task.category.code == TASK_CATEGORY_CODE


class InsuranceActivity(LeadWork):
    role, role_label = "INSURANCE", "Insurance"
    products = (Product.INSURANCE,)
    data_notes = (
        "Meetings held together with an RM are not recorded as such.",
        PRIVATE_NOTE,
    )

    @cached_property
    def quotations(self) -> list:
        return list(
            InsuranceQuotation.objects.filter(self.within("prepared_at"), prepared_by=self.employee)
            .select_related("prospect")
            .prefetch_related("attachments__uploaded_by__employee")
            .order_by("-prepared_at", "-id")
        )

    @cached_property
    def renewal_tasks(self) -> list:
        return [t for t in self._tasks if _is_renewal(t)]

    # --- rows ---------------------------------------------------------------------------------

    def quotation_rows(self) -> list[dict]:
        return [
            row(
                q.pk,
                _DECISION[q.decision],
                q.get_decision_display(),
                title=q.prospect.name,
                reference=q.prospect.lead_no,
                version=f"v{q.version_no}",
                insurer=q.insurer,
                type=q.insurance_type or None,
                premium=q.premium,
                prepared_at=q.prepared_at,
                shared_at=q.shared_at,
                notes=q.decision_note or None,
                files=[
                    file_link(
                        a.original_filename,
                        f"lead-management/{q.prospect_id}/quotations/{q.pk}/attachment/",
                        user_name(a.uploaded_by),
                    )
                    for a in q.attachments.all()
                ],
            )
            for q in self.quotations
        ]

    def renewal_rows(self) -> list[dict]:
        return self._assigned_rows(only=_is_renewal)

    # --- the page -----------------------------------------------------------------------------

    def role_tabs(self):
        return (
            Tab(
                "leads",
                "Insurance Leads",
                (
                    View(
                        "leads",
                        "Insurance leads",
                        LEADS,
                        self.lead_rows,
                        "No insurance leads in these dates",
                        LEADS_NOTE,
                    ),
                ),
            ),
            Tab(
                "policies",
                "Quotations & Policies",
                (
                    View(
                        "quotations",
                        "Quotations",
                        QUOTATIONS,
                        self.quotation_rows,
                        "No quotations were prepared in these dates",
                        "Quotations of shared leads. " + PRIVATE_NOTE,
                    ),
                ),
            ),
            Tab(
                "renewals",
                "Renewals",
                (
                    View(
                        "tasks",
                        "Renewal tasks",
                        ASSIGNED,
                        self.renewal_rows,
                        "No renewal tasks in these dates",
                        "Completed in these dates, or still open. The CRM opens these tasks "
                        "without a deadline, so none is marked overdue. " + PRIVATE_NOTE,
                    ),
                ),
            ),
            Tab(
                "contacts",
                "RM Meetings & Contacts",
                (
                    View(
                        "contacts",
                        "Client contacts",
                        CONTACTS,
                        self.contact_rows,
                        "No contacts recorded in these dates",
                        "Contacts logged on shared leads. " + PRIVATE_NOTE,
                    ),
                ),
            ),
        )

    def actions(self):
        finished = [
            t.completed_at
            for t in self.renewal_tasks
            if t.status == TaskStatus.COMPLETED and self.happened(t.completed_at)
        ]
        return [
            Action("assigned", "Leads assigned", self.assigned_moments(), "leads", "leads"),
            Action(
                "contacts",
                "Client contacts",
                [c.contacted_at for c in self.contacts],
                "contacts",
                "contacts",
            ),
            Action(
                "quotations",
                "Quotations prepared",
                [q.prepared_at for q in self.quotations],
                "policies",
                "quotations",
            ),
            Action("renewed", "Renewal tasks completed", finished, "renewals", "tasks"),
        ]

    def now_kpis(self):
        waiting = [t for t in self.renewal_tasks if t.status in monitoring.OPEN]
        return [
            {
                "key": "open_leads",
                "label": "Open leads",
                "value": len(self.held),
                "tab": "leads",
                "view": "leads",
            },
            {
                "key": "open_renewals",
                "label": "Open renewal tasks",
                "value": len(waiting),
                "tab": "renewals",
                "view": "tasks",
            },
        ]
