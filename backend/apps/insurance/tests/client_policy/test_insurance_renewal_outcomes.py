"""Insurance company in policy views (Requirement 1) and the renewal outcome workflow
(Requirement 2, 3 Nov 2026): Renewed / Pending / Declined, kept separate from the lifecycle
status. A decline needs a reason, records who and when in append-only history, creates no term
and is never counted as renewed."""

import pytest
from django.db import IntegrityError, transaction

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.insurance.models import InsurancePolicyEvent, InsurancePolicyTerm

from .support import COMPANIES, POLICIES, SUMMARY, client_reached

pytestmark = pytest.mark.django_db


def _renew(ins_client, policy, **overrides):
    body = {
        "version": policy["version"],
        "premium_amount": "26,500",
        "premium_frequency": "ANNUAL",
        "start_date": "2027-01-01",
        "expiry_date": "2027-12-31",
    }
    body.update(overrides)
    return ins_client.post(f"{POLICIES}{policy['id']}/renew/", body, format="json")


def _decide(ins_client, policy_id, decision, version, reason="Client moved to another insurer"):
    if decision == "decline":
        client_reached(policy_id)  # a decline needs a documented contact (7 Dec 2026)
    body = {"version": version}
    if reason is not None:
        body["reason"] = reason
    return ins_client.post(f"{POLICIES}{policy_id}/{decision}-renewal/", body, format="json")


# --- Requirement 1: insurance company name --------------------------------------------------


def test_each_policy_shows_its_own_insurance_company(
    ins_client, make_client, make_policy, company, options, frozen_today
):
    other = ins_client.post(COMPANIES, {"name": "Tata AIG"}, format="json").json()
    client = make_client()
    star = make_policy(client, policy_number="STAR-1")
    tata = make_policy(client, policy_number="TATA-1", company=other["id"])
    rows = {r["id"]: r["company"]["name"] for r in ins_client.get(POLICIES).json()["results"]}
    assert rows == {star["id"]: "Star Health", tata["id"]: "Tata AIG"}
    detail = ins_client.get(f"{POLICIES}{tata['id']}/").json()
    assert detail["company"] == {
        "id": other["id"],
        "name": "Tata AIG",
        "portal_name": "",
        "portal_url": "",
        "is_active": True,
    }
    by_company = ins_client.get(POLICIES, {"company": other["id"]}).json()
    assert [r["id"] for r in by_company["results"]] == [tata["id"]]


def test_the_policy_search_also_matches_the_insurance_company(
    ins_client, make_client, make_policy, company, frozen_today
):
    ins_client.post(COMPANIES, {"name": "Tata AIG"}, format="json")
    tata_id = ins_client.get(COMPANIES).json()[1]["id"]
    client = make_client()
    make_policy(client, policy_number="STAR-1")
    tata = make_policy(client, policy_number="TATA-1", company=tata_id)
    found = ins_client.get(POLICIES, {"q": "tata"}).json()
    assert [r["id"] for r in found["results"]] == [tata["id"]]


def test_a_renamed_insurer_shows_the_new_name_on_existing_policies(
    ins_client, make_client, make_policy, company, frozen_today
):
    policy = make_policy(make_client())
    ins_client.patch(
        f"{COMPANIES}{company['id']}/", {"name": "Star Health Insurance"}, format="json"
    )
    assert (
        ins_client.get(f"{POLICIES}{policy['id']}/").json()["company"]["name"]
        == "Star Health Insurance"
    )


# --- Requirement 2: renewal outcomes ----------------------------------------------------------


def test_a_new_policy_is_pending_and_listed_as_pending(
    ins_client, make_client, make_policy, frozen_today
):
    # 3 Nov 2026 (renewal management): PENDING means due, i.e. within the 30-day workflow
    # window. A policy expiring later is UPCOMING (within 90 days) and not listed as pending.
    later = make_policy(
        make_client(name="Ramesh Gupta", mobile="9811122233"), policy_number="SH/2026/0002"
    )  # expires 31 Dec 2026: 51 days away
    assert later["renewal_status"] == "UPCOMING"
    policy = make_policy(make_client(), expiry_date="2026-12-05")
    assert policy["renewal_status"] == "PENDING" and policy["renewal_declined"] is None
    pending = ins_client.get(POLICIES, {"renewal": "pending"}).json()["results"]
    assert [r["id"] for r in pending] == [policy["id"]]
    row = pending[0]
    assert row["client"]["name"] == "Kavita Sharma"
    assert row["current_term"]["policy_number"] == "SH/2026/0001"
    assert row["company"]["name"] == "Star Health"
    assert row["insurance_type"]["label"] == "Health"
    assert row["current_term"]["expiry_date"] == "2026-12-05"
    summary = ins_client.get(SUMMARY).json()
    assert summary["pending_count"] == 1 and summary["declined_count"] == 0


def test_a_successful_renewal_is_identifiable(ins_client, make_client, make_policy, frozen_today):
    policy = make_policy(make_client(), start_date="2025-12-01", expiry_date="2026-11-30")
    old_term = InsurancePolicyTerm.objects.get(policy_id=policy["id"])
    renewed = _renew(ins_client, policy, start_date="2026-12-01", expiry_date="2027-11-30")
    assert renewed.status_code == 200, renewed.content
    new_term = renewed.json()["current_term"]
    assert new_term["sequence"] == 2 and new_term["renewed_from"] == old_term.pk
    assert new_term["renewed_on"] == "2026-11-10"
    old_term.refresh_from_db()
    assert (old_term.start_date.isoformat(), old_term.expiry_date.isoformat()) == (
        "2025-12-01",
        "2026-11-30",
    )
    # 3 Nov 2026: a renewal counts in the month it was COMPLETED (renewed_on, 10 Nov), no
    # longer in the month the new term starts (December).
    listed = ins_client.get(POLICIES, {"renewal": "renewed", "month": "2026-11"}).json()
    assert [r["id"] for r in listed["results"]] == [policy["id"]]
    assert ins_client.get(POLICIES, {"renewal": "renewed", "month": "2026-12"}).json()["count"] == 0
    assert ins_client.get(SUMMARY, {"month": "2026-11"}).json()["renewed_count"] == 1
    # 4 Nov 2026 (Requirement 7): after a successful renewal the policy shows RENEWED (the next
    # renewal is not due yet), never Pending, and it is not in the Pending list or count.
    assert renewed.json()["renewal_status"] == "RENEWED"
    assert ins_client.get(POLICIES, {"renewal": "pending"}).json()["count"] == 0
    assert ins_client.get(SUMMARY).json()["pending_count"] == 0


@pytest.mark.parametrize("reason", [None, "", "   "])
def test_declining_requires_a_reason(ins_client, make_client, make_policy, frozen_today, reason):
    policy = make_policy(make_client())
    response = _decide(ins_client, policy["id"], "decline", 1, reason)
    assert response.status_code == 400 and "reason" in response.json()["fields"]
    assert not InsurancePolicyEvent.objects.filter(event_type="RENEWAL_DECLINED").exists()


def test_a_decline_records_reason_actor_and_time_and_creates_no_term(
    ins_client, ins_user, make_client, make_policy, frozen_today
):
    policy = make_policy(make_client())
    response = _decide(ins_client, policy["id"], "decline", 1, "  Premium too high  ")
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["status"] == "ACTIVE"  # lifecycle unchanged
    assert body["renewal_status"] == "DECLINED"
    assert body["renewal_declined"]["reason"] == "Premium too high"
    assert body["renewal_declined"]["declined_by_name"] == (
        ins_user.get_full_name() or ins_user.email
    )
    assert body["renewal_declined"]["declined_at"].startswith("2026-11-10")
    assert body["version"] == 2 and len(body["terms"]) == 1
    assert InsurancePolicyTerm.objects.filter(policy_id=policy["id"]).count() == 1
    event = InsurancePolicyEvent.objects.get(event_type="RENEWAL_DECLINED")
    assert event.actor == ins_user and event.term_id == body["current_term"]["id"]
    assert event.changes["reason"] == "Premium too high"
    assert event.changes["fields"] == {"renewal_outcome": {"old": "PENDING", "new": "DECLINED"}}
    history = ins_client.get(f"{POLICIES}{policy['id']}/history/").json()
    assert history[-1]["event_type"] == "RENEWAL_DECLINED" and history[-1]["actor_name"]
    with pytest.raises(IntegrityError), transaction.atomic():
        InsurancePolicyEvent.objects.filter(pk=event.pk).update(changes={})
    audit = AuditLog.objects.get(action="insurance.policy_renewal_declined")
    assert "Premium too high" not in str(audit.new_value) + str(audit.context)


def test_a_declined_renewal_is_not_pending_and_not_renewed(
    ins_client, make_client, make_policy, frozen_today
):
    client = make_client()
    declined = make_policy(
        client, policy_number="D-1", start_date="2025-11-16", expiry_date="2026-11-15"
    )
    make_policy(client, policy_number="P-1", start_date="2025-11-16", expiry_date="2026-11-15")
    _decide(ins_client, declined["id"], "decline", 1)
    summary = ins_client.get(SUMMARY).json()
    assert summary["buckets"]["days_1_7"] == 1 and summary["pending_count"] == 1
    assert summary["declined_count"] == 1 and summary["renewed_count"] == 0
    assert [
        r["id"] for r in ins_client.get(POLICIES, {"renewal": "declined"}).json()["results"]
    ] == [declined["id"]]
    assert declined["id"] not in [
        r["id"] for r in ins_client.get(POLICIES, {"renewal": "pending"}).json()["results"]
    ]
    assert declined["id"] not in [
        r["id"] for r in ins_client.get(POLICIES, {"bucket": "days_1_7"}).json()["results"]
    ]
    assert ins_client.get(POLICIES, {"renewal": "renewed"}).json()["count"] == 0


def test_a_declined_renewal_must_be_reopened_before_renewing(
    ins_client, make_client, make_policy, frozen_today
):
    policy = make_policy(make_client())
    _decide(ins_client, policy["id"], "decline", 1)
    assert _decide(ins_client, policy["id"], "decline", 2).status_code == 409  # already declined
    refused = _renew(ins_client, {**policy, "version": 2})
    assert refused.status_code == 409 and refused.json()["code"] == "invalid_state"
    assert _decide(ins_client, policy["id"], "reopen", 2, "").status_code == 400
    reopened = _decide(ins_client, policy["id"], "reopen", 2, "Client agreed after a call")
    assert reopened.status_code == 200 and reopened.json()["renewal_status"] == "PENDING"
    assert reopened.json()["renewal_declined"] is None
    assert _decide(ins_client, policy["id"], "reopen", 3).status_code == 409  # not declined
    assert _renew(ins_client, {**policy, "version": 3}).status_code == 200
    kinds = list(
        InsurancePolicyEvent.objects.filter(policy_id=policy["id"])
        .order_by("id")
        .values_list("event_type", flat=True)
    )
    assert kinds == ["CREATED", "RENEWAL_DECLINED", "RENEWAL_REOPENED", "RENEWED"]
    assert ins_client.get(SUMMARY).json()["declined_count"] == 0


def test_outcome_and_lifecycle_are_separate(ins_client, make_client, make_policy, frozen_today):
    expired = make_policy(make_client(), start_date="2025-11-01", expiry_date="2026-10-31")
    assert (
        ins_client.post(
            f"{POLICIES}{expired['id']}/lapse/", {"version": 1}, format="json"
        ).status_code
        == 200
    )
    declined = _decide(ins_client, expired["id"], "decline", 2)  # a lapsed policy can be declined
    assert declined.status_code == 200
    assert declined.json()["status"] == "LAPSED"
    assert declined.json()["renewal_status"] == "DECLINED"
    summary = ins_client.get(SUMMARY).json()
    assert summary["lapsed_count"] == 1 and summary["declined_count"] == 1


def test_a_cancelled_policy_has_no_renewal_to_decide(
    ins_client, make_client, make_policy, frozen_today
):
    policy = make_policy(make_client())
    ins_client.post(f"{POLICIES}{policy['id']}/cancel/", {"version": 1}, format="json")
    body = ins_client.get(f"{POLICIES}{policy['id']}/").json()
    assert body["renewal_status"] == "NOT_APPLICABLE"
    assert _decide(ins_client, policy["id"], "decline", 2).status_code == 409


def test_decisions_are_versioned_and_validated(ins_client, make_client, make_policy, frozen_today):
    policy = make_policy(make_client())
    stale = _decide(ins_client, policy["id"], "decline", 7)
    assert stale.status_code == 409 and stale.json()["code"] == "version_conflict"
    too_long = _decide(ins_client, policy["id"], "decline", 1, "x" * 1001)
    assert too_long.status_code == 400
    extra = ins_client.post(
        f"{POLICIES}{policy['id']}/decline-renewal/",
        {"version": 1, "reason": "x", "status": "DECLINED"},
        format="json",
    )
    assert extra.status_code == 400
    assert (
        ins_client.post(
            f"{POLICIES}999999/decline-renewal/", {"version": 1, "reason": "x"}, format="json"
        ).status_code
        == 404
    )
    assert ins_client.get(POLICIES, {"renewal": "maybe"}).status_code == 400
    assert ins_client.get(POLICIES, {"renewal": "renewed", "month": "2026-13"}).status_code == 400


def test_only_insurance_access_records_decisions(
    make_member, client_for, make_client, make_policy, frozen_today
):
    policy = make_policy(make_client())
    admin = client_for(make_member("plain.admin.decl@example.com", held=(roles.ADMIN,)))
    response = admin.post(
        f"{POLICIES}{policy['id']}/decline-renewal/", {"version": 1, "reason": "x"}, format="json"
    )
    assert response.status_code == 403
    assert not InsurancePolicyEvent.objects.filter(event_type="RENEWAL_DECLINED").exists()
