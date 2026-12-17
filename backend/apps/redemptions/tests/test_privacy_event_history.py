"""Event-history privacy (Phase 5 final): who sees which fields of a request, an execution and a
portfolio-update obligation. The policy is enforced in the backend serializers (see
`apps.redemptions.privacy`): people by display name only, never a user / employee / recipient /
review / revision id, no raw event `details`, and the single-person exception visible only to the
Operations handlers and the holders of clients.view_all_clients."""

import json
from datetime import date, datetime, timedelta

import pytest

from apps.clients import services as client_services
from apps.core.timeutils import IST
from apps.org.models import Employee
from apps.org.tests.factories import EmployeeFactory
from apps.redemptions import portfolio_reminders, portfolio_updates
from apps.redemptions.models import PortfolioUpdateEvent, PortfolioUpdateObligation
from apps.redemptions.tests.test_operational_api import (  # noqa: F401  (fixtures and helpers)
    BASE,
    _act,
    _approved,
    _create,
    _record,
    _verified,
    enabled,
    hr_user,
    plain_user,
    readers,
)

pytestmark = pytest.mark.django_db
PU = "/api/v1/portfolio-updates"
EXCEPTION_REASON = "Only Operations member available today"
EXCEPTION_REFERENCE = "Roster entry 4 Nov"
# keys that carry an internal id or technical metadata: they must never appear anywhere
FORBIDDEN_KEYS = {
    "details",
    "covered_by_review",
    "basis_at",
    "frozen_rm",
    "initiated_by",
    "decided_by",
    "closed_by",
    "submitted_by",
    "verified_by",
    "voided_by",
    "recipient",
    "review",
    "revision",
    "revision_submitted_at",
    "original_item",
    "actor_id",
    "user",
    "employee",
    "responsible_rm_id",
    "snapshot_old",
    "snapshot_new",
    "eligible_count",
    "obligation_created",
    "client_old_rm",
    "from_rm",
    "to_rm",
}


def keys_of(value):
    """Every dictionary key anywhere in a JSON answer."""
    if isinstance(value, dict):
        for key, inner in value.items():
            yield key
            yield from keys_of(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from keys_of(inner)


def assert_no_internal_ids(body, who):
    leaked = FORBIDDEN_KEYS & set(keys_of(body))
    assert not leaked, (who, leaked)
    text = json.dumps(body)
    assert EXCEPTION_REASON not in text or who in GOVERNANCE, (who, "exception reason leaked")


GOVERNANCE = {"ops", "admin", "boss", "mis"}


@pytest.fixture
def api(client_for):
    return client_for


@pytest.fixture
def story(api, rm_emp, ops_a, ops_b, ops_c, kyc_client):  # noqa: F811
    """A request approved with a note by ops_a, one execution recorded AND verified by ops_a
    (two single-person exceptions), so the history holds exception rows."""
    created = _create(api, rm_emp.user, kyc_client).json()
    approved = _act(
        api,
        ops_a,
        "approve",
        created["id"],
        version=1,
        approved_amount="100000",
        note="Approved in full",
        decision_ref="DEC-77",
    )
    assert approved.status_code == 200, approved.json()
    ex = _record(api, ops_a, created["id"], ref="UTR PRIV-1").json()
    done = _act(
        api,
        ops_a,
        "verify",
        ex["id"],
        scope="executions",
        version=1,
        exception_reason=EXCEPTION_REASON,
        exception_reference=EXCEPTION_REFERENCE,
        note="Matches the statement",
    )
    assert done.status_code == 200, done.json()
    return {"request": created["id"], "execution": ex["id"]}


def viewers(rm_emp, ops_b, readers):  # noqa: F811
    return {"rm": rm_emp.user, "ops": ops_b, **readers}


def test_an_rm_sees_handler_names_and_business_reasons_but_no_exception_detail(
    api, rm_emp, ops_a, story
):
    for url in (f"requests/{story['request']}/", f"executions/{story['execution']}/"):
        res = api(rm_emp.user).get(f"{BASE}/{url}")
        assert res.status_code == 200
        body = res.json()
        events = body["events"]
        handler = ops_a.employee.full_name
        assert {e["actor"]["name"] for e in events} <= {handler, rm_emp.full_name}
        assert all(set(e["actor"]) == {"name"} for e in events)
        assert all(
            e["exception_kind"] == e["exception_reason"] == e["exception_reference"] == ""
            for e in events
        )
        assert "redemption.exception_noted" not in {e["action"] for e in events}
        text = json.dumps(body)
        assert EXCEPTION_REASON not in text and EXCEPTION_REFERENCE not in text
        assert_no_internal_ids(body, "rm")
    detail = api(rm_emp.user).get(f"{BASE}/requests/{story['request']}/").json()
    approved = next(e for e in detail["events"] if e["action"] == "redemption.approved")
    assert approved["reason"] == "Approved in full" and approved["reference"] == "DEC-77"
    assert approved["actor"] == {"name": ops_a.employee.full_name}
    assert detail["decided_by_name"] == ops_a.employee.full_name
    assert detail["initiated_by_name"] == rm_emp.full_name
    execution = api(rm_emp.user).get(f"{BASE}/executions/{story['execution']}/").json()
    verified = next(
        e for e in execution["events"] if e["action"] == "redemption.execution_verified"
    )
    assert verified["reason"] == "Matches the statement"
    assert execution["verified_by_name"] == ops_a.employee.full_name


def test_governance_readers_see_the_exception_only_within_their_existing_access(
    api,
    rm_emp,
    ops_b,
    readers,  # noqa: F811
    story,
):
    for name, user in {"ops": ops_b, **readers}.items():
        for url, kinds in (
            (f"requests/{story['request']}/", set()),
            (f"executions/{story['execution']}/", {"RECORDER_VERIFIER", "APPROVER_VERIFIER"}),
        ):
            body = api(user).get(f"{BASE}/{url}").json()
            events = body["events"]
            assert "redemption.exception_noted" in {e["action"] for e in events} or not kinds, name
            shown = {e["exception_kind"] for e in events if e["exception_kind"]}
            assert kinds <= shown, (name, shown)
            for e in events:
                if e["exception_kind"]:
                    assert e["exception_reason"] == EXCEPTION_REASON, name
                    assert e["exception_reference"] == EXCEPTION_REFERENCE, name
            assert_no_internal_ids(body, name)  # governance still never gets ids


def test_no_response_anywhere_carries_an_internal_id_or_raw_details(
    api,
    rm_emp,
    ops_b,
    readers,  # noqa: F811
    story,
):
    for name, user in viewers(rm_emp, ops_b, readers).items():
        c = api(user)
        for url in (
            "access/",
            "requests/",
            "executions/",
            f"requests/{story['request']}/",
            f"executions/{story['execution']}/",
        ):
            res = c.get(f"{BASE}/{url}")
            assert res.status_code == 200, (name, url)
            body = res.json()
            assert_no_internal_ids(body, name)
            for node in _nodes(body):  # every person is {"name": ...} only
                for key in ("rm", "actor"):
                    if key in node and isinstance(node[key], dict):
                        assert set(node[key]) == {"name"}, (name, url, key)


def _nodes(value):
    if isinstance(value, dict):
        yield value
        for inner in value.values():
            yield from _nodes(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _nodes(inner)


def test_list_and_detail_apply_identical_privacy_rules(  # noqa: F811
    api,
    rm_emp,
    ops_b,
    readers,
    story,
):
    for name, user in viewers(rm_emp, ops_b, readers).items():
        c = api(user)
        listed = c.get(f"{BASE}/requests/").json()["results"][0]
        detail = c.get(f"{BASE}/requests/{story['request']}/").json()
        assert {k: detail[k] for k in listed} == listed, name  # same fields, same values
        assert set(listed) <= set(detail), name
        row = c.get(f"{BASE}/executions/").json()["results"][0]
        full = c.get(f"{BASE}/executions/{story['execution']}/").json()
        assert {k: full[k] for k in row} == row, name
        nested = next(x for x in detail["executions"] if x["id"] == story["execution"])
        assert nested == row, name  # the execution nested in a request is the same row
        assert set(listed) == set(detail) - {"executions", "events"}, name


def test_unauthorized_callers_still_get_the_existing_404_and_403(
    api,
    rm2_emp,
    hr_user,  # noqa: F811
    plain_user,  # noqa: F811
    story,
    kyc_client,
):
    for user in (rm2_emp.user, hr_user, plain_user):
        c = api(user)
        assert c.get(f"{BASE}/requests/{story['request']}/").status_code == 404
        assert c.get(f"{BASE}/executions/{story['execution']}/").status_code == 404
        assert c.get(f"{BASE}/requests/").json()["count"] == 0
    assert _create(api, hr_user, kyc_client).status_code == 403
    assert (
        _act(
            api, rm2_emp.user, "cancel", story["request"], version=2, reason="Changed my mind"
        ).status_code
        == 404
    )


def test_the_action_hints_are_unchanged_by_the_privacy_policy(
    api,
    rm_emp,
    ops_a,
    ops_b,
    ops_c,
    readers,  # noqa: F811
    kyc_client,
):
    req = _approved(api, rm_emp, ops_a, kyc_client)
    hints = (
        "can_approve",
        "can_return",
        "can_reject",
        "can_resubmit",
        "can_cancel",
        "can_close",
        "can_record_execution",
    )
    handler = api(ops_b).get(f"{BASE}/requests/{req['id']}/").json()
    assert {h: handler[h] for h in hints} == {
        "can_approve": False,
        "can_return": False,
        "can_reject": False,
        "can_resubmit": False,
        "can_cancel": True,
        "can_close": True,
        "can_record_execution": True,
    }
    own = api(rm_emp.user).get(f"{BASE}/requests/{req['id']}/").json()
    assert not any(own[h] for h in hints)
    for user in readers.values():
        body = api(user).get(f"{BASE}/requests/{req['id']}/").json()
        assert not any(body[h] for h in hints)


# --- portfolio-update obligations -----------------------------------------------------------------


@pytest.fixture
def obligation_story(
    api,
    rm_emp,
    rm2_emp,
    ops_a,
    ops_b,
    ops_c,
    admin_user,
    make_user,  # noqa: F811
    kyc_client,
):
    manager = EmployeeFactory(
        user=make_user(email="priv-manager@example.com"),
        email="priv-manager@example.com",
        full_name="Manager Mona",
    )
    Employee.objects.filter(pk__in=[rm_emp.pk, rm2_emp.pk]).update(reporting_manager=manager)
    _verified(api, rm_emp, (ops_a, ops_b, ops_c), kyc_client, ref="UTR PRIV-PU")
    client_services.reassign(
        actor=admin_user, client_id=kyc_client.pk, rm_id=rm2_emp.pk, reason="Territory change"
    )
    obligation = PortfolioUpdateObligation.objects.get()
    portfolio_updates.record_unable(
        actor=rm2_emp.user,
        obligation_id=obligation.pk,
        reason="Client abroad",
        next_followup_on=date.today() + timedelta(days=10),
    )
    for when in ((2026, 12, 14), (2026, 12, 18), (2026, 12, 24)):
        portfolio_reminders.run_portfolio_update_reminders(now=datetime(*when, 10, 0, tzinfo=IST))
    # injected rows prove the allow-list: unknown keys and ids in raw details never come out
    PortfolioUpdateEvent.objects.create(
        obligation=obligation,
        action="pu.item_covered",
        reason="",
        details={
            "review": 991,
            "revision": 992,
            "revision_submitted_at": "2026-11-04T00:00:00Z",
            "basis_at": "2026-11-04T00:00:00Z",
            "internal_note": "TECHNICAL-SECRET",
        },
    )
    PortfolioUpdateEvent.objects.create(
        obligation=obligation,
        action="pu.escalation_sent",
        stage_key="esc:9:2026-12-30",
        details={
            "stage": "escalation",
            "number": 9,
            "recipient": 424242,
            "threshold_business_days": 7,
            "internal_note": "TECHNICAL-SECRET",
        },
    )
    return obligation, manager


def test_portfolio_update_events_are_allow_listed_and_name_people_not_ids(
    api,
    rm_emp,
    rm2_emp,
    ops_a,
    admin_user,
    readers,  # noqa: F811
    obligation_story,
):
    obligation, manager = obligation_story
    for name, user in {
        "responsible": rm2_emp.user,
        "manager": manager.user,
        "ops": ops_a,
        **readers,
    }.items():
        res = api(user).get(f"{PU}/{obligation.pk}/")
        assert res.status_code == 200, name
        body = res.json()
        text = json.dumps(body)
        assert "TECHNICAL-SECRET" not in text and "424242" not in text, name
        assert not ({"991", "992"} & set(text.replace('"', " ").replace(",", " ").split())), name
        leaked = FORBIDDEN_KEYS & set(keys_of(body))
        assert not leaked, (name, leaked)
        assert body["responsible_rm"] == {"name": rm2_emp.full_name}
        for item in body["items"]:
            assert "frozen_rm" not in item and "covered_by_review" not in item
            assert "basis_at" not in item
            assert item["frozen_rm_name"] == rm_emp.full_name  # attribution is shown by name
        for event in body["events"]:
            assert set(event) == {
                "id",
                "action",
                "stage_key",
                "from_status",
                "to_status",
                "reason",
                "reference",
                "actor_name",
                "outcome",
                "created_at",
            }
            assert "details" not in event and "actor" not in event
        by_action = {}
        for event in body["events"]:
            by_action.setdefault(event["action"], []).append(event)
        assert by_action["pu.responsibility_transferred"][0]["outcome"] == {
            "from_rm_name": rm_emp.full_name,
            "to_rm_name": rm2_emp.full_name,
        }
        assert by_action["pu.item_added"][0]["outcome"]["reference"] == "UTR PRIV-PU"
        assert set(by_action["pu.item_added"][0]["outcome"]) <= {
            "amount",
            "reference",
            "execution_date",
            "product_category",
        }
        unable = by_action["pu.unable"][0]
        assert unable["actor_name"] == rm2_emp.full_name and unable["reason"] == "Client abroad"
        assert set(unable["outcome"]) <= {
            "next_followup_on",
            "requested_followup_on",
            "moved_to_working_day",
        }
        covered = by_action["pu.item_covered"][0]
        assert covered["outcome"] is None  # review and revision ids are dropped entirely
        escalation = [e for e in body["events"] if e["action"] == "pu.escalation_sent"]
        assert escalation, "the reminder job should have escalated"
        for event in escalation:
            assert set(event["outcome"] or {}) <= {
                "stage",
                "number",
                "threshold_business_days",
                "business_days_elapsed",
                "anchor_date",
            }
        assert any(e["actor_name"] == "System" for e in escalation)  # the scheduled job


def test_the_portfolio_update_list_and_other_users_follow_the_same_policy(
    api,
    rm_emp,
    rm2_emp,
    hr_user,  # noqa: F811
    plain_user,  # noqa: F811
    readers,  # noqa: F811
    obligation_story,
):
    obligation, _ = obligation_story
    for user in (rm2_emp.user, *readers.values()):
        listed = api(user).get(f"{PU}/").json()["results"]
        assert listed and not (FORBIDDEN_KEYS & set(keys_of(listed)))
        assert listed[0]["responsible_rm"] == {"name": rm2_emp.full_name}
    # the frozen RM no longer owns it, and HR / employees never could: the existing 404s
    for user in (rm_emp.user, hr_user, plain_user):
        assert api(user).get(f"{PU}/{obligation.pk}/").status_code == 404
