"""Migration 0003 at the raw database level: the event-link rule and the deferred (commit-time)
independence rules. Each case runs raw ORM / SQL, then forces the deferred checks to run now."""

from datetime import timedelta

import pytest
from django.db import connection, transaction
from django.utils import timezone

from apps.accounts import roles
from apps.accounts.tests.factories import UserFactory
from apps.redemptions.models import (
    RedemptionExecution,
    RedemptionExecutionEvent,
    RedemptionRequest,
    RedemptionRequestEvent,
)
from apps.redemptions.tests.support import (
    approved_request,
    new_execution,
    new_request,
)

pytestmark = pytest.mark.django_db
NOW = "2026-11-02T10:00:00Z"
EXC = {
    "exception_reason": "A long enough reason here",
    "exception_reference": "Ref",
    "eligible_count": 1,
}


@pytest.fixture
def ops(make_user):
    return make_user(roles.EMPLOYEE, email="ops-0003@example.com")


def check_now():
    with connection.cursor() as cur:
        cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
        cur.execute("SET CONSTRAINTS ALL DEFERRED")


def refused_at_commit(statements, match):
    with pytest.raises(Exception, match=match):
        with transaction.atomic():
            statements()
            check_now()


def accepted_at_commit(statements):
    with transaction.atomic():
        statements()
        check_now()


def _event(ex, request, kind, actor):
    return RedemptionExecutionEvent.objects.create(
        execution=ex,
        request=request,
        action="redemption.test",
        actor=actor,
        exception_kind=kind,
        **EXC,
    )


def test_an_execution_event_must_name_the_request_of_its_execution(client_obj, rm_emp, ops):
    one = approved_request(client_obj, rm_emp, ops)
    other = approved_request(client_obj, rm_emp, ops)
    ex = new_execution(one, ops)
    with pytest.raises(Exception, match="does not match the request"):
        with transaction.atomic():
            RedemptionExecutionEvent.objects.create(
                execution=ex, request=other, action="redemption.test", actor=ops
            )
    assert RedemptionExecutionEvent.objects.create(
        execution=ex, request=one, action="redemption.test", actor=ops
    ).pk


@pytest.mark.parametrize(
    "field, kind, match",
    [
        ("submitted", "RECORDER_VERIFIER", "recorder decided their own"),
        ("approver", "APPROVER_VERIFIER", "approver decided an execution"),
    ],
)
@pytest.mark.parametrize("status", ["VERIFIED", "REJECTED"])
def test_a_decision_by_the_recorder_or_the_approver_needs_its_exception_event(
    client_obj, rm_emp, ops, field, kind, match, status
):
    approver = UserFactory()
    req = approved_request(client_obj, rm_emp, ops, decider=approver)
    ex = new_execution(req, ops)
    decider = ops if field == "submitted" else approver
    note = "Reason given" if status == "REJECTED" else ""

    def decide():
        RedemptionExecution.objects.filter(pk=ex.pk).update(
            status=status, verified_by=decider, verified_at=NOW, decision_note=note
        )

    refused_at_commit(decide, match)
    accepted_at_commit(lambda: (decide(), _event(ex, req, kind, decider)))


def test_a_decision_by_someone_else_needs_no_event(client_obj, rm_emp, ops):
    req = approved_request(client_obj, rm_emp, ops)
    ex = new_execution(req, ops)
    accepted_at_commit(
        lambda: RedemptionExecution.objects.filter(pk=ex.pk).update(
            status="VERIFIED", verified_by=UserFactory(), verified_at=NOW
        )
    )


def test_a_void_by_the_verifier_needs_its_exception_event(client_obj, rm_emp, ops):
    req = approved_request(client_obj, rm_emp, ops)
    verifier = UserFactory()
    ex = new_execution(req, ops)
    RedemptionExecution.objects.filter(pk=ex.pk).update(
        status="VERIFIED", verified_by=verifier, verified_at=NOW
    )

    def void_it(voider):
        return lambda: RedemptionExecution.objects.filter(pk=ex.pk).update(
            status="VOIDED", voided_by=voider, voided_at=NOW, void_reason="Reason given here"
        )

    refused_at_commit(void_it(verifier), "verifier voided their own")
    accepted_at_commit(void_it(UserFactory()))  # someone else: no event needed
    ex2 = new_execution(req, ops, ref="UTR 2002")
    RedemptionExecution.objects.filter(pk=ex2.pk).update(
        status="VERIFIED", verified_by=verifier, verified_at=NOW
    )
    accepted_at_commit(
        lambda: (
            RedemptionExecution.objects.filter(pk=ex2.pk).update(
                status="VOIDED", voided_by=verifier, voided_at=NOW, void_reason="Reason given here"
            ),
            _event(ex2, req, "VERIFIER_VOIDER", verifier),
        )
    )


def test_a_request_approved_by_its_initiator_needs_the_initiator_approver_event(
    client_obj, rm_emp, ops
):
    req = new_request(client_obj, rm_emp, ops, source="OPS_ON_BEHALF")

    def approve_self():
        RedemptionRequest.objects.filter(pk=req.pk).update(
            status="APPROVED",
            approved_amount=req.requested_amount,
            decided_by=ops,
            decided_at=timezone.now() - timedelta(minutes=1),
            decision_note="ok",
        )

    refused_at_commit(approve_self, "initiator approved their own")
    accepted_at_commit(
        lambda: (
            approve_self(),
            RedemptionRequestEvent.objects.create(
                request=req,
                action="redemption.approved",
                actor=ops,
                exception_kind="INITIATOR_APPROVER",
                **EXC,
            ),
        )
    )


def test_the_new_guards_are_installed():
    with connection.cursor() as cur:
        cur.execute(
            "SELECT tgname, tgdeferrable, tginitdeferred FROM pg_trigger "
            "WHERE tgname LIKE 'redemptions_%' AND NOT tgisinternal ORDER BY 1"
        )
        found = {name: (deferrable, deferred) for name, deferrable, deferred in cur.fetchall()}
    assert "redemptions_execution_event_link" in found
    for name in ("redemptions_execution_independence", "redemptions_request_independence"):
        assert found[name] == (True, True)  # deferrable and initially deferred (commit time)
