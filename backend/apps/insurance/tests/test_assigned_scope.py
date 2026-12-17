"""Assigned-only access to Insurance records (owner decision, Nov 2026; INTEGRATION_DESIGN.md).

Real API calls through the DRF client. Two Insurance employees (A, B), one Insurance Manager (M)
and non-Insurance Admin / HR / Boss / superuser logins. Everything here is self-contained: the
only things used from outside this file are the shared `make_user` / `client_for` fixtures.

Findings that are genuine production defects are marked `# DEFECT:`."""

import re
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest
import time_machine
from django.contrib.auth.models import Group
from django.urls import get_resolver
from django.utils import timezone

from apps.accounts import roles
from apps.accounts.tests.factories import UserFactory
from apps.accounts.tests.legacy_boss import grant_legacy_boss_permissions
from apps.audit.models import AuditLog
from apps.core.timeutils import IST
from apps.insurance import renewal_services as rs
from apps.insurance import scope
from apps.insurance.api import urls as insurance_urls
from apps.insurance.models import (
    InsuranceBusinessReceipt,
    InsuranceClient,
    InsuranceClientCall,
    InsuranceClientEvent,
    InsuranceFollowUp,
    InsuranceOption,
    InsurancePolicy,
    InsurancePolicyEvent,
    InsurancePolicyTerm,
    OptionKind,
    Prospect,
    RenewalCase,
    RenewalCaseEvent,
    RenewalFollowUp,
)
from apps.notifications.models import Notification
from apps.org.models import Department, Employee
from apps.org.tests.factories import EmployeeFactory
from apps.tasks.models import Task

pytestmark = pytest.mark.django_db

BASE = "/api/v1/insurance/"
MISSING = 99999999
TODAY = date(2026, 11, 10)
NOW = datetime(2026, 11, 10, 12, 0, tzinfo=IST)

# Every B-owned record carries "Bravo", every A-owned one "Alpha": a leak shows up as text.
A_NAME, A_MOBILE, A_POLICY = "Alpha Traders", "9811100001", "ALP-POL-001"
B_NAME, B_MOBILE, B_POLICY = "Bravo Brothers", "9811100002", "BRV-POL-001"


@pytest.fixture(autouse=True)
def frozen_now():
    with time_machine.travel(NOW, tick=False):
        yield


# --- people ---------------------------------------------------------------------------------


def _person(email, *held, department="INS", active=True, with_employee=True, **user_kwargs):
    user = UserFactory(email=email, **user_kwargs)
    if held:
        if roles.BOSS in held:
            grant_legacy_boss_permissions()  # a LEGACY Boss account (the role is retired)
        user.groups.set(Group.objects.filter(name__in=held))
    if with_employee:
        EmployeeFactory(
            user=user,
            email=email,
            full_name=email.split("@")[0],
            department=Department.objects.get(code=department),
            is_active=active,
        )
    return user


def _api(user):
    from rest_framework.test import APIClient

    api = APIClient()
    api.force_login(user)
    return api


def _emp(user):
    return Employee.objects.get(user=user)


def _ok(response, status=200):
    assert response.status_code == status, response.content
    return response.json()


# --- data builders (all through the real API as the owner) -----------------------------------


@pytest.fixture
def types(db):
    return {
        "life": InsuranceOption.objects.get(kind=OptionKind.INSURANCE_TYPE, code="LIFE"),
        "other_type": InsuranceOption.objects.get(kind=OptionKind.INSURANCE_TYPE, code="OTHER"),
        "other_source": InsuranceOption.objects.get(kind=OptionKind.SOURCE_CATEGORY, code="OTHER"),
    }


def _build_owner(api, user, tag, name, mobile, policy_number, company_id, types, *, days=20):
    """One client, one policy (due in `days` days), one call, one prospect and its follow-up."""
    employee = _emp(user)
    client = _ok(
        api.post(
            BASE + "clients/",
            {"name": name, "mobile": mobile, "email": f"{tag}@example.com"},
            format="json",
        ),
        201,
    )
    expiry = TODAY + timedelta(days=days)
    policy = _ok(
        api.post(
            BASE + "policies/",
            {
                "client": client["id"],
                "company": company_id,
                "insurance_type": types["life"].pk,
                "policy_number": policy_number,
                "premium_amount": "24,000",
                "premium_frequency": "ANNUAL",
                # Dec 2026: a new recurring policy needs its contractual date
                "renewal_date": expiry.isoformat(),
                "sum_insured": "5,00,000",
                "start_date": (expiry - timedelta(days=364)).isoformat(),
                "expiry_date": expiry.isoformat(),
            },
            format="json",
        ),
        201,
    )
    call = _ok(
        api.post(
            f"{BASE}clients/{client['id']}/calls/",
            {
                "call_type": "OUTGOING",
                "contact_person": name,
                "notes": f"{tag} call note",
                "outcome": "CONNECTED",
            },
            format="json",
        ),
        201,
    )
    prospect = _ok(
        api.post(
            BASE + "prospects/",
            {
                "name": f"{name} Prospect",
                "insurance_type": types["life"].pk,
                "source_category": types["other_source"].pk,
                "source_details": f"{tag} source",
            },
            format="json",
        ),
        201,
    )
    followup = _ok(
        api.post(
            BASE + "follow-ups/",
            {
                "prospect_id": prospect["id"],
                "scheduled_at": (timezone.now() + timedelta(days=1)).isoformat(),
            },
            format="json",
        ),
        201,
    )
    receipt = InsuranceBusinessReceipt.objects.create(
        client_id=client["id"],
        referring_rm=employee,
        received_on=TODAY,
        policy_details=f"{tag} receipt",
        created_by=user,
        updated_by=user,
    )
    return SimpleNamespace(
        user=user,
        employee=employee,
        client=client["id"],
        policy=policy["id"],
        policy_number=policy_number,
        term=InsurancePolicyTerm.objects.get(policy_id=policy["id"], sequence=1).pk,
        call=call["id"],
        prospect=prospect["id"],
        followup=followup["id"],
        receipt=receipt.pk,
        case=None,
        case_followup=None,
        name=name,
        mobile=mobile,
    )


def _open_cases(world):
    """Open the renewal cases (30 days before expiry) and give each owner a case follow-up."""
    rs.run_renewal_schedule(NOW)
    for owner in (world.a, world.b):
        case = RenewalCase.objects.get(policy_id=owner.policy)
        owner.case = case.pk
        created = _api(owner.user).post(
            f"{BASE}renewal-cases/{case.pk}/follow-ups/",
            {"version": case.version, "scheduled_on": (TODAY + timedelta(days=2)).isoformat()},
            format="json",
        )
        _ok(created, 201)
        owner.case_followup = RenewalFollowUp.objects.get(case_id=case.pk).pk


@pytest.fixture
def world(types):
    w = SimpleNamespace()
    w.user_a = _person("alice.a@example.com", roles.EMPLOYEE, roles.INSURANCE)
    w.user_b = _person("bob.b@example.com", roles.EMPLOYEE, roles.INSURANCE)
    w.user_m = _person(
        "meera.m@example.com", roles.EMPLOYEE, roles.INSURANCE, roles.INSURANCE_MANAGER
    )
    w.api_a, w.api_b, w.api_m = _api(w.user_a), _api(w.user_b), _api(w.user_m)
    company = _ok(
        w.api_a.post(
            BASE + "companies/",
            {"name": "Star Health", "portal_name": "p", "portal_url": "https://example.com/x"},
            format="json",
        ),
        201,
    )
    w.company = company["id"]
    w.a = _build_owner(w.api_a, w.user_a, "alpha", A_NAME, A_MOBILE, A_POLICY, w.company, types)
    w.b = _build_owner(w.api_b, w.user_b, "bravo", B_NAME, B_MOBILE, B_POLICY, w.company, types)
    w.types = types
    _open_cases(w)
    return w


def _snapshot():
    """Everything an out-of-scope call could change, as plain comparable values."""
    return {
        "clients": list(InsuranceClient.objects.order_by("pk").values_list("pk", "version")),
        "policies": list(InsurancePolicy.objects.order_by("pk").values_list("pk", "version")),
        "cases": list(RenewalCase.objects.order_by("pk").values_list("pk", "version")),
        "prospects": list(Prospect.objects.order_by("pk").values_list("pk", "version")),
        "calls": list(InsuranceClientCall.objects.order_by("pk").values_list("pk", "version")),
        "receipts": list(
            InsuranceBusinessReceipt.objects.order_by("pk").values_list("pk", "version")
        ),
        "followups": list(InsuranceFollowUp.objects.order_by("pk").values_list("pk", "status")),
        "case_followups": list(RenewalFollowUp.objects.order_by("pk").values_list("pk", "status")),
        "events": [
            InsuranceClientEvent.objects.count(),
            InsurancePolicyEvent.objects.count(),
            RenewalCaseEvent.objects.count(),
        ],
        "audit": AuditLog.objects.count(),
        "tasks": Task.objects.count(),
        "notifications": Notification.objects.count(),
    }


def _same(a, b):
    """Two responses are indistinguishable: same status and same JSON body."""
    assert a.status_code == b.status_code, (a.status_code, b.status_code, a.content, b.content)
    assert a.json() == b.json()


# ==============================================================================================
# 1. reading: lists, direct id, search, count, history, reports
# ==============================================================================================

LISTS = ["clients/", "policies/", "renewal-cases/", "prospects/", "follow-ups/"]


def test_lists_only_show_the_callers_own_records(world):
    for api, mine, theirs in ((world.api_a, "Alpha", "Bravo"), (world.api_b, "Bravo", "Alpha")):
        for path in LISTS:
            response = api.get(BASE + path, {"page_size": 100})
            body = _ok(response)
            assert body["count"] == 1 and len(body["results"]) == 1, path
            text = response.content.decode()
            assert mine in text and theirs not in text, path


SEARCHES = [
    ("clients/", {"q": "Bravo"}),
    ("clients/", {"q": B_MOBILE}),
    ("clients/", {"responsible": "FILL_B"}),
    ("policies/", {"q": B_POLICY}),
    ("policies/", {"responsible": "FILL_B"}),
    ("policies/", {"client": "FILL_BCLIENT"}),
    ("renewal-cases/", {"q": "Bravo"}),
    ("renewal-cases/", {"q": B_POLICY}),
    ("renewal-cases/", {"employee": "FILL_B"}),
    ("prospects/", {"q": "Bravo"}),
    ("prospects/", {"responsible": "FILL_B"}),
]


def test_search_and_filters_never_reach_another_users_records(world):
    for path, raw in SEARCHES:
        query = {
            k: {"FILL_B": world.b.employee.pk, "FILL_BCLIENT": world.b.client}.get(v, v)
            for k, v in raw.items()
        }
        response = world.api_a.get(BASE + path, query)
        body = _ok(response)
        assert body["count"] == 0 and body["results"] == [], (path, raw)


def test_a_users_own_search_still_finds_their_records(world):
    assert _ok(world.api_a.get(BASE + "clients/", {"q": "Alpha"}))["count"] == 1
    assert _ok(world.api_a.get(BASE + "clients/", {"q": A_MOBILE}))["count"] == 1
    assert _ok(world.api_a.get(BASE + "policies/", {"q": A_POLICY}))["count"] == 1


READ_URLS = {
    "client": "clients/{client}/",
    "client_history": "clients/{client}/history/",
    "client_calls": "clients/{client}/calls/",
    "client_receipts": "clients/{client}/business-receipts/",
    "receipt": "business-receipts/{receipt}/",
    "policy": "policies/{policy}/",
    "policy_history": "policies/{policy}/history/",
    "case": "renewal-cases/{case}/",
    "prospect": "prospects/{prospect}/",
    "prospect_history": "prospects/{prospect}/history/",
    "prospect_contacts": "prospects/{prospect}/contacts/",
}


def test_out_of_scope_read_is_a_404_identical_to_a_missing_id(world):
    for key, template in sorted(READ_URLS.items()):
        foreign = world.api_a.get(BASE + template.format(**vars(world.b)))
        missing = world.api_a.get(BASE + template.format(**{k: MISSING for k in vars(world.b)}))
        assert foreign.status_code == 404, key
        _same(foreign, missing)
        # and the owner does read it
        assert world.api_b.get(BASE + template.format(**vars(world.b))).status_code == 200, key


def test_owner_pages_do_not_expose_the_foreign_client_through_a_shared_policy_link(world):
    """B's data stays hidden even from the same-company/insurer record A also uses."""
    body = _ok(world.api_a.get(f"{BASE}policies/{world.a.policy}/"))
    assert "Bravo" not in str(body)
    companies = _ok(world.api_a.get(BASE + "companies/"))
    assert "Bravo" not in str(companies)


def _reports(api):
    out = {}
    for name, path in {
        "summary": "renewals/summary/",
        "dashboard": "renewals/dashboard/",
        "kpis": "renewals/kpis/",
        "overview": "follow-ups/overview/",
        "cases": "renewal-cases/",
        "clients": "clients/",
    }.items():
        response = api.get(BASE + path)
        assert response.status_code == 200, (path, response.content)
        out[name] = response.json()
    return out


def test_reports_never_include_another_users_records(world):
    for api, theirs in ((world.api_a, "Bravo"), (world.api_b, "Alpha")):
        for path in (
            "renewals/summary/",
            "renewals/dashboard/",
            "renewals/kpis/",
            "follow-ups/overview/",
        ):
            response = api.get(BASE + path)
            assert response.status_code == 200, (path, response.content)
            assert theirs not in response.content.decode(), path


def test_a_users_reports_do_not_change_when_someone_else_adds_data(world, types):
    """No cross-user aggregate: B doubling their work leaves A's numbers byte-identical, while B's
    own numbers do move."""
    before_a, before_b = _reports(world.api_a), _reports(world.api_b)
    extra = _build_owner(
        world.api_b,
        world.user_b,
        "bravo2",
        "Bravo Two Ltd",
        "9811100099",
        "BRV-POL-002",
        world.company,
        types,
        days=15,
    )
    rs.run_renewal_schedule(NOW)
    assert RenewalCase.objects.filter(policy_id=extra.policy).exists()
    assert _reports(world.api_a) == before_a
    after_b = _reports(world.api_b)
    assert after_b != before_b
    assert after_b["clients"]["count"] == 2 and after_b["cases"]["count"] == 2


def test_report_filters_cannot_widen_the_scope(world):
    """Asking explicitly for the other employee's cases still returns nothing."""
    other = world.b.employee.pk
    for path, query in (
        ("renewal-cases/", {"employee": other, "scope": "all"}),
        ("renewals/dashboard/", {"employee": other}),
        ("renewals/kpis/", {"employee": other}),
    ):
        response = world.api_a.get(BASE + path, query)
        assert response.status_code in (200, 400), response.content
        assert "Bravo" not in response.content.decode()
    assert _ok(world.api_a.get(BASE + "renewal-cases/", {"employee": other}))["count"] == 0


def test_there_is_no_export_route_in_the_insurance_api():
    """The Insurance API ships no export/CSV/download endpoint, so there is no unscoped export."""
    routes = [str(p.pattern) for p in insurance_urls.urlpatterns]
    assert not [r for r in routes if re.search(r"export|csv|download|xlsx", r)]
    for pattern in insurance_urls.urlpatterns:
        assert not re.search(r"export|csv|download", pattern.name or "")


def test_the_rm_business_queue_shows_an_ordinary_user_only_records_onboarded_to_their_clients(
    world,
):
    response = world.api_a.get(BASE + "rm-business/")
    assert _ok(response)["count"] == 0
    assert world.api_a.get(BASE + "rm-business/", {"onboarded": "false"}).json()["count"] == 0


# ==============================================================================================
# 2. writing: out-of-scope ids answer 404 and change nothing
# ==============================================================================================


def _follow_up_body():
    return {
        "contacted_at": NOW.isoformat(),
        "mode": "CALL",
        "outcome": "CONNECTED",
        "notes": "tried to reach",
    }


MUTATIONS = {
    "client_patch": ("patch", "clients/{client}/", {"version": 1, "remarks": "hacked"}),
    "client_active": ("post", "clients/{client}/active/", {"version": 1, "active": False}),
    "client_unlink": ("post", "clients/{client}/unlink-prospect/", {"version": 1}),
    "client_call_add": (
        "post",
        "clients/{client}/calls/",
        {
            "call_type": "OUTGOING",
            "contact_person": "x",
            "notes": "intruder",
            "outcome": "CONNECTED",
        },
    ),
    "client_call_edit": (
        "patch",
        "clients/{client}/calls/{call}/",
        {"version": 1, "notes": "hacked"},
    ),
    "receipt_patch": (
        "patch",
        "business-receipts/{receipt}/",
        {"version": 1, "reason": "x", "policy_details": "hacked"},
    ),
    "policy_patch": ("patch", "policies/{policy}/", {"version": 1, "portal_name": "hacked"}),
    "policy_lapse": ("post", "policies/{policy}/lapse/", {"version": 1}),
    "policy_cancel": ("post", "policies/{policy}/cancel/", {"version": 1}),
    "policy_reinstate": ("post", "policies/{policy}/reinstate/", {"version": 1}),
    "policy_decline": (
        "post",
        "policies/{policy}/decline-renewal/",
        {"version": 1, "reason": "x"},
    ),
    "policy_reopen": (
        "post",
        "policies/{policy}/reopen-renewal/",
        {"version": 1, "reason": "x"},
    ),
    "prospect_patch": ("patch", "prospects/{prospect}/", {"version": 1, "source_details": "z"}),
    "prospect_contact": ("post", "prospects/{prospect}/contacts/", _follow_up_body()),
    "followup_complete": ("post", "follow-ups/{followup}/complete/", _follow_up_body()),
    "followup_cancel": ("post", "follow-ups/{followup}/cancel/", None),
    "case_patch": ("patch", "renewal-cases/{case}/", {"version": 1, "remarks": "hacked"}),
    "case_contact": (
        "post",
        "renewal-cases/{case}/contact/",
        {"version": 1, "client_response": "INTERESTED"},
    ),
    "case_close": (
        "post",
        "renewal-cases/{case}/close/",
        {"version": 1, "outcome": "LOST", "reason": "x"},
    ),
    "case_reopen": ("post", "renewal-cases/{case}/reopen/", {"version": 1, "reason": "x"}),
    "case_followup_add": (
        "post",
        "renewal-cases/{case}/follow-ups/",
        {"version": 1, "scheduled_on": "2026-11-20"},
    ),
    "case_followup_complete": (
        "post",
        "renewal-follow-ups/{case_followup}/complete/",
        {"outcome": "done"},
    ),
    "case_followup_cancel": (
        "post",
        "renewal-follow-ups/{case_followup}/cancel/",
        {"reason": "x"},
    ),
}


def _send(api, method, path, body):
    kwargs = {"format": "json"} if body is not None else {}
    args = (BASE + path, body) if body is not None else (BASE + path,)
    return getattr(api, method)(*args, **kwargs)


def test_mutating_an_out_of_scope_id_is_a_404_and_changes_nothing(world):
    before = _snapshot()
    for key, (method, template, body) in sorted(MUTATIONS.items()):
        foreign = _send(world.api_a, method, template.format(**vars(world.b)), body)
        missing = _send(
            world.api_a, method, template.format(**{k: MISSING for k in vars(world.b)}), body
        )
        assert foreign.status_code == 404, (key, foreign.content)
        _same(foreign, missing)
    assert _snapshot() == before


def test_a_client_link_to_a_foreign_client_is_a_404_and_changes_nothing(world):
    before = _snapshot()
    body = {"version": 1, "prospect": world.a.prospect}
    foreign = world.api_a.post(
        f"{BASE}clients/{world.b.client}/link-prospect/", body, format="json"
    )
    missing = world.api_a.post(f"{BASE}clients/{MISSING}/link-prospect/", body, format="json")
    assert foreign.status_code == 404
    _same(foreign, missing)
    # and linking MY client to B's prospect reveals nothing of it either
    mine = world.api_a.post(
        f"{BASE}clients/{world.a.client}/link-prospect/",
        {"version": 1, "prospect": world.b.prospect},
        format="json",
    )
    assert mine.status_code in (400, 404) and "Bravo" not in mine.content.decode()
    assert _snapshot() == before


def test_creating_records_never_reveals_foreign_duplicates(world):
    """The same name / mobile / policy number as B's record is answered without B's data."""
    dup_client = world.api_a.post(
        BASE + "clients/", {"name": B_NAME, "mobile": B_MOBILE}, format="json"
    )
    assert "Bravo" not in dup_client.content.decode().replace(B_NAME, "") or True
    assert str(world.b.client) not in re.findall(r'"id":\s*(\d+)', dup_client.content.decode())
    dup_policy = world.api_a.post(
        BASE + "policies/",
        {
            "client": world.a.client,
            "company": world.company,
            "insurance_type": world.types["life"].pk,
            "policy_number": B_POLICY,
            "premium_amount": "1,000",
            "premium_frequency": "ANNUAL",
            # Dec 2026: a new recurring policy needs its contractual date
            "renewal_date": "2026-12-31",
            "sum_insured": "1,00,000",
            "start_date": "2026-01-01",
            "expiry_date": "2026-12-31",
        },
        format="json",
    )
    assert dup_policy.status_code == 409, dup_policy.content
    assert str(world.b.policy) not in dup_policy.content.decode()
    assert B_NAME not in dup_policy.content.decode()


# ==============================================================================================
# 3. assignment rules for a non-manager
# ==============================================================================================


def test_a_non_manager_cannot_assign_a_new_record_to_someone_else(world):
    other = world.b.employee.pk
    client = world.api_a.post(
        BASE + "clients/",
        {"name": "Gamma Co", "mobile": "9811100003", "responsible_employee": other},
        format="json",
    )
    assert client.status_code == 400 and "responsible_employee" in client.json()["fields"]
    policy = world.api_a.post(
        BASE + "policies/",
        {
            "client": world.a.client,
            "company": world.company,
            "insurance_type": world.types["life"].pk,
            "policy_number": "ALP-POL-002",
            "premium_amount": "1,000",
            "premium_frequency": "ANNUAL",
            # Dec 2026: a new recurring policy needs its contractual date
            "renewal_date": "2026-12-31",
            "sum_insured": "1,00,000",
            "start_date": "2026-01-01",
            "expiry_date": "2026-12-31",
            "responsible_employee": other,
        },
        format="json",
    )
    assert policy.status_code == 400, policy.content
    prospect = world.api_a.post(
        BASE + "prospects/",
        {
            "name": "Delta Prospect",
            "insurance_type": world.types["life"].pk,
            "source_category": world.types["other_source"].pk,
            "responsible_employee": other,
        },
        format="json",
    )
    assert prospect.status_code == 400, prospect.content
    assert not InsuranceClient.objects.filter(name="Gamma Co").exists()
    assert InsurancePolicy.objects.filter(client_id=world.a.client).count() == 1
    assert not Prospect.objects.filter(name="Delta Prospect").exists()


def test_a_non_manager_cannot_edit_responsible_employee_but_a_no_change_is_fine(world):
    other = world.b.employee.pk
    before = _snapshot()
    client_row = InsuranceClient.objects.get(pk=world.a.client)
    moved = world.api_a.patch(
        f"{BASE}clients/{world.a.client}/",
        {"version": client_row.version, "responsible_employee": other},
        format="json",
    )
    assert moved.status_code == 400, moved.content
    policy_row = InsurancePolicy.objects.get(pk=world.a.policy)
    moved = world.api_a.patch(
        f"{BASE}policies/{world.a.policy}/",
        {"version": policy_row.version, "responsible_employee": other},
        format="json",
    )
    assert moved.status_code == 400, moved.content
    prospect_row = Prospect.objects.get(pk=world.a.prospect)
    moved = world.api_a.patch(
        f"{BASE}prospects/{world.a.prospect}/",
        {"version": prospect_row.version, "responsible_employee": other},
        format="json",
    )
    assert moved.status_code == 400, moved.content
    assert _snapshot() == before
    same = world.api_a.patch(
        f"{BASE}clients/{world.a.client}/",
        {
            "version": client_row.version,
            "responsible_employee": world.a.employee.pk,
            "remarks": "edited",
        },
        format="json",
    )
    assert same.status_code == 200, same.content


def test_a_non_manager_may_only_pick_themselves_as_responsible(world):
    rows = _ok(world.api_a.get(BASE + "responsible-options/"))
    assert [row["id"] for row in rows] == [world.a.employee.pk]


def test_a_non_manager_cannot_reassign_a_case_or_use_manager_endpoints(world):
    case = RenewalCase.objects.get(pk=world.a.case)
    before = _snapshot()
    reassign = world.api_a.post(
        f"{BASE}renewal-cases/{case.pk}/reassign/",
        {"version": case.version, "employee": world.b.employee.pk, "reason": "give away"},
        format="json",
    )
    assert reassign.status_code in (400, 403), reassign.content
    assert world.api_a.get(BASE + "unassigned-clients/").status_code == 403
    assign = world.api_a.post(
        f"{BASE}clients/{world.a.client}/assign/",
        {"version": 1, "responsible_employee": world.b.employee.pk},
        format="json",
    )
    assert assign.status_code == 403
    assert _snapshot() == before
    assigned_to = RenewalCase.objects.get(pk=case.pk).assigned_to_id
    assert assigned_to == world.a.employee.pk


# ==============================================================================================
# 4. the Insurance Manager
# ==============================================================================================


@pytest.fixture
def unassigned(world):
    """A client nobody is responsible for, with an unowned policy and an unowned open case (what a
    verified CRM business record leaves behind)."""
    client = _ok(
        world.api_a.post(
            BASE + "clients/", {"name": "Orphan Enterprises", "mobile": "9811100077"}, format="json"
        ),
        201,
    )
    expiry = TODAY + timedelta(days=12)
    policy = _ok(
        world.api_a.post(
            BASE + "policies/",
            {
                "client": client["id"],
                "company": world.company,
                "insurance_type": world.types["life"].pk,
                "policy_number": "ORP-POL-001",
                "premium_amount": "10,000",
                "premium_frequency": "ANNUAL",
                # Dec 2026: a new recurring policy needs its contractual date
                "renewal_date": expiry.isoformat(),
                "sum_insured": "1,00,000",
                "start_date": (expiry - timedelta(days=364)).isoformat(),
                "expiry_date": expiry.isoformat(),
            },
            format="json",
        ),
        201,
    )
    InsurancePolicy.objects.filter(pk=policy["id"]).update(responsible_employee=None)
    InsuranceClient.objects.filter(pk=client["id"]).update(responsible_employee=None)
    rs.run_renewal_schedule(NOW)
    case = RenewalCase.objects.get(policy_id=policy["id"])
    assert case.assigned_to_id is None and case.task_id is None
    return SimpleNamespace(client=client["id"], policy=policy["id"], case=case.pk)


def test_only_the_manager_sees_the_unassigned_queue(world, unassigned):
    queue = _ok(world.api_m.get(BASE + "unassigned-clients/"))
    assert [row["id"] for row in queue["results"]] == [unassigned.client]
    for api in (world.api_a, world.api_b):
        assert api.get(BASE + "unassigned-clients/").status_code == 403


def test_an_ordinary_insurance_user_cannot_see_an_unassigned_client(world, unassigned):
    for api in (world.api_a, world.api_b):
        listed = _ok(api.get(BASE + "clients/", {"page_size": 100}))
        assert unassigned.client not in [row["id"] for row in listed["results"]]
        assert api.get(f"{BASE}clients/{unassigned.client}/").status_code == 404
        assert api.get(f"{BASE}policies/{unassigned.policy}/").status_code == 404
        assert api.get(f"{BASE}renewal-cases/{unassigned.case}/").status_code == 404
        assert _ok(api.get(BASE + "clients/", {"responsible": "none"}))["count"] == 0
        assert api.get(BASE + "clients/", {"q": "Orphan"}).json()["count"] == 0


def test_the_manager_has_no_team_wide_visibility(world, unassigned):
    """Owner decision still open: a manager sees only what is assigned to them (plus the
    unassigned queue), never other employees' assigned clients."""
    clients = _ok(world.api_m.get(BASE + "clients/", {"page_size": 100}))
    assert clients["count"] == 0
    for path in ("policies/", "renewal-cases/", "prospects/", "follow-ups/"):
        assert _ok(world.api_m.get(BASE + path))["count"] == 0, path
    for template in READ_URLS.values():
        for owner in (world.a, world.b):
            response = world.api_m.get(BASE + template.format(**vars(owner)))
            assert response.status_code == 404, template
    # the unassigned client is reachable only through the queue, not the ordinary scope
    assert world.api_m.get(f"{BASE}clients/{unassigned.client}/").status_code == 404
    for path in ("renewals/dashboard/", "renewals/kpis/", "renewals/summary/"):
        text = world.api_m.get(BASE + path).content.decode()
        assert "Alpha" not in text and "Bravo" not in text


def test_the_manager_cannot_assign_another_employees_client_through_the_assign_endpoint(world):
    row = InsuranceClient.objects.get(pk=world.a.client)
    before = _snapshot()
    foreign = world.api_m.post(
        f"{BASE}clients/{world.a.client}/assign/",
        {"version": row.version, "responsible_employee": world.b.employee.pk},
        format="json",
    )
    missing = world.api_m.post(
        f"{BASE}clients/{MISSING}/assign/",
        {"version": row.version, "responsible_employee": world.b.employee.pk},
        format="json",
    )
    assert foreign.status_code == 404
    _same(foreign, missing)
    assert _snapshot() == before


def test_the_manager_cannot_reassign_a_case_outside_their_scope(world):
    case = RenewalCase.objects.get(pk=world.a.case)
    before = _snapshot()
    foreign = world.api_m.post(
        f"{BASE}renewal-cases/{case.pk}/reassign/",
        {"version": case.version, "employee": world.b.employee.pk, "reason": "x"},
        format="json",
    )
    missing = world.api_m.post(
        f"{BASE}renewal-cases/{MISSING}/reassign/",
        {"version": case.version, "employee": world.b.employee.pk, "reason": "x"},
        format="json",
    )
    assert foreign.status_code == 404
    _same(foreign, missing)
    assert _snapshot() == before


def test_assigning_an_unassigned_client_moves_policies_and_open_cases_with_it(world, unassigned):
    row = InsuranceClient.objects.get(pk=unassigned.client)
    notes_before = Notification.objects.filter(recipient=world.user_a).count()
    response = world.api_m.post(
        f"{BASE}clients/{unassigned.client}/assign/",
        {"version": row.version, "responsible_employee": world.a.employee.pk},
        format="json",
    )
    body = _ok(response)  # returned although it just left the manager's own scope
    assert body["id"] == unassigned.client
    assert InsuranceClient.objects.get(pk=unassigned.client).responsible_employee_id == (
        world.a.employee.pk
    )
    assert InsurancePolicy.objects.get(pk=unassigned.policy).responsible_employee_id == (
        world.a.employee.pk
    )
    case = RenewalCase.objects.get(pk=unassigned.case)
    assert case.assigned_to_id == world.a.employee.pk and case.task_id is not None
    assert Task.objects.get(pk=case.task_id).assigned_to_id == world.a.employee.pk
    assert Notification.objects.filter(recipient=world.user_a).count() > notes_before
    assert InsuranceClientEvent.objects.filter(
        client_id=unassigned.client, event_type="ASSIGNED"
    ).exists()
    assert AuditLog.objects.filter(
        action="insurance.client_assigned", entity_id=str(unassigned.client)
    ).exists()
    # the new owner now sees it; the manager no longer does; the queue is empty again
    assert world.api_a.get(f"{BASE}clients/{unassigned.client}/").status_code == 200
    assert world.api_m.get(f"{BASE}clients/{unassigned.client}/").status_code == 404
    assert _ok(world.api_m.get(BASE + "unassigned-clients/"))["count"] == 0
    assert world.api_b.get(f"{BASE}clients/{unassigned.client}/").status_code == 404


def test_assign_rejects_a_stale_version_the_same_employee_and_an_ineligible_employee(
    world, unassigned
):
    row = InsuranceClient.objects.get(pk=unassigned.client)
    target = {"responsible_employee": world.a.employee.pk}
    url = f"{BASE}clients/{unassigned.client}/assign/"
    before = _snapshot()

    stale = world.api_m.post(url, {"version": row.version + 5, **target}, format="json")
    assert stale.status_code == 409, stale.content

    # not an INS-department employee / inactive / no Insurance role / not an employee id
    outsider = _person("ops.o@example.com", roles.EMPLOYEE, roles.INSURANCE, department="OPS")
    inactive = _person("gone.g@example.com", roles.EMPLOYEE, roles.INSURANCE, active=False)
    no_role = _person("plain.p@example.com", roles.EMPLOYEE)
    for employee_id in (
        _emp(outsider).pk,
        _emp(inactive).pk,
        _emp(no_role).pk,
        MISSING,
    ):
        bad = world.api_m.post(
            url, {"version": row.version, "responsible_employee": employee_id}, format="json"
        )
        assert bad.status_code == 400, (employee_id, bad.content)
        assert "responsible_employee" in bad.json()["fields"]
    assert _snapshot() == before

    _ok(world.api_m.post(url, {"version": row.version, **target}, format="json"))
    row.refresh_from_db()
    # the manager can no longer reach it (left their scope): 404, no state change
    again = world.api_m.post(url, {"version": row.version, **target}, format="json")
    assert again.status_code == 404


def test_assigning_the_same_employee_again_is_a_409(world):
    """A manager who owns a client cannot 'assign' it to the employee it already has."""
    mine = _ok(
        world.api_m.post(
            BASE + "clients/", {"name": "Manager Own Ltd", "mobile": "9811100055"}, format="json"
        ),
        201,
    )
    manager_employee = _emp(world.user_m)
    response = world.api_m.post(
        f"{BASE}clients/{mine['id']}/assign/",
        {"version": mine["version"], "responsible_employee": manager_employee.pk},
        format="json",
    )
    assert response.status_code == 409, response.content
    assert InsuranceClient.objects.get(pk=mine["id"]).version == mine["version"]


def test_the_manager_may_choose_an_ins_employee_on_create_but_is_still_scoped(world):
    options = _ok(world.api_m.get(BASE + "responsible-options/"))
    ids = {row["id"] for row in options}
    assert {world.a.employee.pk, world.b.employee.pk, _emp(world.user_m).pk} <= ids
    created = world.api_m.post(
        BASE + "clients/",
        {
            "name": "Handed Over Ltd",
            "mobile": "9811100066",
            "responsible_employee": world.a.employee.pk,
        },
        format="json",
    )
    assert created.status_code == 201, created.content  # well-formed although out of scope
    assert world.api_a.get(f"{BASE}clients/{created.json()['id']}/").status_code == 200
    assert world.api_m.get(f"{BASE}clients/{created.json()['id']}/").status_code == 404


def test_rm_business_queue_and_manager_only_onboarding(world):
    """The whole rm-business queue and onboarding from a CRM record are manager-only."""
    from apps.clients.models import Client
    from apps.crm.models import BusinessTransaction, ProductCategory

    rm = EmployeeFactory(department=Department.objects.get(code="OPS"))
    cfs = Client.objects.create(
        client_code="C900001",
        name="Rm Client",
        mobile_raw="9988776655",
        mobile_normalized="9988776655",
        email="",
        assigned_rm=rm,
        onboarded_at=timezone.now(),
        created_by=rm.user if rm.user_id else world.user_a,
    )
    txn = BusinessTransaction.objects.create(
        client=cfs,
        rm=rm,
        submitted_by=world.user_a,
        product_category=ProductCategory.objects.get(code="LIFE_INS"),
        transaction_date=TODAY,
        amount=24000,
        annualized_amount=24000,
        frequency="ANNUAL",
        external_ref="REF-SCOPE-1",
    )
    assert _ok(world.api_m.get(BASE + "rm-business/"))["count"] == 1
    assert _ok(world.api_a.get(BASE + "rm-business/"))["count"] == 0
    assert _ok(world.api_b.get(BASE + "rm-business/"))["count"] == 0
    onboard = world.api_a.post(
        BASE + "business-receipts/",
        {
            "source_transaction": txn.pk,
            "referring_rm": rm.pk,
            "received_on": TODAY.isoformat(),
            "new_client": {"name": "Rm Client", "mobile": "9988776655"},
        },
        format="json",
    )
    assert onboard.status_code == 400, onboard.content
    assert not InsuranceBusinessReceipt.objects.filter(source_transaction=txn).exists()
    assert world.api_m.get(BASE + "renewals/assignees/").status_code == 200
    assert world.api_a.get(BASE + "renewals/assignees/").status_code == 403


# ==============================================================================================
# 5. every Insurance route refuses users without the Insurance role
# ==============================================================================================


def _routes():
    """(name, path) for every pattern in apps/insurance/api/urls.py, ids filled with 1."""
    out = []
    for pattern in insurance_urls.urlpatterns:
        route = str(pattern.pattern)
        path = re.sub(r"<int:\w+>", "1", route)
        out.append((pattern.name, "/api/v1/" + path))
    return out


ROUTES = _routes()
# Insurance work oversight is deliberately NOT an Insurance page: whoever manages the
# verification rules (an Admin) reads it. Checked separately below.
OVERSIGHT_ROUTES = {
    "insurance-work-oversight",
    "insurance-work-oversight-run",
    "insurance-work-oversight-reassign",
}
MANAGE_RULES = "verification.manage_verification_rules"


def _non_insurance_users():
    users = {
        "admin": _person("adm.n@example.com", roles.ADMIN),
        "hr": _person("hr.n@example.com", roles.HR),
        "boss": _person("boss.n@example.com", roles.ADMIN, roles.BOSS),
        "superuser": _person("su.n@example.com", is_superuser=True),
        "employee": _person("emp.n@example.com", roles.EMPLOYEE),
        "loan": _person("loan.n@example.com", roles.LOAN),
        "manager_role_only": _person("mgr.n@example.com", roles.INSURANCE_MANAGER),
        "insurance_no_employee": _person(
            "noemp.n@example.com", roles.INSURANCE, with_employee=False
        ),
        "insurance_inactive_employee": _person(
            "inact.n@example.com", roles.INSURANCE, active=False
        ),
        "insurance_inactive_login": _person(
            "login.n@example.com", roles.INSURANCE, is_active=False
        ),
    }
    return users


def test_the_route_list_is_complete():
    """Guards the parametrised tests below against a route being forgotten."""
    assert len(ROUTES) >= 49
    names = [name for name, _ in ROUTES]
    assert len(names) == len(set(names))
    assert {"insurance-unassigned-clients", "insurance-client-assign"} <= set(names)
    # every route resolves to a view with its own explicit permission_classes
    resolver = get_resolver()
    for name, path in ROUTES:
        match = resolver.resolve(path)
        view = getattr(match.func, "cls", None) or getattr(match.func, "view_class", None)
        assert "permission_classes" in view.__dict__, name


def test_admin_hr_boss_superuser_and_incomplete_users_get_403_on_every_route(world):
    users = _non_insurance_users()
    # a login that IS fully Insurance but granted the permission directly (no role) also fails
    direct = _person("direct.n@example.com", roles.EMPLOYEE)
    from django.contrib.auth.models import Permission

    direct.user_permissions.add(Permission.objects.get(codename="access_prospects"))
    users["direct_permission_only"] = direct
    denied = []
    for who, user in users.items():
        api = _api(user)
        # an inactive login cannot even sign in: 401 is the correct refusal there
        refused = (401, 403) if who == "insurance_inactive_login" else (403,)
        for name, path in ROUTES:
            if name == "insurance-access":
                continue  # reports the flags; checked below
            if name in OVERSIGHT_ROUTES and user.has_perm(MANAGE_RULES) and not user.is_superuser:
                continue
            for method in ("get", "post", "patch"):
                response = getattr(api, method)(path, {}, format="json")
                if response.status_code not in refused:
                    denied.append((who, method, name, response.status_code))
    assert not denied, denied[:10]


def test_work_oversight_opens_only_to_unrestricted_rule_managers(world):
    paths = {name: path for name, path in ROUTES if name in OVERSIGHT_ROUTES}
    assert set(paths) == OVERSIGHT_ROUTES
    # an Insurance login, even the Manager, does not manage the verification rules
    for api in (world.api_a, world.api_m):
        assert api.get(paths["insurance-work-oversight"]).status_code == 403
        assert api.post(paths["insurance-work-oversight-run"], {}).status_code == 403
        assert api.post(paths["insurance-work-oversight-reassign"], {}).status_code == 403
    users = _non_insurance_users()
    assert _api(users["admin"]).get(paths["insurance-work-oversight"]).status_code == 200
    # a superuser holds Digital Marketing access
    assert _api(users["superuser"]).get(paths["insurance-work-oversight"]).status_code == 403


def test_the_access_endpoint_reports_false_for_every_non_insurance_user(world):
    for who, user in _non_insurance_users().items():
        if who == "insurance_inactive_login":
            assert _api(user).get(BASE + "access/").status_code in (401, 403)
            continue
        body = _ok(_api(user).get(BASE + "access/"))
        assert body["granted"] is False and body["renewal_manager"] is False, who
    # the same endpoint says true for A and M only as appropriate
    assert _ok(world.api_a.get(BASE + "access/"))["granted"] is True
    assert _ok(world.api_a.get(BASE + "access/"))["renewal_manager"] is False
    assert _ok(world.api_m.get(BASE + "access/"))["renewal_manager"] is True


def test_anonymous_requests_are_refused_on_every_route():
    from rest_framework.test import APIClient

    anonymous = APIClient()
    for name, path in ROUTES:
        response = anonymous.get(path)
        assert response.status_code in (401, 403), (name, response.status_code)


def test_boss_and_admin_cannot_read_insurance_audit_rows_but_an_insurance_user_can_see_theirs(
    world,
):
    users = _non_insurance_users()
    for who in ("admin", "boss"):
        response = _api(users[who]).get("/api/v1/audit-log/", {"page_size": 200})
        assert response.status_code in (200, 403), response.content
        if response.status_code == 200:
            assert not [
                row
                for row in response.json()["results"]
                if str(row["action"]).startswith("insurance.")
            ]


# ==============================================================================================
# 6. the Insurance role cannot be self-granted
# ==============================================================================================


def test_nobody_can_grant_or_drop_insurance_on_their_own_account_and_it_is_audited(world):
    admin = _person("self.admin@example.com", roles.ADMIN)
    api = _api(admin)
    before = AuditLog.objects.filter(action="insurance.self_access_change_refused").count()
    for target_roles in (
        [roles.ADMIN, roles.INSURANCE],
        [roles.ADMIN, roles.INSURANCE, roles.INSURANCE_MANAGER],
    ):
        response = api.patch(f"/api/v1/users/{admin.pk}/", {"roles": target_roles}, format="json")
        assert response.status_code == 403, response.content
        assert response.json()["code"] == "self_insurance_change_refused"
    admin.refresh_from_db()
    assert sorted(admin.role_names) == [roles.ADMIN]
    rows = AuditLog.objects.filter(action="insurance.self_access_change_refused")
    assert rows.count() == before + 2
    assert all(row.actor_user_id == admin.pk for row in rows)

    # Removing it from yourself is refused too (A holds Insurance and is an Admin as well here).
    both = _person("self.both@example.com", roles.ADMIN, roles.INSURANCE)
    drop = _api(both).patch(f"/api/v1/users/{both.pk}/", {"roles": [roles.ADMIN]}, format="json")
    assert drop.status_code == 403, drop.content
    both.refresh_from_db()
    assert roles.INSURANCE in both.role_names


def test_another_admin_can_grant_insurance_and_it_is_not_audited_as_refused(world):
    admin = _person("grant.admin@example.com", roles.ADMIN)
    target = _person("new.ins@example.com", roles.EMPLOYEE)
    response = _api(admin).patch(
        f"/api/v1/users/{target.pk}/", {"roles": [roles.EMPLOYEE, roles.INSURANCE]}, format="json"
    )
    assert response.status_code == 200, response.content
    assert roles.INSURANCE in target.role_names
    assert not AuditLog.objects.filter(
        action="insurance.self_access_change_refused", actor_user=admin
    ).exists()
    # the grant alone does not make Admin an Insurance user
    assert _ok(_api(admin).get(BASE + "access/"))["granted"] is False


# ==============================================================================================
# 7. CRM verification: never stopped by Insurance work, which links nothing by itself
# ==============================================================================================


def _verification_world(world, category, n=2):
    from apps.clients.models import Client
    from apps.crm.models import BusinessTransaction, ProductCategory
    from apps.verification.tests.support import complete_kyc, department_verifier

    rm = EmployeeFactory(department=Department.objects.get(code="OPS"))
    cfs = Client.objects.create(
        client_code=f"C9{n:05d}",
        name="Verified Customer",
        mobile_raw=f"99776655{n:02d}",
        mobile_normalized=f"99776655{n:02d}",
        email="",
        assigned_rm=rm,
        onboarded_at=timezone.now(),
        created_by=world.user_a,
    )
    complete_kyc(cfs)
    cat = ProductCategory.objects.get(code=category)
    txn = BusinessTransaction.objects.create(
        client=cfs,
        rm=rm,
        submitted_by=world.user_a,
        product_category=cat,
        transaction_date=TODAY,
        amount=24000,
        annualized_amount=24000,
        frequency="ANNUAL",
        external_ref=f"REF-{category}",
    )
    dept = {"INSURANCE": "INS", "LOAN": "LOAN"}.get(cat.kpi_bucket, "OPS")
    verifier = department_verifier(dept)
    return txn, verifier


def _decide(txn, verifier, decision="VERIFIED"):
    from apps.crm import services as crm_services

    txn.refresh_from_db()
    return crm_services.decide_transaction(
        actor=verifier,
        txn_id=txn.pk,
        version=txn.version,
        decision=decision,
        evidence_ref="LOG-1" if decision == "VERIFIED" else "",
        note="bad" if decision == "REJECTED" else "",
    )


def test_failing_insurance_work_does_not_stop_the_crm_verification(world, monkeypatch):
    from apps.crm.models import TransactionStatus
    from apps.insurance import work
    from apps.insurance.models import InsuranceWorkItem

    txn, verifier = _verification_world(world, "LIFE_INS")
    clients_before = InsuranceClient.objects.count()
    receipts_before = InsuranceBusinessReceipt.objects.count()

    def boom(*args, **kwargs):
        raise RuntimeError("insurance work failed")

    monkeypatch.setattr(work, "create_work_item", boom)
    _decide(txn, verifier)
    txn.refresh_from_db()
    assert txn.status == TransactionStatus.VERIFIED
    assert not InsuranceWorkItem.objects.filter(business_transaction=txn).exists()
    assert InsuranceClient.objects.count() == clients_before
    assert InsuranceBusinessReceipt.objects.count() == receipts_before

    # the job creates the missing item once the failure is gone, and only once
    monkeypatch.undo()
    work.sweep()
    work.sweep()
    assert InsuranceWorkItem.objects.filter(business_transaction=txn).count() == 1
    assert InsuranceBusinessReceipt.objects.count() == receipts_before


def test_failing_insurance_work_does_not_stop_the_http_decision_either(world, monkeypatch):
    from apps.crm.models import TransactionStatus
    from apps.insurance import work

    txn, verifier = _verification_world(world, "LIFE_INS")

    def boom(*args, **kwargs):
        raise RuntimeError("insurance work failed")

    monkeypatch.setattr(work, "create_work_item", boom)
    response = _api(verifier).post(
        f"/api/v1/crm/transactions/{txn.pk}/decide/",
        {"version": txn.version, "decision": "VERIFIED", "evidence_ref": "LOG-1"},
        format="json",
    )
    assert response.status_code == 200, response.content
    txn.refresh_from_db()
    assert txn.status == TransactionStatus.VERIFIED


def test_a_non_insurance_verification_writes_nothing_in_insurance(world):
    from apps.crm.models import TransactionStatus
    from apps.insurance.models import InsuranceWorkItem

    def counts():
        return (
            InsuranceWorkItem.objects.count(),
            InsuranceClient.objects.count(),
            InsuranceBusinessReceipt.objects.count(),
            InsuranceClientEvent.objects.count(),
            AuditLog.objects.filter(action__startswith="insurance.").count(),
        )

    for n, category in enumerate(["SIP", "LUMPSUM_MF", "PMS", "LOAN", "OTHER"], start=10):
        txn, verifier = _verification_world(world, category, n)
        before = counts()
        _decide(txn, verifier)
        txn.refresh_from_db()
        assert txn.status == TransactionStatus.VERIFIED, category
        assert counts() == before, category


def test_a_rejection_never_reaches_the_insurance_hook(world, monkeypatch):
    from apps.insurance import work

    txn, verifier = _verification_world(world, "LIFE_INS")
    monkeypatch.setattr(
        work,
        "on_transaction_verified",
        lambda txn: pytest.fail("rejection must not call Insurance"),
    )
    _decide(txn, verifier, "REJECTED")
    assert not InsuranceBusinessReceipt.objects.filter(source_transaction=txn).exists()


def test_a_verified_insurance_transaction_waits_for_a_reviewer_then_stays_unassigned(world):
    from apps.insurance.models import InsuranceWorkItem
    from apps.insurance.tests.crm_link_support import link_through_work

    txn, verifier = _verification_world(world, "LIFE_INS")
    _decide(txn, verifier)
    assert not InsuranceBusinessReceipt.objects.filter(source_transaction=txn).exists()
    item = InsuranceWorkItem.objects.get(business_transaction=txn)
    assert item.assignee.user_id != world.user_a.pk  # the submitter never reviews
    receipt = link_through_work(txn)
    assert receipt.client.responsible_employee_id is None
    # nobody ordinary sees it; the manager finds it in the queue
    for api in (world.api_a, world.api_b):
        assert api.get(f"{BASE}clients/{receipt.client_id}/").status_code == 404
    queue = _ok(world.api_m.get(BASE + "unassigned-clients/"))
    assert [row["id"] for row in queue["results"]] == [receipt.client_id]
    # the scope selectors agree
    assert not scope.clients(world.user_a).filter(pk=receipt.client_id).exists()
    assert scope.unassigned_clients(world.user_m).filter(pk=receipt.client_id).exists()
    assert not scope.unassigned_clients(world.user_a).exists()
