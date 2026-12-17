"""Package 7: the operational request / execution API, end to end over HTTP.

The API only admits the caller and calls the existing services, so these tests check what the API
adds: the flag, the object-level visibility (404), the visible-but-forbidden (403), the stale and
conflicting transitions (409), the validation answers (400), the action hints, and that the
Package 2-4 hooks still fire exactly once when the API drives the lifecycle."""

from datetime import date

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts import roles
from apps.clients import services as client_services
from apps.clients.models import (
    Client,
    KycStatus,
    PortfolioChange,
    PortfolioReview,
    PortfolioValue,
)
from apps.crm import flows
from apps.notifications.models import Notification, NotificationKind
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.redemptions.models import (
    PortfolioUpdateItem,
    PortfolioUpdateObligation,
    RedemptionExecution,
    RedemptionRequest,
)
from apps.redemptions.tests.pu_helpers import approve, at, draft_review, line, submit

pytestmark = pytest.mark.django_db
BASE = "/api/v1/redemptions"


@pytest.fixture(autouse=True)
def enabled(settings, open_recording):
    settings.REDEMPTIONS_ENABLED = True


@pytest.fixture
def api(client_for):
    return client_for


@pytest.fixture
def hr_user(make_user):
    user = make_user(roles.HR, email="hr-redemption@example.com")
    EmployeeFactory(user=user, email=user.email, department=Department.objects.get(code="HR"))
    return user


@pytest.fixture
def plain_user(make_user):
    user = make_user(roles.EMPLOYEE, email="plain-redemption@example.com")
    EmployeeFactory(user=user, email=user.email, department=Department.objects.get(code="DM"))
    return user


def _create(api, user, client, **over):
    body = {"client": client.pk, "product_category": "LUMPSUM_MF", "requested_amount": "100000"}
    body.update(over)
    return api(user).post(f"{BASE}/requests/", body, format="json")


def _act(api, user, kind, pk, scope="requests", **body):
    return api(user).post(f"{BASE}/{scope}/{pk}/{kind}/", body, format="json")


def _approved(api, rm_emp, ops_a, kyc_client, amount="100000"):
    created = _create(api, rm_emp.user, kyc_client, requested_amount=amount).json()
    done = _act(
        api, ops_a, "approve", created["id"], version=created["version"], approved_amount=amount
    )
    assert done.status_code == 200, done.json()
    return done.json()


def _record(api, user, request_id, amount="40000", ref="UTR API-1", **over):
    body = {"amount": amount, "execution_date": timezone.localdate().isoformat(), "reference": ref}
    body.update(over)
    return api(user).post(f"{BASE}/requests/{request_id}/executions/", body, format="json")


def _verified(api, rm_emp, ops, kyc_client, ref="UTR API-1", amount="40000"):
    req = _approved(api, rm_emp, ops[0], kyc_client)
    ex = _record(api, ops[1], req["id"], amount=amount, ref=ref).json()
    done = _act(api, ops[2], "verify", ex["id"], scope="executions", version=ex["version"])
    assert done.status_code == 200, done.json()
    return req, done.json()


# --- the flag ------


def test_every_endpoint_is_a_404_while_the_flag_is_off(api, settings, rm_emp, ops_a, kyc_client):
    req = _approved(api, rm_emp, ops_a, kyc_client)
    settings.REDEMPTIONS_ENABLED = False
    for user in (rm_emp.user, ops_a):
        c = api(user)
        for url in ("access/", "requests/", f"requests/{req['id']}/", "executions/"):
            assert c.get(f"{BASE}/{url}").status_code == 404, url
        assert _create(api, user, kyc_client).status_code == 404
        res = _act(api, user, "approve", req["id"], version=1, approved_amount="1")
        assert res.status_code == 404
    assert RedemptionRequest.objects.count() == 1  # nothing changed


# --- creating and reading requests ------


def test_an_rm_creates_a_request_for_their_own_client(api, rm_emp, kyc_client):
    res = _create(api, rm_emp.user, kyc_client, note="Needs funds")
    assert res.status_code == 201
    body = res.json()
    assert (body["status"], body["source"], body["version"]) == ("SUBMITTED", "RM_REQUEST", 1)
    assert body["rm"] == {"name": rm_emp.full_name} and body["client"]["id"] == kyc_client.pk
    assert body["amounts"]["requested"] == "100000.00" and body["amounts"]["approved"] is None
    assert [e["action"] for e in body["events"]] == ["redemption.submitted"]
    assert body["events"][0]["actor"] == {"name": rm_emp.full_name}
    # hints: the initiator may cancel but not approve
    assert body["can_cancel"] and not body["can_approve"] and not body["can_record_execution"]


def test_creation_validation_and_eligibility(api, rm_emp, rm2_emp, kyc_client):
    bad = _create(api, rm_emp.user, kyc_client, requested_amount="-5")
    assert bad.status_code == 400 and "requested_amount" in bad.json()["fields"]
    assert _create(api, rm_emp.user, kyc_client, product_category="SIP").status_code == 400
    assert _create(api, rm_emp.user, kyc_client, source="OPS_ON_BEHALF").status_code == 400
    assert (
        _create(api, rm_emp.user, kyc_client, request_date="2999-01-01").status_code == 400
    )  # not in the future
    assert _create(api, rm2_emp.user, kyc_client).status_code == 404  # not their client
    Client.objects.filter(pk=kyc_client.pk).update(
        kyc_status=KycStatus.PENDING, kyc_completed_on=None
    )
    blocked = _create(api, rm_emp.user, kyc_client)
    assert blocked.status_code == 409 and blocked.json()["code"] == "kyc_not_verified"
    assert RedemptionRequest.objects.count() == 0


def test_operations_records_on_behalf_and_prior_authorization_is_required(api, ops_a, kyc_client):
    ok = _create(api, ops_a, kyc_client)
    assert ok.status_code == 201 and ok.json()["source"] == "OPS_ON_BEHALF"
    missing = _create(api, ops_a, kyc_client, source="OPS_RECORDED_EXECUTED")
    assert missing.status_code == 400 and "prior_auth_ref" in missing.json()["fields"]
    done = _create(
        api,
        ops_a,
        kyc_client,
        source="OPS_RECORDED_EXECUTED",
        prior_auth_ref="Email 2 Nov",
        prior_auth_date=timezone.localdate().isoformat(),
    )
    assert done.status_code == 201


def test_who_can_see_what(api, rm_emp, rm2_emp, ops_a, hr_user, plain_user, admin_user, kyc_client):
    req = _create(api, rm_emp.user, kyc_client).json()
    ex_req = _approved(api, rm_emp, ops_a, kyc_client)
    ex = _record(api, ops_a, ex_req["id"]).json()
    seen = {}
    for name, user in (
        ("rm", rm_emp.user),
        ("ops", ops_a),
        ("rm2", rm2_emp.user),
        ("hr", hr_user),
        ("plain", plain_user),
        ("admin", admin_user),
    ):
        c = api(user)
        seen[name] = (
            c.get(f"{BASE}/requests/").json()["count"],
            c.get(f"{BASE}/requests/{req['id']}/").status_code,
            c.get(f"{BASE}/executions/{ex['id']}/").status_code,
            c.get(f"{BASE}/executions/").json()["count"],
        )
    # Admin holds clients.view_all_clients: read-only access to everything (see the read-only tests)
    assert seen["rm"] == (2, 200, 200, 1) and seen["ops"] == (2, 200, 200, 1)
    assert seen["admin"] == (2, 200, 200, 1)
    for nobody in ("rm2", "hr", "plain"):  # no one else, and no existence leak
        assert seen[nobody] == (0, 404, 404, 0), nobody
    assert APIClient().get(f"{BASE}/requests/").status_code in (401, 403)


def test_a_non_rm_non_handler_cannot_create_and_the_access_endpoint_says_who_can(
    api, rm_emp, ops_a, hr_user, plain_user, kyc_client
):
    assert _create(api, hr_user, kyc_client).status_code == 403
    assert _create(api, plain_user, kyc_client).status_code == 403
    assert api(rm_emp.user).get(f"{BASE}/access/").json() == {
        "can_handle": False,
        "is_rm": True,
        "can_create": True,
        "can_view": True,
    }
    assert api(ops_a).get(f"{BASE}/access/").json()["can_handle"] is True
    assert api(hr_user).get(f"{BASE}/access/").json() == {
        "can_handle": False,
        "is_rm": False,
        "can_create": False,
        "can_view": False,
    }


def test_list_filters_pagination_and_bad_filters(api, rm_emp, ops_a, kyc_client):
    a = _create(api, rm_emp.user, kyc_client).json()
    _approved(api, rm_emp, ops_a, kyc_client)
    c = api(ops_a)
    assert c.get(f"{BASE}/requests/?status=SUBMITTED").json()["count"] == 1
    assert c.get(f"{BASE}/requests/?client={kyc_client.pk}").json()["count"] == 2
    assert c.get(f"{BASE}/requests/?status=NOPE").status_code == 400
    assert c.get(f"{BASE}/requests/?client=x").status_code == 400
    page = c.get(f"{BASE}/requests/").json()
    assert {"count", "next", "previous", "results"} <= set(page)
    assert page["results"][0]["id"] > a["id"]  # newest first


# --- the request lifecycle ------


def test_approval_needs_a_handler_and_a_current_version(api, rm_emp, ops_a, ops_b, kyc_client):
    req = _create(api, rm_emp.user, kyc_client).json()
    assert (
        _act(
            api, rm_emp.user, "approve", req["id"], version=1, approved_amount="100000"
        ).status_code
        == 403
    )  # visible, not a handler
    assert (
        _act(api, ops_a, "approve", req["id"], version=1, approved_amount="200000").status_code
        == 400
    )  # above the request
    assert (
        _act(api, ops_a, "approve", req["id"], version=7, approved_amount="100000").json()["code"]
        == "version_conflict"
    )
    done = _act(api, ops_a, "approve", req["id"], version=1, approved_amount="60000", note="Partly")
    assert done.status_code == 200
    body = done.json()
    assert (body["status"], body["amounts"]["approved"], body["version"]) == (
        "APPROVED",
        "60000.00",
        2,
    )
    assert body["decided_by_name"] == ops_a.employee.full_name
    assert body["can_record_execution"] is True
    again = _act(api, ops_b, "approve", req["id"], version=2, approved_amount="60000")
    assert again.status_code == 409 and again.json()["code"] == "redemption_invalid_state"
    stale = _act(api, ops_b, "approve", req["id"], version=1, approved_amount="60000")
    assert stale.status_code == 409 and stale.json()["code"] == "version_conflict"
    assert [
        e["action"] for e in api(ops_a).get(f"{BASE}/requests/{req['id']}/").json()["events"]
    ] == ["redemption.submitted", "redemption.approved"]


def test_a_handler_who_initiated_can_approve_only_with_a_recorded_exception(api, ops_a, kyc_client):
    req = _create(api, ops_a, kyc_client).json()
    refused = _act(api, ops_a, "approve", req["id"], version=1, approved_amount="100000")
    assert refused.status_code == 400 and refused.json()["code"] == "exception_required"
    done = _act(
        api,
        ops_a,
        "approve",
        req["id"],
        version=1,
        approved_amount="100000",
        exception_reason="Only Operations member on leave cover",
        exception_reference="Leave note 3 Nov",
    )
    assert done.status_code == 200
    kinds = [e["exception_kind"] for e in done.json()["events"]]
    assert kinds[-1] == "INITIATOR_APPROVER"


def test_return_resubmit_and_reject(api, rm_emp, rm2_emp, ops_a, kyc_client):
    req = _create(api, rm_emp.user, kyc_client).json()
    assert (
        _act(api, ops_a, "return", req["id"], version=1, reason="no").status_code == 400
    )  # reason too short
    returned = _act(api, ops_a, "return", req["id"], version=1, reason="Amount unclear")
    body = returned.json()
    assert body["status"] == "RETURNED" and body["decision_note"] == "Amount unclear"
    assert body["can_resubmit"] is False  # a handler did not initiate it
    assert _act(api, ops_a, "resubmit", req["id"], version=2).status_code == 403
    assert _act(api, rm2_emp.user, "resubmit", req["id"], version=2).status_code == 404
    again = _act(
        api,
        rm_emp.user,
        "resubmit",
        req["id"],
        version=2,
        requested_amount="80000",
        note="Corrected",
    )
    assert again.status_code == 200
    body = again.json()
    assert (body["status"], body["amounts"]["requested"]) == ("SUBMITTED", "80000.00")
    final = _act(api, ops_a, "reject", req["id"], version=3, reason="Not allowed by mandate")
    assert final.json()["status"] == "REJECTED"
    for kind, extra in (
        ("approve", {"approved_amount": "1"}),
        ("return", {"reason": "retry it"}),
        ("cancel", {"reason": "changed my mind"}),
    ):
        res = _act(api, ops_a, kind, req["id"], version=4, **extra)
        assert res.status_code == 409 and res.json()["code"] == "redemption_invalid_state", kind


def test_cancel_and_close_rules(api, rm_emp, rm2_emp, ops_a, ops_b, ops_c, kyc_client):
    pending = _create(api, rm_emp.user, kyc_client).json()
    assert (
        _act(api, rm2_emp.user, "cancel", pending["id"], version=1, reason="not mine").status_code
        == 404
    )
    assert _act(api, rm_emp.user, "cancel", pending["id"], version=1, reason="x").status_code == 400
    cancelled = _act(
        api, rm_emp.user, "cancel", pending["id"], version=1, reason="Client changed mind"
    )
    assert cancelled.json()["status"] == "CANCELLED"
    # approved: only a handler cancels, and not once an execution is recorded
    approved = _approved(api, rm_emp, ops_a, kyc_client)
    assert (
        _act(
            api, rm_emp.user, "cancel", approved["id"], version=2, reason="Changed my mind"
        ).status_code
        == 403
    )
    assert (
        _act(
            api, rm_emp.user, "close", approved["id"], version=2, reason="Done for now"
        ).status_code
        == 403
    )
    ex = _record(api, ops_b, approved["id"]).json()
    blocked = _act(api, ops_a, "cancel", approved["id"], version=2, reason="Cancelling anyway")
    assert blocked.status_code == 409 and blocked.json()["code"] == (
        "cancel_blocked_active_executions"
    )
    blocked = _act(api, ops_a, "close", approved["id"], version=2, reason="Closing anyway")
    assert blocked.status_code == 409 and blocked.json()["code"] == (
        "close_blocked_pending_executions"
    )
    _act(api, ops_c, "verify", ex["id"], scope="executions", version=ex["version"])
    closed = _act(api, ops_a, "close", approved["id"], version=2, reason="Rest not needed")
    body = closed.json()
    assert body["status"] == "CLOSED" and body["amounts"]["verified"] == "40000.00"
    assert body["can_close"] is False and body["can_record_execution"] is False


def test_the_action_hints_follow_the_status_and_the_caller(api, rm_emp, ops_a, kyc_client):
    req = _create(api, rm_emp.user, kyc_client).json()
    as_ops = api(ops_a).get(f"{BASE}/requests/{req['id']}/").json()
    assert (
        as_ops["can_approve"],
        as_ops["can_return"],
        as_ops["can_reject"],
        as_ops["can_cancel"],
        as_ops["can_close"],
        as_ops["can_resubmit"],
    ) == (True, True, True, True, False, False)
    done = _approved(api, rm_emp, ops_a, kyc_client)
    as_ops = api(ops_a).get(f"{BASE}/requests/{done['id']}/").json()
    assert as_ops["can_record_execution"] and as_ops["can_close"] and as_ops["can_cancel"]
    assert not as_ops["can_approve"]
    as_rm = api(rm_emp.user).get(f"{BASE}/requests/{done['id']}/").json()
    assert not any(
        as_rm[k] for k in ("can_approve", "can_cancel", "can_close", "can_record_execution")
    )


# --- executions ------


def test_record_an_execution_and_its_protections(api, rm_emp, rm2_emp, ops_a, ops_b, kyc_client):
    submitted = _create(api, rm_emp.user, kyc_client).json()
    assert _record(api, ops_a, submitted["id"]).status_code == 409  # not approved yet
    req = _approved(api, rm_emp, ops_a, kyc_client)
    assert _record(api, rm_emp.user, req["id"]).status_code == 403  # visible, not a handler
    assert _record(api, rm2_emp.user, req["id"]).status_code == 404
    res = _record(api, ops_b, req["id"], amount="40000", ref="UTR  api-1")
    assert res.status_code == 201
    body = res.json()
    assert (body["status"], body["amount"], body["reference"], body["version"]) == (
        "RECORDED",
        "40000.00",
        "UTR api-1",
        1,
    )
    assert body["can_verify"] and body["can_reject"] and not body["can_void"]
    assert [e["action"] for e in body["events"]] == ["redemption.execution_recorded"]
    dup = _record(api, ops_b, req["id"], amount="1000", ref="utr API-1")
    assert dup.status_code == 409 and dup.json()["code"] == "duplicate_reference"
    over = _record(api, ops_b, req["id"], amount="70000", ref="UTR API-2")
    assert over.status_code == 409 and over.json()["code"] == "amount_exceeds_approved"
    for field, value in (
        ("amount", "0"),
        ("amount", "1.234"),
        ("reference", ""),
        ("reference", "bad*ref"),
        ("execution_date", "2999-01-01"),
        ("execution_date", "2019-12-31"),
    ):
        res = _record(api, ops_b, req["id"], ref="UTR API-3", **{field: value})
        assert res.status_code == 400, (field, value)
    assert RedemptionExecution.objects.count() == 1
    detail = api(ops_b).get(f"{BASE}/requests/{req['id']}/").json()
    assert detail["amounts"]["reserved"] == "40000.00" and detail["amounts"]["remaining"] == (
        "60000.00"
    )
    assert [x["id"] for x in detail["executions"]] == [body["id"]]


def test_verification_creates_exactly_one_obligation_item_and_notification(
    api, rm_emp, ops_a, ops_b, ops_c, kyc_client
):
    req = _approved(api, rm_emp, ops_a, kyc_client)
    ex = _record(api, ops_b, req["id"]).json()
    assert (
        _act(api, rm_emp.user, "verify", ex["id"], scope="executions", version=1).status_code == 403
    )
    assert not PortfolioUpdateObligation.objects.exists()  # recording alone obliges nothing
    stale = _act(api, ops_c, "verify", ex["id"], scope="executions", version=9)
    assert stale.status_code == 409 and stale.json()["code"] == "version_conflict"
    done = _act(api, ops_c, "verify", ex["id"], scope="executions", version=1)
    body = done.json()
    assert done.status_code == 200 and body["status"] == "VERIFIED" and body["can_void"]
    assert body["verified_by_name"] == ops_c.employee.full_name and body["version"] == 2
    again = _act(api, ops_c, "verify", ex["id"], scope="executions", version=2)
    assert again.status_code == 409 and again.json()["code"] == "redemption_invalid_state"
    assert PortfolioUpdateObligation.objects.count() == 1
    item = PortfolioUpdateItem.objects.get()
    assert (item.status, item.execution_id, item.frozen_rm_id) == ("PENDING", ex["id"], rm_emp.pk)
    note = Notification.objects.filter(kind=NotificationKind.PORTFOLIO_UPDATE)
    assert note.count() == 1 and note.get().recipient_id == rm_emp.user.pk
    assert not PortfolioValue.objects.exists()  # a redemption never deducts from the portfolio
    assert not PortfolioChange.objects.exists()


def test_reject_and_void_need_reasons_and_leave_the_history(
    api, rm_emp, ops_a, ops_b, ops_c, kyc_client
):
    req = _approved(api, rm_emp, ops_a, kyc_client)
    first = _record(api, ops_b, req["id"], ref="UTR R-1").json()
    assert (
        _act(
            api, ops_c, "reject", first["id"], scope="executions", version=1, reason="no"
        ).status_code
        == 400
    )
    rejected = _act(
        api,
        ops_c,
        "reject",
        first["id"],
        scope="executions",
        version=1,
        reason="Statement does not match",
    )
    assert rejected.json()["status"] == "REJECTED"
    assert not PortfolioUpdateObligation.objects.exists()  # a rejection is never outflow
    # the reference and the amount are released
    second = _record(api, ops_b, req["id"], ref="UTR R-1", amount="100000").json()
    verified = _act(api, ops_c, "verify", second["id"], scope="executions", version=1).json()
    short = _act(
        api,
        ops_a,
        "void",
        verified["id"],
        scope="executions",
        version=verified["version"],
        reason="too short",
    )
    assert short.status_code == 400
    assert (
        _act(
            api,
            rm_emp.user,
            "void",
            verified["id"],
            scope="executions",
            version=verified["version"],
            reason="Wrong folio number used",
        ).status_code
        == 403
    )
    voided = _act(
        api,
        ops_a,
        "void",
        verified["id"],
        scope="executions",
        version=verified["version"],
        reason="Wrong folio number used",
    )
    body = voided.json()
    assert body["status"] == "VOIDED" and body["void_reason"] == "Wrong folio number used"
    assert [e["action"] for e in body["events"]] == [
        "redemption.execution_recorded",
        "redemption.execution_verified",
        "redemption.execution_voided",
    ]
    item = PortfolioUpdateItem.objects.get()
    assert item.status == "VOIDED"  # before coverage: the pending item is voided
    assert PortfolioUpdateObligation.objects.get().status == "CANCELLED"
    again = _act(
        api,
        ops_a,
        "void",
        verified["id"],
        scope="executions",
        version=body["version"],
        reason="Wrong folio number used",
    )
    assert again.status_code == 409


def test_the_recorder_may_verify_only_as_a_recorded_exception(api, rm_emp, ops_a, kyc_client):
    req = _approved(api, rm_emp, ops_a, kyc_client)
    ex = _record(api, ops_a, req["id"]).json()  # ops_a approved and recorded
    refused = _act(api, ops_a, "verify", ex["id"], scope="executions", version=1)
    assert refused.status_code == 400 and refused.json()["code"] == "exception_required"
    done = _act(
        api,
        ops_a,
        "verify",
        ex["id"],
        scope="executions",
        version=1,
        exception_reason="No other handler available today",
        exception_reference="Roster 3 Nov",
    )
    assert done.status_code == 200
    kinds = {e["exception_kind"] for e in done.json()["events"]}
    assert {"RECORDER_VERIFIER", "APPROVER_VERIFIER"} <= kinds


# --- reassignment, frozen RM, the Package 3 and 4 integrations ------


def test_reassignment_keeps_the_frozen_rm_and_moves_responsibility(
    api, rm_emp, rm2_emp, ops_a, ops_b, ops_c, admin_user, kyc_client
):
    req, ex = _verified(api, rm_emp, (ops_a, ops_b, ops_c), kyc_client)
    client_services.reassign(
        actor=admin_user, client_id=kyc_client.pk, rm_id=rm2_emp.pk, reason="Territory change"
    )
    obligation = PortfolioUpdateObligation.objects.get()
    assert obligation.responsible_rm_id == rm2_emp.pk  # current responsibility moved
    assert PortfolioUpdateItem.objects.get().frozen_rm_id == rm_emp.pk  # attribution did not
    stored = RedemptionRequest.objects.get(pk=req["id"])
    assert stored.rm_id == rm_emp.pk
    # the frozen RM and Operations keep reading it; the new RM is not given the request
    assert api(rm_emp.user).get(f"{BASE}/requests/{req['id']}/").status_code == 200
    assert api(rm2_emp.user).get(f"{BASE}/requests/{req['id']}/").status_code == 404
    assert api(ops_a).get(f"{BASE}/requests/{req['id']}/").json()["rm"] == {
        "name": rm_emp.full_name
    }
    # ... but the new RM sees the obligation (current responsibility, Package 3)
    assert api(rm2_emp.user).get("/api/v1/portfolio-updates/").json()["count"] == 1


def test_outflow_and_net_flow_follow_verification_and_void_through_the_api(
    api, rm_emp, ops_a, ops_b, ops_c, admin_user, kyc_client
):
    today = date.today()

    def outflow():
        body = flows.report(admin_user, start_date=today, end_date=today)
        return body["outflows"]["total"], body["outflows"]["count"]

    req = _approved(api, rm_emp, ops_a, kyc_client)
    ex = _record(api, ops_b, req["id"]).json()
    assert outflow() == ("0", 0)  # recorded is not outflow
    verified = _act(api, ops_c, "verify", ex["id"], scope="executions", version=1).json()
    assert outflow() == ("40000.00", 1)
    _act(
        api,
        ops_a,
        "void",
        verified["id"],
        scope="executions",
        version=verified["version"],
        reason="Wrong folio number used",
    )
    assert outflow() == ("0", 0)  # a void stops it counting from now on


def test_a_second_verified_execution_joins_the_same_obligation(
    api, rm_emp, ops_a, ops_b, ops_c, kyc_client
):
    req = _approved(api, rm_emp, ops_a, kyc_client)
    for ref, amount in (("UTR T-1", "30000"), ("UTR T-2", "20000")):
        ex = _record(api, ops_b, req["id"], amount=amount, ref=ref).json()
        _act(api, ops_c, "verify", ex["id"], scope="executions", version=1)
    assert PortfolioUpdateObligation.objects.count() == 1
    assert PortfolioUpdateItem.objects.count() == 2
    rows = api(ops_a).get(f"{BASE}/executions/?request={req['id']}&status=VERIFIED").json()
    assert rows["count"] == 2
    assert api(ops_a).get(f"{BASE}/executions/?status=BAD").status_code == 400
    waiting = api(ops_a).get(f"{BASE}/requests/?awaiting_verification=1").json()
    assert waiting["count"] == 0


# --- read-only access for the holders of clients.view_all_clients (Admin, Boss, MIS) -------------


@pytest.fixture
def readers(make_user, admin_user):
    boss = make_user(roles.BOSS, email="boss-redemption@example.com")
    mis = make_user(roles.MIS_EXECUTIVE, email="mis-redemption@example.com")
    return {"admin": admin_user, "boss": boss, "mis": mis}


def _no_hints(body):
    return not any(v for k, v in body.items() if k.startswith("can_"))


def test_the_view_all_roles_can_read_requests_and_executions(
    api, rm_emp, ops_a, ops_b, ops_c, readers, kyc_client
):
    req, ex = _verified(api, rm_emp, (ops_a, ops_b, ops_c), kyc_client)
    for name, user in readers.items():
        assert user.has_perm("clients.view_all_clients"), name
        c = api(user)
        listing = c.get(f"{BASE}/requests/").json()
        assert listing["count"] == 1 and listing["results"][0]["id"] == req["id"], name
        detail = c.get(f"{BASE}/requests/{req['id']}/")
        assert detail.status_code == 200, name
        body = detail.json()
        assert body["events"][0]["action"] == "redemption.submitted"
        assert [x["id"] for x in body["executions"]] == [ex["id"]]
        assert c.get(f"{BASE}/executions/").json()["count"] == 1, name
        edetail = c.get(f"{BASE}/executions/{ex['id']}/")
        assert edetail.status_code == 200 and edetail.json()["events"], name
        assert c.get(f"{BASE}/access/").json() == {
            "can_handle": False,
            "is_rm": False,
            "can_create": False,
            "can_view": True,
        }


def test_the_view_all_roles_cannot_perform_any_operation_and_see_no_action_hints(
    api, rm_emp, ops_a, ops_b, ops_c, readers, kyc_client
):
    submitted = _create(api, rm_emp.user, kyc_client).json()
    approved = _approved(api, rm_emp, ops_a, kyc_client)
    recorded = _record(api, ops_b, approved["id"], ref="UTR RO-1").json()
    verified_req = _approved(api, rm_emp, ops_a, kyc_client)
    to_void = _record(api, ops_b, verified_req["id"], ref="UTR RO-2").json()
    to_void = _act(api, ops_c, "verify", to_void["id"], scope="executions", version=1).json()

    def state():
        return (
            list(RedemptionRequest.objects.values_list("id", "version", "status")),
            list(RedemptionExecution.objects.values_list("id", "version", "status")),
        )

    before = state()
    for name, user in readers.items():
        c = api(user)
        assert _create(api, user, kyc_client).status_code == 403, name
        attempts = [
            ("approve", "requests", submitted["id"], 1, {"approved_amount": "1000"}),
            ("return", "requests", submitted["id"], 1, {"reason": "Not enough detail"}),
            ("reject", "requests", submitted["id"], 1, {"reason": "Not enough detail"}),
            ("resubmit", "requests", submitted["id"], 1, {}),
            ("cancel", "requests", submitted["id"], 1, {"reason": "Changed my mind"}),
            ("close", "requests", approved["id"], 2, {"reason": "Rest not needed"}),
            ("verify", "executions", recorded["id"], 1, {}),
            ("reject", "executions", recorded["id"], 1, {"reason": "Statement mismatch"}),
            (
                "void",
                "executions",
                to_void["id"],
                to_void["version"],
                {"reason": "Wrong folio number used"},
            ),
        ]
        for kind, scope, pk, version, extra in attempts:
            res = _act(api, user, kind, pk, scope=scope, version=version, **extra)
            assert res.status_code == 403, (name, kind, res.json())
        assert _record(api, user, approved["id"], ref="UTR RO-3").status_code == 403, name
        for url in (
            f"requests/{submitted['id']}/",
            f"requests/{approved['id']}/",
            f"requests/{verified_req['id']}/",
        ):
            body = c.get(f"{BASE}/{url}").json()
            assert _no_hints(body) and all(_no_hints(e) for e in body["executions"]), (name, url)
        for scope in ("requests", "executions"):
            assert all(_no_hints(r) for r in c.get(f"{BASE}/{scope}/").json()["results"])
        assert _no_hints(c.get(f"{BASE}/executions/{to_void['id']}/").json())
    assert state() == before  # nothing changed


def test_hr_and_employees_stay_denied_and_an_unrelated_rm_sees_nothing_of_another_rm(
    api, rm_emp, rm2_emp, ops_a, ops_b, ops_c, hr_user, plain_user, kyc_client
):
    req, ex = _verified(api, rm_emp, (ops_a, ops_b, ops_c), kyc_client)
    for user in (hr_user, plain_user, rm2_emp.user):
        c = api(user)
        assert c.get(f"{BASE}/requests/").json()["count"] == 0
        assert c.get(f"{BASE}/executions/").json()["count"] == 0
        assert c.get(f"{BASE}/requests/{req['id']}/").status_code == 404
        assert c.get(f"{BASE}/executions/{ex['id']}/").status_code == 404
        assert (
            _act(api, user, "cancel", req["id"], version=2, reason="Changed my mind").status_code
            == 404
        )  # no existence leak
        assert (
            _act(
                api,
                user,
                "void",
                ex["id"],
                scope="executions",
                version=2,
                reason="Wrong folio number used",
            ).status_code
            == 404
        )
    assert api(hr_user).get(f"{BASE}/access/").json()["can_view"] is False
    assert api(plain_user).get(f"{BASE}/access/").json()["can_view"] is False
    assert api(rm2_emp.user).get(f"{BASE}/access/").json()["can_view"] is True  # an RM: own only


def test_a_void_after_coverage_opens_a_correction_through_the_api(
    api, rm_emp, ops_a, ops_b, ops_c, admin_user, kyc_client
):
    with at(0):  # every API call runs at the story's own clock, so the sessions stay valid
        req, ex = _verified(api, rm_emp, (ops_a, ops_b, ops_c), kyc_client, ref="UTR COV-1")
    item = PortfolioUpdateItem.objects.get()
    with at(1):
        review = draft_review(
            rm_emp.user, kyc_client, [(item, "Call note 21 Nov")], lines=[line(amount="4400000.00")]
        )
        submit(rm_emp.user, review)
    with at(2):
        approve(review, admin_user)
    item.refresh_from_db()
    assert item.status == "COVERED"
    values = sorted(PortfolioValue.objects.values_list("metric", "amount"))
    changes = PortfolioChange.objects.count()
    decided = PortfolioReview.objects.filter(pk=review.pk).values("status", "decided_at").get()
    with at(3):
        voided = _act(
            api,
            ops_a,
            "void",
            ex["id"],
            scope="executions",
            version=ex["version"],
            reason="Verified against the wrong folio",
        )
        assert voided.status_code == 200 and voided.json()["status"] == "VOIDED"
        again = _act(
            api,
            ops_a,
            "void",
            ex["id"],
            scope="executions",
            version=voided.json()["version"],
            reason="Verified against the wrong folio",
        )
        assert again.status_code == 409
    item.refresh_from_db()
    assert item.status == "COVERED"  # history is untouched
    correction = PortfolioUpdateItem.objects.get(execution_id=ex["id"], kind="CORRECTION")
    assert correction.status == "PENDING" and correction.original_item_id == item.pk
    assert correction.obligation.kind == "CORRECTION" and correction.obligation.status == "OPEN"
    assert PortfolioUpdateItem.objects.filter(execution_id=ex["id"]).count() == 2
    assert PortfolioUpdateObligation.objects.filter(kind="CORRECTION").count() == 1
    assert (
        PortfolioReview.objects.filter(pk=review.pk).values("status", "decided_at").get() == decided
    )  # the approved review is not modified
    assert sorted(PortfolioValue.objects.values_list("metric", "amount")) == values
    assert PortfolioChange.objects.count() == changes  # no automatic deduction or change
