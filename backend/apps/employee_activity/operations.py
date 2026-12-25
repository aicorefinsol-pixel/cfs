"""Operations employees: the requests they process, the transactions they verify and the documents
they collect. The RM who brought the business is named in a column and never credited here, and a
transaction counts only for the person who recorded the verification decision or the reversal, and
only where the verification rules (`apps.verification.rules`) made that product theirs to verify."""

from functools import cached_property

from django.conf import settings
from django.db.models import Q

from apps.audit.models import AuditLog
from apps.crm.models import BusinessTransaction, TransactionStatus
from apps.sourcing.models import (
    Product,
    RmDocumentRequest,
    RmDocumentRequestStatus,
    SourcedProspect,
    SourcingDocument,
)
from apps.verification import rules
from apps.verification.models import RuleMode, VerifierAssignment

from .core import (
    CLOSED,
    DONE,
    INFO,
    OPEN,
    STATUS,
    Action,
    Column,
    Tab,
    View,
    person,
    row,
    user_name,
)
from .leads import LEADS, LEADS_NOTE, LeadWork

TRANSACTIONS = (
    Column("title", "Client"),
    Column("reference", "Transaction"),
    Column("product", "Product"),
    Column("rm", "Business of (RM)"),
    Column("submitted_by", "Submitted by"),
    Column("amount", "Amount", "money"),
    Column("day", "Transaction date", "date"),
    Column("at", "Decided", "datetime"),
    STATUS,
    Column("evidence", "Evidence"),
    Column("notes", "Note", "long"),
)
DOCUMENTS = (
    Column("title", "Document"),
    Column("client", "Client"),
    Column("reference", "Lead"),
    Column("at", "Recorded", "datetime"),
    Column("by", "Recorded by"),
    STATUS,
    Column("evidence", "Document reference"),
)
RM_REQUESTS = (
    Column("title", "Client"),
    Column("reference", "Lead"),
    Column("rm", "Asked RM"),
    Column("at", "Requested", "datetime"),
    STATUS,
    Column("notes", "Documents needed", "long"),
    Column("closed_at", "Closed", "datetime"),
)
REDEMPTIONS = (
    Column("title", "Client"),
    Column("reference", "Record"),
    Column("rm", "RM"),
    Column("action", "Work done"),
    Column("amount", "Amount", "money"),
    Column("at", "Recorded", "datetime"),
    STATUS,
)


class OperationsActivity(LeadWork):
    role, role_label = "OPERATIONS", "Operations"
    products = (Product.SIP, Product.LUMPSUM)

    @cached_property
    def _authority(self) -> dict:
        return {}

    def may_verify(self, category: str, at) -> bool:
        """Was this employee a verifier of `category` when the decision was recorded? The rules'
        own eligibility (department, separation of duties, active login), then the category's
        mode at that time: the whole department, or an assignment in force at that moment."""
        if category not in self._authority:
            self._authority[category] = (
                rules.ineligibility(self.employee, category) is None,
                rules.rule_mode(category),
                list(
                    AuditLog.objects.filter(
                        entity_type="verification_rule",
                        entity_id=category,
                        action="verification.rule_mode_changed",
                    )
                    .order_by("occurred_at", "id")
                    .values_list("occurred_at", "old_value")
                ),
                list(
                    VerifierAssignment.objects.filter(
                        category=category, employee=self.employee
                    ).values_list("added_at", "removed_at")
                ),
            )
        eligible, mode, changes, assigned = self._authority[category]
        if not eligible:
            return False
        # the first change after that moment tells what the mode was until then
        mode = next((old["mode"] for when, old in changes if when > at), mode)
        return mode == RuleMode.DEPARTMENT or any(
            start <= at and (end is None or at < end) for start, end in assigned
        )

    def _may_decide(self, transaction, at) -> bool:
        """The rule of `crm.services`: never one's own submission or one's own business."""
        return (
            transaction.submitted_by_id != self.uid
            and transaction.rm_id != self.employee.pk
            and self.may_verify(transaction.product_category.kpi_bucket, at)
        )

    @cached_property
    def transactions(self) -> list[tuple]:
        """[(transaction, when, decision)]. A reversal is its own piece of work: the person who
        verified and the person who reversed each keep what they did."""
        found = (
            BusinessTransaction.objects.filter(
                (self.within("verified_at") & Q(verified_by_id=self.uid))
                | (self.within("reversed_at") & Q(reversed_by_id=self.uid))
            )
            .select_related("client", "rm", "product_category", "submitted_by__employee")
            .order_by("-id")
        )
        out = []
        for t in found:
            if (
                t.verified_by_id == self.uid
                and self.happened(t.verified_at)
                and self._may_decide(t, t.verified_at)
            ):
                refused = t.status == TransactionStatus.REJECTED
                out.append((t, t.verified_at, "Rejected" if refused else "Verified"))
            if (
                t.reversed_by_id == self.uid
                and self.happened(t.reversed_at)
                and self._may_decide(t, t.reversed_at)
            ):
                out.append((t, t.reversed_at, "Reversed"))
        return sorted(out, key=lambda x: x[1], reverse=True)

    @cached_property
    def documents(self) -> list:
        return list(
            SourcingDocument.objects.filter(self.within("created_at"), uploaded_by_id=self.uid)
            .select_related("prospect", "uploaded_by__employee")
            .order_by("-created_at", "-id")
        )

    @cached_property
    def kyc(self) -> list:
        return list(
            SourcedProspect.objects.filter(
                self.within("kyc_recorded_at"), kyc_recorded_by=self.employee
            ).order_by("-kyc_recorded_at", "-id")
        )

    @cached_property
    def rm_requests(self) -> list:
        return list(
            RmDocumentRequest.objects.filter(requested_by=self.employee)
            .filter(self.within("requested_at") | Q(status=RmDocumentRequestStatus.ACTIVE))
            .select_related("prospect", "rm")
            .order_by("-requested_at", "-id")
        )

    @cached_property
    def redemptions(self) -> list[dict]:
        """Redemption work, only where that module is switched on."""
        if not settings.REDEMPTIONS_ENABLED:
            return []
        from apps.redemptions.models import RedemptionExecution, RedemptionRequest

        out = []
        requests = RedemptionRequest.objects.filter(
            self.within("decided_at"), decided_by_id=self.uid
        ).select_related("client", "rm")
        for r in requests:
            if not self.may_verify(rules.REDEMPTION, r.decided_at):
                continue
            out.append(
                row(
                    f"request-{r.pk}",
                    INFO,
                    r.get_status_display(),
                    title=r.client.name,
                    reference=f"Request {r.pk}",
                    rm=person(r.rm),
                    action="Request decided",
                    amount=r.approved_amount or r.requested_amount,
                    at=r.decided_at,
                )
            )
        executions = RedemptionExecution.objects.filter(
            (self.within("submitted_at") & Q(submitted_by_id=self.uid))
            | (self.within("verified_at") & Q(verified_by_id=self.uid))
        ).select_related("request__client", "request__rm")
        for x in executions:
            for by, at, action in (
                (x.submitted_by_id, x.submitted_at, "Payout recorded"),
                (x.verified_by_id, x.verified_at, "Payout checked"),
            ):
                if by == self.uid and self.happened(at) and self.may_verify(rules.REDEMPTION, at):
                    out.append(
                        row(
                            f"execution-{x.pk}-{action[7:]}",
                            INFO,
                            x.get_status_display(),
                            title=x.request.client.name,
                            reference=f"Payout {x.pk}",
                            rm=person(x.request.rm),
                            action=action,
                            amount=x.amount,
                            at=at,
                        )
                    )
        return sorted(out, key=lambda r: r["cells"]["at"], reverse=True)

    # --- rows ---------------------------------------------------------------------------------

    def transaction_rows(self) -> list[dict]:
        states = {"Verified": DONE, "Rejected": CLOSED, "Reversed": CLOSED}
        return [
            row(
                f"{t.pk}-{decision}",
                states[decision],
                decision,
                title=t.client.name,
                reference=t.external_ref or f"Transaction {t.pk}",
                product=t.product_category.name,
                rm=person(t.rm),
                submitted_by=user_name(t.submitted_by),
                amount=t.amount,
                day=t.transaction_date,
                at=at,
                evidence=t.evidence_ref or None,
                notes=(t.reversal_reason if decision == "Reversed" else t.decision_note) or None,
            )
            for t, at, decision in self.transactions
        ]

    def document_rows(self) -> list[dict]:
        filed = [
            row(
                f"document-{d.pk}",
                DONE,
                "Collected",
                title=d.title,
                client=d.prospect.name,
                reference=d.prospect.lead_no,
                at=d.created_at,
                by=user_name(d.uploaded_by),
                evidence=d.reference or None,
            )
            for d in self.documents
        ]
        kyc = [
            row(
                f"kyc-{p.pk}",
                INFO,
                "KYC done" if p.kyc_status == "YES" else "KYC not done",
                title="KYC status",
                client=p.name,
                reference=p.lead_no,
                at=p.kyc_recorded_at,
                by=person(self.employee),
                evidence=None,
            )
            for p in self.kyc
        ]
        return sorted([*filed, *kyc], key=lambda r: r["cells"]["at"], reverse=True)

    def rm_request_rows(self) -> list[dict]:
        return [
            row(
                r.pk,
                OPEN if r.status == RmDocumentRequestStatus.ACTIVE else CLOSED,
                "Waiting for the RM" if r.status == RmDocumentRequestStatus.ACTIVE else "Closed",
                title=r.prospect.name,
                reference=r.prospect.lead_no,
                rm=person(r.rm),
                at=r.requested_at,
                notes=r.required_documents,
                closed_at=r.closed_at,
            )
            for r in self.rm_requests
        ]

    # --- the page -----------------------------------------------------------------------------

    def role_tabs(self):
        requests = [
            View(
                "requests",
                "Service requests",
                LEADS,
                self.lead_rows,
                "No service requests in these dates",
                LEADS_NOTE,
            )
        ]
        if settings.REDEMPTIONS_ENABLED:
            requests.append(
                View(
                    "redemptions",
                    "Redemptions",
                    REDEMPTIONS,
                    lambda: self.redemptions,
                    "No redemption work in these dates",
                )
            )
        return (
            Tab("requests", "Service Requests", tuple(requests)),
            Tab(
                "transactions",
                "Transactions",
                (
                    View(
                        "transactions",
                        "Transactions checked",
                        TRANSACTIONS,
                        self.transaction_rows,
                        "No transactions were checked in these dates",
                        "Decisions this employee recorded on products they were authorized to "
                        "verify. The business stays with its RM.",
                    ),
                ),
            ),
            Tab(
                "documents",
                "Documents",
                (
                    View(
                        "documents",
                        "Documents and KYC",
                        DOCUMENTS,
                        self.document_rows,
                        "No documents were recorded in these dates",
                    ),
                    View(
                        "rm-requests",
                        "Asked from RMs",
                        RM_REQUESTS,
                        self.rm_request_rows,
                        "No document requests to RMs in these dates",
                    ),
                ),
            ),
        )

    def actions(self):
        checked = [at for _, at, _ in self.transactions]
        filed = [d.created_at for d in self.documents]
        return [
            Action(
                "assigned", "Requests assigned", self.assigned_moments(), "requests", "requests"
            ),
            Action(
                "completed", "Requests completed", self.closed_moments(), "requests", "requests"
            ),
            Action("transactions", "Transactions checked", checked, "transactions", "transactions"),
            Action("documents", "Documents collected", filed, "documents", "documents"),
        ]

    def now_kpis(self):
        late = sum(self.late(p) for p in self.held)
        return [
            {
                "key": "open_requests",
                "label": "Open requests",
                "value": len(self.held),
                "tab": "requests",
                "view": "requests",
            },
            {
                "key": "late",
                "label": "Steps overdue",
                "value": late,
                "tone": "error" if late else "neutral",
                "tab": "requests",
                "view": "requests",
            },
        ]

    def pending_records(self):
        waiting = [
            self._pending_row(
                f"rm-request-{r.pk}",
                "Waiting for RM documents",
                r.prospect.name,
                r.prospect.lead_no,
                r.requested_at,
                None,
                f"{r.rm.full_name}: {r.required_documents}",
            )
            for r in self.rm_requests
            if r.status == RmDocumentRequestStatus.ACTIVE
        ]
        return [*super().pending_records(), *waiting]
