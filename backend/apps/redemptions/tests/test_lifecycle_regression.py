"""Phase 5 end-to-end lifecycle regression (Package 6): one story, told step by step with exact
timestamps, asserted stage by stage by focused tests. Every test replays only the steps it needs
on the isolated test database, through the real services (no ORM shortcuts for the business
steps). The story, on the client of `rm` (Friday 20 Nov 2026, hours after 10:00 IST):

   0:00 request + approval + execution 1 (40,000) verified       -> one obligation, one item
   0:30 execution 2 (30,000) verified                              -> a second item, same obligation
   1-4  review R1 declares item 1, is RETURNED, revised and resubmitted WITHOUT a fresh
        declaration, approved                                      -> nothing is covered
   5-6  review R2 declares item 1 again, approved                  -> item 1 covered
   7:00 execution 2 voided (pending item)  -> item voided, obligation resolved
   8:00 execution 1 voided (covered item)                          -> a CORRECTION obligation
   9:00 the client is reassigned to `rm2`  -> responsibility moves, not attribution
   Nov 23 onwards: Unable to Assess, reassessment, reminders, escalation, resume.

Business rules held throughout: PortfolioValue changes only through an RM-proposed, Admin-approved
review; no redemption step deducts anything; an Unable to Assess is never a review."""

from datetime import date, datetime

import pytest
import time_machine

from apps.clients import services as client_services
from apps.clients.models import PortfolioChange, PortfolioReview, PortfolioValue
from apps.core.timeutils import IST
from apps.crm import flows
from apps.crm.tests.test_flows import _txn
from apps.notifications.models import Notification, NotificationKind
from apps.org.models import Employee
from apps.org.tests.factories import EmployeeFactory
from apps.redemptions import portfolio_reminders as reminders
from apps.redemptions import portfolio_updates, services
from apps.redemptions.errors import DuplicateReference, RedemptionStateError
from apps.redemptions.models import PortfolioUpdateItem, RedemptionExecution, RedemptionRequest
from apps.redemptions.tests.exec_helpers import rec, verify, void
from apps.redemptions.tests.pu_helpers import (
    approve,
    at,
    draft_review,
    line,
    return_review,
    revise,
    submit,
)

pytestmark = pytest.mark.django_db
STAGE_ACTIONS = ("pu.followup_due_sent", "pu.reminder_sent", "pu.escalation_sent")


def ist(*parts):
    return datetime(*parts, tzinfo=IST)


class Story:
    """The lifecycle, one method per step. Steps are meant to be called in story order."""

    def __init__(self, client, rm_emp, rm2_emp, ops, admin, manager):
        self.client, self.rm_emp, self.rm2_emp = client, rm_emp, rm2_emp
        self.ops_a, self.ops_b, self.ops_c = ops
        self.admin, self.manager = admin, manager
        self.rm = rm_emp.user
        self.snapshots = []

    def snap(self, label):
        values = sorted(PortfolioValue.objects.values_list("metric", "amount"))
        self.snapshots.append((label, values, PortfolioChange.objects.count()))

    # -- execution lifecycle -------------------------------------------------------------------

    def verify_first(self):
        with at(0):
            self.request = services.create_request(
                actor=self.rm,
                client_id=self.client.pk,
                product_category="LUMPSUM_MF",
                requested_amount="100000",
            )
            self.request = services.approve(
                actor=self.ops_a,
                request_id=self.request.pk,
                version=self.request.version,
                approved_amount="100000",
            )
            self.first = verify(self.ops_c, rec(self.ops_b, self.request, "40000", "UTR LR-1"))
        self.item1 = PortfolioUpdateItem.objects.get(execution=self.first)
        self.obligation = self.item1.obligation
        self.snap("first verified")

    def verify_second(self):
        with at(0.5):
            self.second = verify(self.ops_c, rec(self.ops_b, self.request, "30000", "UTR LR-2"))
        self.item2 = PortfolioUpdateItem.objects.get(execution=self.second)
        self.snap("second verified")

    # -- reviews -------------------------------------------------------------------------------

    def review_without_fresh_declaration(self):
        with at(1):
            self.r1 = draft_review(
                self.rm, self.client, [(self.item1, "Call note 21 Nov")], lines=[line()]
            )
            submit(self.rm, self.r1)
        with at(2):
            return_review(self.r1)
        with at(3):
            revise(self.rm, self.r1)  # prefilled lines, but NO declaration is carried over
            submit(self.rm, self.r1)
        with at(4):
            approve(self.r1, self.admin)
        self.snap("R1 approved")

    def fresh_declaration_review(self):
        with at(5):
            self.r2 = draft_review(
                self.rm,
                self.client,
                [(self.item1, "Fresh note 22 Nov")],
                lines=[line(amount="4400000.00")],
            )
            submit(self.rm, self.r2)
        with at(6):
            approve(self.r2, self.admin)
        self.snap("R2 approved")

    # -- voids, reassignment ---------------------------------------------------------------------

    def void_second(self):
        with at(7):
            void(self.ops_b, self.second)
        self.snap("second voided")

    def void_first(self):
        with at(8):
            void(self.ops_b, self.first)
        self.correction = PortfolioUpdateItem.objects.get(execution=self.first, kind="CORRECTION")
        self.snap("first voided")

    def reassign(self):
        with at(9):
            client_services.reassign(
                actor=self.admin,
                client_id=self.client.pk,
                rm_id=self.rm2_emp.pk,
                reason="Territory change",
            )
        self.snap("reassigned")

    # -- Unable to Assess and the reminder schedule ----------------------------------------------

    def unable_twice(self):
        with time_machine.travel(ist(2026, 11, 23), tick=False):
            portfolio_updates.record_unable(
                actor=self.rm2_emp.user,
                obligation_id=self.correction.obligation_id,
                reason="Client abroad",
                next_followup_on=date(2026, 11, 25),
            )
            portfolio_updates.record_unable(
                actor=self.rm2_emp.user,
                obligation_id=self.correction.obligation_id,
                reason="Still abroad",
                next_followup_on=date(2026, 11, 30),
            )
        self.snap("unable")

    def run_reminders(self):
        self.sent = [
            reminders.run_portfolio_update_reminders(now=ist(*when))["sent"]
            for when in ((2026, 11, 30), (2026, 12, 3), (2026, 12, 8))
        ]

    def resume(self):
        with time_machine.travel(ist(2026, 12, 9), tick=False):
            portfolio_updates.resume_assessment(
                actor=self.rm2_emp.user, obligation_id=self.correction.obligation_id
            )
        self.snap("resumed")

    def report(self, **kwargs):
        with time_machine.travel(ist(2026, 12, 10), tick=False):
            return flows.report(
                self.admin, start_date=date(2026, 11, 6), end_date=date(2026, 11, 30), **kwargs
            )


@pytest.fixture
def story(settings, kyc_client, rm_emp, rm2_emp, ops_a, ops_b, ops_c, admin_user, make_user):
    settings.REDEMPTIONS_ENABLED = True
    settings.OUTFLOW_RECORDING_START = date(2026, 11, 6)
    manager = EmployeeFactory(
        user=make_user(email="story-manager@example.com"),
        email="story-manager@example.com",
        full_name="Manager Mona",
    )
    Employee.objects.filter(pk__in=[rm_emp.pk, rm2_emp.pk]).update(reporting_manager=manager)
    _txn(kyc_client, "LUMPSUM_MF", "500000", date(2026, 11, 10), verifier=admin_user)
    return Story(kyc_client, rm_emp, rm2_emp, (ops_a, ops_b, ops_c), admin_user, manager)


def _notes(user):
    return list(
        Notification.objects.filter(
            recipient=user, kind=NotificationKind.PORTFOLIO_UPDATE
        ).order_by("pk")
    )


def _events(obligation):
    return list(
        obligation.events.filter(action__in=STAGE_ACTIONS)
        .order_by("pk")
        .values_list("action", "stage_key")
    )


# --- 1. verification ------


def test_a_verified_execution_makes_exactly_one_obligation_and_item_and_notifies_the_rm(story):
    story.verify_first()
    item, obligation = story.item1, story.obligation
    assert story.request.status == "APPROVED" and story.first.status == "VERIFIED"
    assert (obligation.kind, obligation.status) == ("REDEMPTION_UPDATE", "OPEN")
    assert obligation.responsible_rm_id == story.rm_emp.pk
    assert (item.status, str(item.amount), item.reference) == ("PENDING", "40000.00", "UTR LR-1")
    assert item.frozen_rm_id == story.rm_emp.pk == story.request.rm_id
    assert PortfolioUpdateItem.objects.count() == 1
    notes = _notes(story.rm)
    assert len(notes) == 1 and "UTR LR-1" in notes[0].body
    assert PortfolioValue.objects.count() == 0  # the redemption is not a portfolio change


def test_duplicate_verification_reference_and_hook_calls_change_nothing(story):
    story.verify_first()
    before = (
        PortfolioUpdateItem.objects.count(),
        story.obligation.events.count(),
        Notification.objects.count(),
    )
    with at(0.1):
        with pytest.raises(RedemptionStateError):
            verify(story.ops_c, story.first)  # already verified
        with pytest.raises(DuplicateReference):
            rec(story.ops_b, story.request, "1000", "utr  lr-1")  # the same reference again
        again = portfolio_updates.on_execution_verified(actor=story.ops_c, execution=story.first)
    assert again.pk == story.item1.pk
    assert (
        PortfolioUpdateItem.objects.count(),
        story.obligation.events.count(),
        Notification.objects.count(),
    ) == before


def test_a_second_verified_execution_joins_the_same_obligation(story):
    story.verify_first()
    story.verify_second()
    assert story.item2.obligation_id == story.obligation.pk
    assert PortfolioUpdateItem.objects.count() == 2
    keys = [n.dedup_key.split(":")[2] for n in _notes(story.rm)]
    assert keys == ["open", f"item{story.item2.pk}"]


# --- 2. the review ------


def test_return_revision_and_resubmission_without_a_fresh_declaration_cover_nothing(story):
    story.verify_first()
    story.verify_second()
    story.review_without_fresh_declaration()
    for item in (story.item1, story.item2):
        item.refresh_from_db()
        assert item.status == "PENDING"
    assert PortfolioReview.objects.get(pk=story.r1.pk).status == "APPROVED"
    assert story.obligation.items.filter(status="COVERED").count() == 0


def test_a_fresh_declaration_and_admin_approval_cover_the_item(story):
    story.verify_first()
    story.verify_second()
    story.review_without_fresh_declaration()
    story.fresh_declaration_review()
    story.item1.refresh_from_db()
    story.item2.refresh_from_db()
    story.obligation.refresh_from_db()
    assert (story.item1.status, story.item1.covered_by_review_id) == ("COVERED", story.r2.pk)
    assert story.item2.status == "PENDING" and story.obligation.status == "OPEN"


# --- 3. voids ------


def test_a_void_before_coverage_voids_the_pending_item_and_resolves_the_obligation(story):
    story.verify_first()
    story.verify_second()
    story.review_without_fresh_declaration()
    story.fresh_declaration_review()
    story.void_second()
    story.item2.refresh_from_db()
    story.obligation.refresh_from_db()
    assert story.item2.status == "VOIDED" and story.item2.void_reason
    assert story.obligation.status == "RESOLVED" and story.obligation.closed_at is not None
    assert story.obligation.items.filter(status="PENDING").count() == 0


def test_a_void_after_coverage_opens_a_correction_and_rewrites_nothing_approved(story):
    story.verify_first()
    story.verify_second()
    story.review_without_fresh_declaration()
    story.fresh_declaration_review()
    story.void_second()
    review_before = (
        PortfolioReview.objects.filter(pk=story.r2.pk)
        .values("status", "decided_at", "decided_by", "version")
        .get()
    )
    values_before = story.snapshots[-1]
    story.void_first()
    story.item1.refresh_from_db()
    correction, obligation = story.correction, story.correction.obligation
    assert story.item1.status == "COVERED"  # history is untouched
    assert (obligation.kind, obligation.status) == ("CORRECTION", "OPEN")
    assert correction.original_item_id == story.item1.pk and correction.status == "PENDING"
    assert correction.basis_at == RedemptionExecution.objects.get(pk=story.first.pk).voided_at
    assert (
        PortfolioReview.objects.filter(pk=story.r2.pk)
        .values("status", "decided_at", "decided_by", "version")
        .get()
        == review_before
    )
    assert story.snapshots[-1][1:] == values_before[1:]  # no value, no change record moved


# --- 4. reassignment ------


def test_reassignment_moves_responsibility_but_never_the_frozen_rm(story):
    story.verify_first()
    story.verify_second()
    story.review_without_fresh_declaration()
    story.fresh_declaration_review()
    story.void_second()
    story.void_first()
    story.reassign()
    story.correction.obligation.refresh_from_db()
    assert story.correction.obligation.responsible_rm_id == story.rm2_emp.pk
    assert PortfolioUpdateItem.objects.get(pk=story.correction.pk).frozen_rm_id == story.rm_emp.pk
    assert RedemptionRequest.objects.get(pk=story.request.pk).rm_id == story.rm_emp.pk
    assert PortfolioUpdateItem.objects.get(pk=story.item1.pk).frozen_rm_id == story.rm_emp.pk
    event = story.correction.obligation.events.get(action="pu.responsibility_transferred")
    assert event.details["to_rm"] == story.rm2_emp.pk


# --- 5. Unable to Assess, reminders, escalation, resume ------


def _through_reassignment(story):
    story.verify_first()
    story.verify_second()
    story.review_without_fresh_declaration()
    story.fresh_declaration_review()
    story.void_second()
    story.void_first()
    story.reassign()


def test_unable_to_assess_is_not_a_review_and_can_be_reassessed_and_resumed(story):
    _through_reassignment(story)
    approved = PortfolioReview.objects.filter(status="APPROVED").count()
    story.unable_twice()
    obligation = story.correction.obligation
    obligation.refresh_from_db()
    assert obligation.status == "UNABLE" and obligation.unable_reason == "Still abroad"
    assert obligation.next_followup_on == date(2026, 11, 30) and obligation.closed_at is None
    assert obligation.events.filter(action="pu.unable").count() == 2  # every reassessment
    assert PortfolioReview.objects.filter(status="APPROVED").count() == approved  # not a review
    assert PortfolioUpdateItem.objects.get(pk=story.correction.pk).status == "PENDING"
    story.resume()
    obligation.refresh_from_db()
    assert obligation.status == "OPEN" and obligation.next_followup_on is None


def test_reminders_and_escalation_follow_the_follow_up_date(story):
    _through_reassignment(story)
    story.unable_twice()
    story.run_reminders()
    assert story.sent == [1, 1, 1]  # the follow-up, the 3-day reminder, the first escalation
    assert _events(story.correction.obligation) == [
        ("pu.followup_due_sent", "fu:2026-11-30"),
        ("pu.reminder_sent", "rm:3:2026-11-30"),
        ("pu.escalation_sent", "esc:1:2026-11-30"),
    ]
    managers = _notes(story.manager.user)  # package 9 also tells the manager of each unable
    assert len([n for n in managers if n.title.startswith("Escalation")]) == 1  # the escalation
    assert len([n for n in managers if n.title.startswith("Unable to assess")]) == 2
    rm2_titles = [n.title for n in _notes(story.rm2_emp.user)]
    assert any(t.startswith("Portfolio update follow-up due") for t in rm2_titles)
    assert any(t.startswith("Reminder") for t in rm2_titles)
    story.run_reminders()  # a retry records and sends nothing new
    assert len(_events(story.correction.obligation)) == 3


# --- 6. the ledger, as-of history and Net Flow ------


def test_the_ledger_as_of_history_and_net_flow_follow_the_lifecycle(story):
    story.verify_first()
    story.verify_second()
    story.review_without_fresh_declaration()
    story.fresh_declaration_review()
    story.void_second()
    story.void_first()

    def figures(**kwargs):
        body = story.report(**kwargs)
        return body["outflows"]["total"], body["outflows"]["count"], body["net_flow"]["value"]

    assert figures() == ("0", 0, "500000.00")  # both voided: nothing is current outflow
    assert figures(as_of=ist(2026, 11, 20, 12)) == ("70000.00", 2, "430000.00")
    assert figures(as_of=ist(2026, 11, 20, 17, 30)) == ("40000.00", 1, "460000.00")  # 2nd voided
    assert figures(as_of=ist(2026, 11, 20, 20)) == ("0", 0, "500000.00")  # both voided by then
    assert figures(as_of=ist(2026, 11, 20, 9, 59)) == ("0", 0, "500000.00")  # before verification
    ledger = story.report(as_of=ist(2026, 11, 20, 12))["outflows"]["transactions"]
    assert {(r["reference"], r["rm"]) for r in ledger} == {
        ("UTR LR-1", story.rm_emp.pk),
        ("UTR LR-2", story.rm_emp.pk),
    }  # the frozen RM
    assert story.report()["investment_inflows"]["total"] == "500000.00"  # the inflow side as ever


# --- 7. the portfolio ------


def test_portfolio_value_changes_only_through_the_rm_proposed_admin_approved_review(story):
    story.verify_first()
    story.verify_second()
    story.review_without_fresh_declaration()
    story.fresh_declaration_review()
    story.void_second()
    story.void_first()
    story.reassign()
    story.unable_twice()
    story.run_reminders()
    story.resume()
    by_label = {label: (values, changes) for label, values, changes in story.snapshots}
    for label in ("first verified", "second verified"):  # a redemption changes nothing
        assert by_label[label] == ([], 0), label
    assert by_label["R1 approved"][1] == 1 and by_label["R2 approved"][1] == 2
    approved_values = by_label["R2 approved"][0]
    assert [(m, str(a)) for m, a in approved_values] == [("AUM", "4400000.00")]
    for label in ("second voided", "first voided", "reassigned", "unable", "resumed"):
        assert by_label[label] == by_label["R2 approved"], label  # nothing after R2 moves it
    changes = list(PortfolioChange.objects.order_by("pk"))
    assert [str(c.new_amount) for c in changes] == ["4500000.00", "4400000.00"]
    assert all(c.actor_id == story.admin.pk for c in changes)  # applied by the Admin approval
    assert all(c.reason == "Client redeemed part of the holding" for c in changes)  # RM's reason
    assert not PortfolioValue.objects.exclude(metric="AUM").exists()
