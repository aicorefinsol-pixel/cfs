"""Insurance policies (2 Nov 2026): creation and validation, number normalisation, current and
historical number conflicts (Q2), renewal as a NEW term (old term unchanged, D-A), the manual
lifecycle (lapse / cancel / reinstate: Q1, D-B), fixed fields after creation (D-C), history."""

import pytest
from django.db import IntegrityError, transaction

from apps.accounts import roles
from apps.insurance.client_policy_services import normalize_policy_number
from apps.insurance.models import InsurancePolicy, InsurancePolicyEvent, InsurancePolicyTerm

from .support import CLIENTS, COMPANIES, POLICIES

pytestmark = pytest.mark.django_db


def _renew(ins_client, policy, **overrides):
    body = {
        "version": policy["version"],
        "premium_amount": "26,500",
        "premium_frequency": "ANNUAL",
        "sum_insured": "5,00,000",
        "start_date": "2027-01-01",
        "expiry_date": "2027-12-31",
    }
    body.update(overrides)
    return ins_client.post(f"{POLICIES}{policy['id']}/renew/", body, format="json")


def _action(ins_client, policy_id, action, version):
    return ins_client.post(f"{POLICIES}{policy_id}/{action}/", {"version": version}, format="json")


# --- creation -------------------------------------------------------------------------------


def test_create_a_policy_with_its_first_term(ins_client, make_client, make_policy, frozen_today):
    client = make_client()
    policy = make_policy(
        client, portal_name="Star partner", portal_url="https://partners.example.com"
    )
    assert policy["status"] == "ACTIVE" and policy["version"] == 1
    term = policy["current_term"]
    assert term["sequence"] == 1 and term["policy_number"] == "SH/2026/0001"
    assert term["premium_amount"] == "24000.00" and term["sum_insured"] == "500000.00"
    assert term["renewed_from"] is None
    stored = InsurancePolicy.objects.get(pk=policy["id"])
    assert stored.policy_number_key == "SH20260001"
    assert ins_client.get(f"{CLIENTS}{client['id']}/").json()["active_policy_count"] == 1
    event = InsurancePolicyEvent.objects.get(policy_id=policy["id"])
    assert event.event_type == "CREATED" and event.changes["values"]["term"]["sequence"] == 1


@pytest.mark.parametrize(
    ("override", "field"),
    [
        ({"premium_amount": ""}, "premium_amount"),
        ({"premium_amount": "-5"}, "premium_amount"),
        ({"premium_amount": "abc"}, "premium_amount"),
        ({"sum_insured": "-1"}, "sum_insured"),
        ({"premium_frequency": "WEEKLY"}, "premium_frequency"),
        ({"start_date": "2026-13-01"}, "start_date"),
        ({"expiry_date": "2025-12-31"}, "expiry_date"),  # before start
        ({"policy_number": ""}, "policy_number"),
        ({"policy_number": "AB#12"}, "policy_number"),
        ({"policy_number": "--//"}, "policy_number"),
        ({"policy_number": "A" * 101}, "policy_number"),
        ({"insurance_type": 999999}, "insurance_type"),
        ({"company": 999999}, "company"),
        ({"client": 999999}, "client"),
        ({"portal_url": "http://insecure.example.com"}, "portal_url"),
        ({"responsible_employee": 999999}, "responsible_employee"),
        ({"portal_password": "x"}, "portal_password"),
    ],
)
def test_invalid_policy_input_is_a_400_with_the_field(
    ins_client, make_client, company, options, override, field
):
    client = make_client()
    body = {
        "client": client["id"],
        "company": company["id"],
        "insurance_type": options["health"].pk,
        "policy_number": "SH-1",
        "premium_amount": "24000",
        "premium_frequency": "ANNUAL",
        "renewal_date": "2026-12-31",  # Dec 2026: a new recurring policy needs its contractual date
        "start_date": "2026-01-01",
        "expiry_date": "2026-12-31",
    }
    body.update(override)
    response = ins_client.post(POLICIES, body, format="json")
    assert response.status_code == 400, response.content
    assert field in response.json()["fields"]
    assert not InsurancePolicy.objects.exists()


def test_the_type_must_be_an_insurance_type_and_the_insurer_active(
    ins_client, make_client, make_policy, company, options
):
    client = make_client()
    source = ins_client.post(
        POLICIES,
        {
            "client": client["id"],
            "company": company["id"],
            "insurance_type": options["referral"].pk,
            "policy_number": "X1",
            "premium_amount": "1",
            "premium_frequency": "SINGLE",
            "start_date": "2026-01-01",
            "expiry_date": "2026-01-01",
        },
        format="json",
    )
    assert source.status_code == 400 and "insurance_type" in source.json()["fields"]
    ins_client.patch(f"{COMPANIES}{company['id']}/", {"is_active": False}, format="json")
    inactive = ins_client.post(
        POLICIES,
        {
            "client": client["id"],
            "company": company["id"],
            "insurance_type": options["health"].pk,
            "policy_number": "X1",
            "premium_amount": "1",
            "premium_frequency": "SINGLE",
            "start_date": "2026-01-01",
            "expiry_date": "2026-01-01",
        },
        format="json",
    )
    assert inactive.status_code == 400 and "company" in inactive.json()["fields"]


def test_every_premium_frequency_is_accepted_and_sum_insured_is_optional(make_client, make_policy):
    client = make_client()
    for index, frequency in enumerate(["ANNUAL", "HALF_YEARLY", "QUARTERLY", "MONTHLY", "SINGLE"]):
        policy = make_policy(
            client, policy_number=f"F-{index}", premium_frequency=frequency, sum_insured=""
        )
        assert policy["current_term"]["premium_frequency"] == frequency
        assert policy["current_term"]["sum_insured"] is None


def test_an_inactive_client_cannot_get_a_policy(ins_client, make_client, company, options):
    client = make_client()
    ins_client.post(
        f"{CLIENTS}{client['id']}/active/", {"version": 1, "active": False}, format="json"
    )
    response = ins_client.post(
        POLICIES,
        {
            "client": client["id"],
            "company": company["id"],
            "insurance_type": options["health"].pk,
            "policy_number": "Z1",
            "premium_amount": "1",
            "premium_frequency": "ANNUAL",
            # Dec 2026: a new recurring policy needs its contractual date
            "renewal_date": "2026-12-31",
            "start_date": "2026-01-01",
            "expiry_date": "2026-12-31",
        },
        format="json",
    )
    assert response.status_code == 409 and response.json()["code"] == "invalid_state"


def test_a_missing_policy_is_404(ins_client):
    for path in ("", "history/"):
        assert ins_client.get(f"{POLICIES}999999/{path}").status_code == 404
    assert _action(ins_client, 999999, "lapse", 1).status_code == 404


def test_only_insurance_access_reaches_policies(make_member, client_for):
    admin = client_for(make_member("pol.admin@example.com", held=(roles.ADMIN,)))
    for path in (POLICIES, f"{POLICIES}1/", "/api/v1/insurance/renewals/summary/"):
        assert admin.get(path).status_code == 403


# --- policy-number normalisation and uniqueness (Q2) ----------------------------------------


@pytest.mark.parametrize(
    ("raw", "key"),
    [
        ("sh/2026/0001", "SH20260001"),
        (" SH-2026-0001 ", "SH20260001"),
        ("SH 2026 0001", "SH20260001"),
        ("sh.2026.0001", "SH20260001"),
    ],
)
def test_number_normalisation(raw, key):
    assert normalize_policy_number(raw)[1] == key


@pytest.mark.parametrize(
    "variant", ["SH/2026/0001", "sh-2026-0001", "SH 2026 0001", "sh.2026.0001"]
)
def test_a_differently_formatted_number_of_another_policy_is_refused(
    ins_client, make_client, make_policy, company, options, variant
):
    first = make_policy(make_client())
    response = ins_client.post(
        POLICIES,
        {
            "client": first["client"]["id"],
            "company": company["id"],
            "insurance_type": options["health"].pk,
            "policy_number": variant,
            "premium_amount": "1",
            "premium_frequency": "ANNUAL",
            # Dec 2026: a new recurring policy needs its contractual date
            "renewal_date": "2026-12-31",
            "start_date": "2026-01-01",
            "expiry_date": "2026-12-31",
        },
        format="json",
    )
    assert response.status_code == 409
    assert response.json()["code"] == "policy_number_in_use"
    assert response.json()["fields"]["conflicting_policy"] == [str(first["id"])]
    assert InsurancePolicy.objects.count() == 1


def test_a_historical_number_of_another_policy_is_refused(
    ins_client, make_client, make_policy, company, options, frozen_today
):
    first = make_policy(make_client(), policy_number="OLD-100")
    renewed = _renew(ins_client, first, policy_number="NEW-200")
    assert renewed.status_code == 200, renewed.content
    for number in ("old 100", "OLD/100"):  # only a historical term of policy #1 holds it now
        response = ins_client.post(
            POLICIES,
            {
                "client": first["client"]["id"],
                "company": company["id"],
                "insurance_type": options["health"].pk,
                "policy_number": number,
                "premium_amount": "1",
                "premium_frequency": "ANNUAL",
                # Dec 2026: a new recurring policy needs its contractual date
                "renewal_date": "2026-12-31",
                "start_date": "2026-01-01",
                "expiry_date": "2026-12-31",
            },
            format="json",
        )
        assert response.status_code == 409
        assert response.json()["fields"]["conflicting_policy"] == [str(first["id"])]
    second = make_policy(
        make_client(name="Other", mobile="9333333333", confirm_duplicate=True), policy_number="P2-1"
    )
    stolen = _renew(ins_client, second, policy_number="old-100")
    assert stolen.status_code == 409 and stolen.json()["code"] == "policy_number_in_use"
    assert InsurancePolicy.objects.get(pk=second["id"]).policy_number_key == "P21"


def test_a_policy_may_reuse_its_own_historical_number(
    ins_client, make_client, make_policy, frozen_today
):
    policy = make_policy(make_client(), policy_number="A-1")
    second = _renew(ins_client, policy, policy_number="B-2").json()
    third = _renew(
        ins_client, second, policy_number="a/1", start_date="2028-01-01", expiry_date="2028-12-31"
    )
    assert third.status_code == 200, third.content
    assert InsurancePolicy.objects.get(pk=policy["id"]).policy_number_key == "A1"
    assert [t["policy_number"] for t in third.json()["terms"]] == ["A-1", "B-2", "a/1"]


def test_the_database_unique_key_is_the_backstop(make_client, make_policy):
    policy = make_policy(make_client(), policy_number="U-1")
    other = InsurancePolicy.objects.get(pk=policy["id"])
    clone = InsurancePolicy(
        client=other.client,
        company=other.company,
        insurance_type=other.insurance_type,
        policy_number_key="U1",
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        clone.save()


# --- renewal --------------------------------------------------------------------------------


def test_renewal_adds_a_term_and_never_changes_the_old_one(
    ins_client, make_client, make_policy, frozen_today
):
    policy = make_policy(make_client())
    old_term = InsurancePolicyTerm.objects.get(policy_id=policy["id"])
    old_values = {
        f: getattr(old_term, f)
        for f in (
            "policy_number",
            "premium_amount",
            "premium_frequency",
            "sum_insured",
            "start_date",
            "expiry_date",
            "sequence",
        )
    }
    renewed = _renew(ins_client, policy)  # blank number keeps the current one
    assert renewed.status_code == 200, renewed.content
    body = renewed.json()
    assert body["version"] == 2 and len(body["terms"]) == 2
    new = body["current_term"]
    assert new["sequence"] == 2 and new["renewed_from"] == old_term.pk
    assert new["policy_number"] == "SH/2026/0001" and new["renewed_on"] == "2026-11-10"
    old_term.refresh_from_db()
    assert {f: getattr(old_term, f) for f in old_values} == old_values
    assert old_term.superseded_at is not None
    event = InsurancePolicyEvent.objects.get(policy_id=policy["id"], event_type="RENEWED")
    assert event.changes["old"]["premium_amount"] == "24000.00"
    assert event.changes["new"]["premium_amount"] == "26500.00"


@pytest.mark.parametrize(
    ("start", "expected_status"),
    [
        ("2026-01-01", 200),  # Same start date is allowed
        ("2025-12-31", 400),  # Earlier start date is rejected
    ],
)
def test_a_renewal_must_not_start_before_the_current_term_start(
    ins_client, make_client, make_policy, frozen_today, start, expected_status
):
    policy = make_policy(make_client())
    response = _renew(ins_client, policy, start_date=start, expiry_date="2027-12-31")

    assert response.status_code == expected_status
    if expected_status == 400:
        assert "start_date" in response.json()["fields"]
    expected_term_count = 2 if expected_status == 200 else 1
    assert InsurancePolicyTerm.objects.filter(policy_id=policy["id"]).count() == expected_term_count


def test_early_renewal_and_gaps_are_allowed(ins_client, make_client, make_policy, frozen_today):
    policy = make_policy(make_client())
    early = _renew(ins_client, policy, start_date="2026-06-01", expiry_date="2027-05-31")
    assert early.status_code == 200
    gap = _renew(ins_client, early.json(), start_date="2027-09-01", expiry_date="2028-08-31")
    assert gap.status_code == 200


def test_renewal_is_versioned(ins_client, make_client, make_policy, frozen_today):
    policy = make_policy(make_client())
    assert _renew(ins_client, policy).status_code == 200
    stale = _renew(ins_client, policy, start_date="2028-01-01", expiry_date="2028-12-31")
    assert stale.status_code == 409 and stale.json()["code"] == "version_conflict"


# --- lifecycle (Q1, D-B) --------------------------------------------------------------------


def test_lapse_requires_an_expired_active_policy(
    ins_client, make_client, make_policy, frozen_today
):
    current = make_policy(make_client(), policy_number="L-1")  # expires 2026-12-31
    assert _action(ins_client, current["id"], "lapse", 1).status_code == 409
    expired = make_policy(
        make_client(name="E", mobile="9444444444"),
        policy_number="L-2",
        start_date="2025-11-01",
        expiry_date="2026-11-09",
    )
    lapsed = _action(ins_client, expired["id"], "lapse", 1)
    assert lapsed.status_code == 200 and lapsed.json()["status"] == "LAPSED"
    assert _action(ins_client, expired["id"], "lapse", 2).status_code == 409


def test_expiry_today_is_not_yet_lapsable_but_can_be_cancelled(
    ins_client, make_client, make_policy, frozen_today
):
    policy = make_policy(make_client(), start_date="2025-11-11", expiry_date="2026-11-10")
    assert _action(ins_client, policy["id"], "lapse", 1).status_code == 409
    assert _action(ins_client, policy["id"], "cancel", 1).status_code == 200


def test_an_expired_policy_cannot_be_cancelled_and_must_be_lapsed(
    ins_client, make_client, make_policy, frozen_today
):
    policy = make_policy(make_client(), start_date="2025-01-01", expiry_date="2025-12-31")
    refused = _action(ins_client, policy["id"], "cancel", 1)
    assert refused.status_code == 409 and refused.json()["code"] == "invalid_state"
    assert _action(ins_client, policy["id"], "lapse", 1).status_code == 200
    assert _action(ins_client, policy["id"], "cancel", 2).status_code == 409


def test_only_lapsed_policies_can_be_reinstated_and_cancelled_is_final(
    ins_client, make_client, make_policy, frozen_today
):
    active = make_policy(make_client(), policy_number="R-1")
    assert _action(ins_client, active["id"], "reinstate", 1).status_code == 409
    cancelled = _action(ins_client, active["id"], "cancel", 1).json()
    assert cancelled["status"] == "CANCELLED"
    for action in ("reinstate", "lapse", "cancel"):
        assert _action(ins_client, active["id"], action, 2).status_code == 409
    assert _renew(ins_client, cancelled).status_code == 409
    lapsed = make_policy(
        make_client(name="L", mobile="9555555555"),
        policy_number="R-2",
        start_date="2025-01-01",
        expiry_date="2025-12-31",
    )
    _action(ins_client, lapsed["id"], "lapse", 1)
    blocked = _renew(ins_client, {**lapsed, "version": 2})
    assert blocked.status_code == 409  # reinstate before renewing
    back = _action(ins_client, lapsed["id"], "reinstate", 2)
    assert back.status_code == 200 and back.json()["status"] == "ACTIVE"
    kinds = list(
        InsurancePolicyEvent.objects.filter(policy_id=lapsed["id"])
        .order_by("id")
        .values_list("event_type", flat=True)
    )
    assert kinds == ["CREATED", "LAPSED", "REINSTATED"]


def test_a_lapsed_or_cancelled_policy_does_not_block_client_deactivation(
    ins_client, make_client, make_policy, frozen_today
):
    client = make_client()
    policy = make_policy(client)
    _action(ins_client, policy["id"], "cancel", 1)
    off = ins_client.post(
        f"{CLIENTS}{client['id']}/active/", {"version": 1, "active": False}, format="json"
    )
    assert off.status_code == 200


# --- fixed fields after creation (D-C) ------------------------------------------------------


@pytest.mark.parametrize(
    "field",
    [
        "client",
        "company",
        "insurance_type",
        "status",
        "policy_number",
        "premium_amount",
        "start_date",
    ],
)
def test_core_policy_fields_cannot_be_edited(
    ins_client, make_client, make_policy, frozen_today, field
):
    policy = make_policy(make_client())
    response = ins_client.patch(
        f"{POLICIES}{policy['id']}/", {"version": 1, field: 1}, format="json"
    )
    assert response.status_code == 400 and field in response.json()["fields"]


def test_responsible_and_portal_details_are_editable_and_recorded(
    ins_client, make_client, make_policy, frozen_today
):
    policy = make_policy(make_client())
    url = f"{POLICIES}{policy['id']}/"
    edited = ins_client.patch(
        url,
        {"version": 1, "portal_name": "Agent login", "portal_url": "https://agents.example.com"},
        format="json",
    )
    assert edited.status_code == 200 and edited.json()["version"] == 2
    assert (
        ins_client.patch(url, {"version": 1, "portal_name": "x"}, format="json").status_code == 409
    )
    assert (
        ins_client.patch(
            url, {"version": 2, "portal_name": "Agent login"}, format="json"
        ).status_code
        == 400
    )
    history = ins_client.get(f"{url}history/").json()
    assert [h["event_type"] for h in history] == ["CREATED", "UPDATED"]
    assert history[1]["changes"]["fields"]["portal_name"] == {"old": "", "new": "Agent login"}


def test_policy_history_and_terms_are_append_only_in_the_database(make_client, make_policy):
    policy = make_policy(make_client())
    event = InsurancePolicyEvent.objects.get(policy_id=policy["id"])
    with pytest.raises(IntegrityError), transaction.atomic():
        InsurancePolicyEvent.objects.filter(pk=event.pk).update(event_type="X")
    with pytest.raises(IntegrityError), transaction.atomic():
        InsurancePolicyEvent.objects.filter(pk=event.pk).delete()


# --- list filters ---------------------------------------------------------------------------


def test_the_policy_list_filters(ins_client, make_client, make_policy, frozen_today):
    client = make_client()
    make_policy(client, policy_number="Q-1")
    make_policy(client, policy_number="Q-2", start_date="2025-01-01", expiry_date="2025-12-31")
    assert ins_client.get(POLICIES, {"client": client["id"]}).json()["count"] == 2
    assert ins_client.get(POLICIES, {"bucket": "overdue"}).json()["count"] == 1
    assert ins_client.get(POLICIES, {"q": "q 2"}).json()["count"] == 1
    assert ins_client.get(POLICIES, {"bucket": "soon"}).status_code == 400
    assert ins_client.get(POLICIES, {"status": "WRONG"}).status_code == 400
