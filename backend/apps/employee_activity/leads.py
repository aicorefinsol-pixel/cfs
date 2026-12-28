"""Loan, Insurance and Operations: work on the shared lead record (`sourcing.SourcedProspect`).

The PROCESSING employee is the person whose page this is. The person who sourced the lead and its RM
are shown in their own columns and never get, or give, credit here."""

from functools import cached_property

from django.db.models import Prefetch, Q

from apps.sourcing import stages
from apps.sourcing.models import (
    OPEN_STATUSES,
    AssignmentKind,
    FollowUpStatus,
    LeadStageSla,
    LoanCase,
    LoanContactKind,
    LoanContactLog,
    LoanReview,
    Product,
    SlaStage,
    SourcedProspect,
    SourcingAssignment,
    SourcingContact,
    SourcingFollowUp,
    SourcingStatus,
)

from .core import (
    CLOSED,
    DONE,
    INFO,
    OPEN,
    OVERDUE,
    STATUS,
    Action,
    Column,
    StaffActivity,
    Tab,
    View,
    person,
    row,
)

# the RM answers for these clocks, never the processing employee
RM_STAGES = (SlaStage.LOAN_P4_5, SlaStage.RM_FIRST_CONTACT, SlaStage.RM_PRODUCT_SELECTION)
LEADS_NOTE = (
    "Leads open now, and those assigned or closed in these dates. Stage and status are current."
)
LEADS = (
    Column("title", "Client"),
    Column("reference", "Lead"),
    Column("product", "Product"),
    Column("sourced_by", "Sourced by"),
    Column("rm", "RM"),
    Column("assigned_at", "Assigned", "datetime"),
    Column("stage", "Stage (now)"),
    STATUS,
    Column("amount", "Amount", "money"),
    Column("last_contact_at", "Last contact", "datetime"),
    Column("next_due", "Next follow-up", "datetime"),
    Column("closed_at", "Closed", "datetime"),
)
CONTACTS = (
    Column("title", "Client"),
    Column("reference", "Lead"),
    Column("at", "Time", "datetime"),
    Column("mode", "Mode"),
    Column("recipient", "With"),
    STATUS,
    Column("notes", "Notes", "long"),
    Column("next_due", "Next follow-up", "datetime"),
)


def lead_state(prospect, late: bool) -> str:
    if prospect.status in OPEN_STATUSES:
        return OVERDUE if late else OPEN
    return DONE if prospect.status == SourcingStatus.COMPLETED else CLOSED


class LeadWork(StaffActivity):
    """Shared by the three departments that process leads."""

    products: tuple[str, ...] = ()

    @cached_property
    def _assignments(self) -> dict[int, object]:
        """{lead id: when it was assigned to this employee}, the latest assignment."""
        found = SourcingAssignment.objects.filter(
            kind=AssignmentKind.PROCESSING,
            employee=self.employee,
            prospect__product__in=self.products,
        ).order_by("assigned_at", "id")
        return dict(found.values_list("prospect_id", "assigned_at"))

    @cached_property
    def leads(self) -> list:
        """Held now and open, or assigned to / closed by this employee in the range."""
        assigned = [pk for pk, at in self._assignments.items() if self.happened(at)]
        held = Q(processing_employee=self.employee)
        return list(
            SourcedProspect.objects.filter(product__in=self.products)
            .filter(
                (held & (Q(status__in=OPEN_STATUSES) | self.within("closed_at")))
                | Q(pk__in=assigned)
            )
            .select_related("source_employee", "assigned_rm", "processing_employee")
            .prefetch_related(
                Prefetch(
                    "followups",
                    queryset=SourcingFollowUp.objects.filter(
                        status=FollowUpStatus.PENDING
                    ).order_by("due_at"),
                    to_attr="open_followups",
                )
            )
            .order_by("-id")
        )

    @cached_property
    def held(self) -> list:
        """Open leads this employee holds now."""
        return [
            p
            for p in self.leads
            if p.processing_employee_id == self.employee.pk and p.status in OPEN_STATUSES
        ]

    @cached_property
    def clocks(self) -> dict[int, object]:
        """{lead id: its earliest running stage clock}, leaving out the RM's own stages."""
        found: dict[int, object] = {}
        for clock in (
            LeadStageSla.objects.filter(
                prospect__in=[p.pk for p in self.held],
                completed_at__isnull=True,
                stopped_at__isnull=True,
            )
            .exclude(stage__in=RM_STAGES)
            .order_by("due_at", "id")
        ):
            found.setdefault(clock.prospect_id, clock)
        return found

    @cached_property
    def contacts(self) -> list:
        """Contacts this employee made with the clients of their product's leads."""
        return list(
            SourcingContact.objects.filter(
                self.within("contacted_at"),
                caller=self.employee,
                prospect__product__in=self.products,
            )
            .select_related("prospect")
            .order_by("-contacted_at", "-id")
        )

    @cached_property
    def _last_contact(self) -> dict[int, object]:
        ids = [p.pk for p in self.leads]
        found = SourcingContact.objects.filter(prospect__in=ids).order_by("contacted_at", "id")
        return dict(found.values_list("prospect_id", "contacted_at"))

    def last_contact(self, prospect):
        return self._last_contact.get(prospect.pk)

    def late(self, prospect) -> bool:
        clock = self.clocks.get(prospect.pk)
        return clock is not None and clock.due_at < self.now

    def lead_rows(self) -> list[dict]:
        out = []
        for p in self.leads:
            state = lead_state(p, self.late(p))
            label = p.get_status_display().split(" (")[0]
            if p.status in OPEN_STATUSES and p.processing_employee_id != self.employee.pk:
                state, label = INFO, f"Now with {person(p.processing_employee) or 'the queue'}"
            due = p.open_followups[0].due_at if p.open_followups else None
            out.append(
                row(
                    p.pk,
                    state,
                    "Overdue" if state == OVERDUE else label,
                    title=p.name,
                    reference=p.lead_no,
                    product=p.get_product_display(),
                    sourced_by=person(p.source_employee) or "Admin",
                    rm=person(p.assigned_rm),
                    assigned_at=self._assignments.get(p.pk),
                    stage=stages.label(p.product, p.stage),
                    amount=p.actual_amount if p.actual_amount is not None else p.estimated_value,
                    last_contact_at=self.last_contact(p),
                    next_due=due,
                    closed_at=p.closed_at,
                )
            )
        return out

    def contact_rows(self) -> list[dict]:
        return [
            row(
                f"lead-{c.pk}",
                INFO,
                c.get_outcome_display(),
                title=c.prospect.name,
                reference=c.prospect.lead_no,
                at=c.contacted_at,
                mode=c.get_mode_display(),
                recipient="Client",
                notes=c.notes or None,
                next_due=c.next_followup_at,
            )
            for c in self.contacts
        ]

    def pending_records(self) -> list[dict]:
        out = []
        for p in self.held:
            clock = self.clocks.get(p.pk)
            if clock is not None:
                out.append(
                    self._pending_row(
                        f"stage-{clock.pk}",
                        "Lead step",
                        p.name,
                        p.lead_no,
                        clock.started_at,
                        clock.due_at,
                        clock.get_stage_display(),
                    )
                )
        followups = SourcingFollowUp.objects.filter(
            assigned_employee=self.employee,
            status=FollowUpStatus.PENDING,
            prospect__status__in=OPEN_STATUSES,
        ).select_related("prospect")
        for f in followups:
            out.append(
                self._pending_row(
                    f"followup-{f.pk}",
                    "Follow-up",
                    f.prospect.name,
                    f.prospect.lead_no,
                    f.created_at,
                    f.due_at,
                    f.note or None,
                )
            )
        return out

    def assigned_moments(self) -> list:
        return [at for at in self._assignments.values() if self.happened(at)]

    def closed_moments(self) -> list:
        """Leads this employee finished: completed and verified, not merely closed."""
        return [
            p.closed_at
            for p in self.leads
            if p.processing_employee_id == self.employee.pk
            and p.status == SourcingStatus.COMPLETED
            and self.happened(p.closed_at)
        ]


# --- Loan ---------------------------------------------------------------------------------------

CASES = (
    Column("title", "Client"),
    Column("reference", "Lead"),
    Column("rm", "Referring RM"),
    Column("step", "Step (now)"),
    Column("due_at", "Step due", "datetime"),
    STATUS,
    Column("outstanding", "Documents outstanding (now)", "number"),
    Column("checklist_at", "Checklist sent", "datetime"),
    Column("last_reply_at", "Last client reply", "datetime"),
    Column("complete_at", "File complete", "datetime"),
)
REVIEWS = (
    Column("title", "Review"),
    Column("held_at", "Held", "datetime"),
    Column("attendees", "Attendees"),
    Column("cases", "Cases reviewed", "number"),
    STATUS,
    Column("notes", "Summary", "long"),
    Column("next_action", "Next actions", "long"),
)


# Real contacts only. The referral, documents received and file completion are facts about the case;
# counting them as well would count one conversation twice.
CHANNEL = {"WHATSAPP": "WhatsApp", "SMS": "SMS"}
CONTACT_KINDS = (
    LoanContactKind.CHECKLIST_CLIENT,
    LoanContactKind.CHECKLIST_RM,
    LoanContactKind.CHASE,
    LoanContactKind.CLIENT_REPLY,
    LoanContactKind.RM_INFORMED_SILENCE,
    LoanContactKind.RM_INFORMED_COMPLETE,
)


class LoanActivity(LeadWork):
    role, role_label = "LOAN", "Loan"
    products = (Product.LOAN,)

    @cached_property
    def cases(self) -> list:
        return list(
            LoanCase.objects.filter(prospect__in=[p.pk for p in self.leads])
            .select_related("prospect", "referring_rm")
            .order_by("-prospect_id")
        )

    @cached_property
    def log(self) -> list:
        return list(
            LoanContactLog.objects.filter(
                self.within("occurred_at"), actor_id=self.uid, kind__in=CONTACT_KINDS
            )
            .select_related("case__prospect")
            .order_by("-occurred_at", "-id")
        )

    @cached_property
    def reviews(self) -> list:
        return list(
            LoanReview.objects.filter(self.within("held_at"), held_by_id=self.uid)
            .prefetch_related("lines__prospect", "lines__next_owner")
            .order_by("-held_at", "-id")
        )

    def _last_loan_contact(self) -> dict:
        ids = [p.pk for p in self.leads]
        found = LoanContactLog.objects.filter(case__prospect__in=ids).order_by("occurred_at", "id")
        return dict(found.values_list("case__prospect_id", "occurred_at"))

    @cached_property
    def _last_contact(self) -> dict:
        found = dict(self._last_loan_contact())
        ids = [p.pk for p in self.leads]
        plain = SourcingContact.objects.filter(prospect__in=ids)
        for pk, at in plain.values_list("prospect_id", "contacted_at"):
            found[pk] = max(at, found.get(pk, at))
        return found

    def case_rows(self) -> list[dict]:
        out = []
        for case in self.cases:
            p, clock = case.prospect, self.clocks.get(case.prospect_id)
            state = lead_state(p, self.late(p))
            if clock is not None:
                step = clock.get_stage_display()
            elif p.status in OPEN_STATUSES and not case.file_complete_at:
                step = "Waiting for the RM or the client"
            else:
                step = stages.label(p.product, p.stage)
            out.append(
                row(
                    case.pk,
                    state,
                    title=p.name,
                    reference=p.lead_no,
                    rm=person(case.referring_rm),
                    step=step,
                    due_at=clock.due_at if clock else None,
                    outstanding=len(case.outstanding),
                    checklist_at=case.checklist_sent_at,
                    last_reply_at=case.last_client_response_at,
                    complete_at=case.file_complete_at,
                )
            )
        return out

    def communication_rows(self) -> list[dict]:
        logged = [
            row(
                f"loan-{e.pk}",
                INFO,
                e.get_kind_display(),
                title=e.case.prospect.name,
                reference=e.case.prospect.lead_no,
                at=e.occurred_at,
                mode=CHANNEL.get(e.channel, e.channel.replace("_", " ").capitalize()) or None,
                recipient=e.recipient or None,
                notes=_loan_notes(e),
                next_due=None,
            )
            for e in self.log
        ]
        both = [*logged, *self.contact_rows()]
        return sorted(both, key=lambda r: r["cells"]["at"], reverse=True)

    def review_rows(self) -> list[dict]:
        out = []
        for r in self.reviews:
            lines = list(r.lines.all())
            steps = [
                f"{x.prospect.lead_no}: {x.next_action}"
                + (f" ({x.next_owner.full_name})" if x.next_owner_id else "")
                + (f", due {x.next_due:%d %b}" if x.next_due else "")
                for x in lines
                if x.next_action
            ]
            out.append(
                row(
                    r.pk,
                    DONE,
                    "Held",
                    title=f"Pipeline review of {r.scheduled_for:%d %b %Y}",
                    held_at=r.held_at,
                    attendees=", ".join(str(a) for a in r.attendees) or None,
                    cases=len(lines),
                    notes=r.summary or None,
                    next_action="; ".join(steps) or None,
                )
            )
        return out

    def role_tabs(self):
        return (
            Tab(
                "leads",
                "Loan Leads",
                (
                    View(
                        "leads",
                        "Loan leads",
                        LEADS,
                        self.lead_rows,
                        "No loan leads in these dates",
                        LEADS_NOTE,
                    ),
                ),
            ),
            Tab(
                "cases",
                "Cases",
                (
                    View(
                        "cases",
                        "Loan cases",
                        CASES,
                        self.case_rows,
                        "No loan cases in these dates",
                        LEADS_NOTE,
                    ),
                ),
            ),
            Tab(
                "communications",
                "Communications",
                (
                    View(
                        "log",
                        "Client and RM contacts",
                        CONTACTS,
                        self.communication_rows,
                        "No communications recorded in these dates",
                    ),
                    View(
                        "reviews",
                        "Pipeline reviews",
                        REVIEWS,
                        self.review_rows,
                        "No pipeline review was recorded in these dates",
                        "Only reviews recorded as held. A scheduled review is not counted.",
                    ),
                ),
            ),
        )

    def actions(self):
        spoken = [e.occurred_at for e in self.log] + [c.contacted_at for c in self.contacts]
        return [
            Action("assigned", "Leads assigned", self.assigned_moments(), "leads", "leads"),
            Action("contacts", "Communications", spoken, "communications", "log"),
            Action(
                "reviews",
                "Reviews held",
                [r.held_at for r in self.reviews],
                "communications",
                "reviews",
            ),
            Action("completed", "Loans disbursed", self.closed_moments(), "leads", "leads"),
        ]

    def now_kpis(self):
        late = sum(self.late(p) for p in self.held)
        docs = sum(bool(c.outstanding) for c in self.cases if c.prospect.status in OPEN_STATUSES)
        return [
            {
                "key": "open_leads",
                "label": "Open cases",
                "value": len(self.held),
                "tab": "cases",
                "view": "cases",
            },
            {
                "key": "docs",
                "label": "Awaiting documents",
                "value": docs,
                "tab": "cases",
                "view": "cases",
            },
            {
                "key": "late",
                "label": "Steps overdue",
                "value": late,
                "tone": "error" if late else "neutral",
                "tab": "cases",
                "view": "cases",
            },
        ]


def _loan_notes(entry) -> str | None:
    got = f"Received: {', '.join(str(x) for x in entry.received)}" if entry.received else ""
    return " | ".join(x for x in (entry.remarks.strip(), got) if x) or None
