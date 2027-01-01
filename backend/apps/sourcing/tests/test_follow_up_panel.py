"""Central Follow-ups panel on the Leads page (Dec 2026): Loan and Operations only.

A read model over the SourcingFollowUp rows the call log already creates. These tests prove
the scoping is done by the API (not the browser), that no second record is ever created, and
that Done / Reschedule through the EXISTING endpoints show up both in the panel and in the
lead's own history."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.accounts import roles
from apps.sourcing import services
from apps.sourcing.models import SourcedProspect, SourcingContact, SourcingFollowUp

pytestmark = pytest.mark.django_db

PANEL = "/api/v1/sourcing/follow-up-panel/"


@pytest.fixture
def people(member):
    return {
        "source": member("RM", name="Sonia Source"),
        "loan": member("LOAN", name="Lata Loan"),
        "loan2": member("LOAN", name="Lalit Loan"),
        "ops": member("OPS", name="Omkar Ops"),
        "ops2": member("OPS", name="Olive Ops"),
        "ins": member("INS", name="Ira Insurance"),
        "hr": member("HR", name="Hema HR"),
        "rm": member("RM", held=(roles.EMPLOYEE, roles.RELATIONSHIP_MANAGER), name="Ravi RM"),
    }


def _lead(people, product, owner, name, *, source="source", ins_type=None):
    """A submitted lead, taken by `owner` (an employee of its processing department)."""
    from apps.sourcing.access import employee_of

    data = {"product": product, "name": name, "mobile": f"98{abs(hash(name)) % 10**8:08d}"}
    if product in ("SIP", "LUMPSUM"):
        data["assigned_rm"] = employee_of(people["rm"]).pk
    if product == "INSURANCE":
        data["insurance_type"] = ins_type.pk
    p = services.submit_prospect(actor=people[source], data=data)

    # an Operations request is processed by Operations (a plain SIP submit starts with the RM)
    SourcedProspect.objects.filter(pk=p.pk).update(
        processing_employee=employee_of(people[owner]),
        workflow="STANDARD",
        status="ASSIGNED",
        processing_department=employee_of(people[owner]).department,
    )
    return SourcedProspect.objects.get(pk=p.pk)


def _fu(p, hours, note="x"):

    return SourcingFollowUp.objects.create(
        prospect=p,
        due_at=timezone.now() + timedelta(hours=hours),
        note=note,
        assigned_employee=p.processing_employee,
        created_by=p.processing_employee.user,
    )


@pytest.fixture
def world(people, ins_type):
    loan1 = _lead(people, "LOAN", "loan", "Loan Client One")
    ops1 = _lead(people, "SIP", "ops", "Ops Client One")
    ops_by_loan_source = _lead(people, "SIP", "ops2", "Ops Sourced By Loan Person", source="loan")
    ins = _lead(people, "INSURANCE", "ins", "Insurance Client", ins_type=ins_type)
    return {
        "loan1": loan1,
        "ops1": ops1,
        "ops_by_loan_source": ops_by_loan_source,
        "ins": ins,
        "f_loan": _fu(loan1, 30, "loan follow-up"),
        "f_ops": _fu(ops1, 30, "ops follow-up"),
        "f_ops_x": _fu(ops_by_loan_source, 40, "ops other"),
        "f_ins": _fu(ins, 30, "ins follow-up"),
    }


def _ids(resp):
    return {r["note"] for r in resp.json()["results"]}


def test_loan_employee_gets_only_authorized_loan_followups(client_for, people, world):
    r = client_for(people["loan"]).get(PANEL)
    assert r.status_code == 200 and r.json()["enabled"] is True
    assert _ids(r) == {"loan follow-up"}
    assert r.json()["departments"] == ["LOAN"]
    assert {x["department"]["code"] for x in r.json()["results"]} == {"LOAN"}


def test_loan_employee_never_sees_operations_even_when_they_sourced_the_lead(
    client_for, people, world
):
    # `loan` is the SOURCE of ops_by_loan_source: visible elsewhere, never in Loan's panel
    r = client_for(people["loan"]).get(PANEL)
    assert "ops other" not in _ids(r) and "ops follow-up" not in _ids(r)


def test_loan_colleague_not_assigned_to_the_lead_does_not_see_it(client_for, people, world):
    # visibility is the existing one: another non-manager Loan employee is not on this lead
    r = client_for(people["loan2"]).get(PANEL)
    assert r.status_code == 200 and r.json()["results"] == []


def test_operations_employee_gets_only_operations_followups(client_for, people, world):
    r = client_for(people["ops"]).get(PANEL)
    assert _ids(r) == {"ops follow-up"}
    assert r.json()["departments"] == ["OPS"]
    r2 = client_for(people["ops2"]).get(PANEL)
    assert _ids(r2) == {"ops other"}


def test_admin_sees_both_departments_and_can_narrow(client_for, admin_user, world):
    c = client_for(admin_user)
    both = c.get(PANEL)
    assert _ids(both) == {"loan follow-up", "ops follow-up", "ops other"}  # never Insurance
    assert both.json()["departments"] == ["LOAN", "OPS"]
    assert _ids(c.get(PANEL, {"department": "LOAN"})) == {"loan follow-up"}
    assert _ids(c.get(PANEL, {"department": "OPS"})) == {"ops follow-up", "ops other"}
    assert c.get(PANEL, {"department": "INS"}).json()["results"] == []


@pytest.mark.parametrize("who", ["ins", "hr", "rm", "source"])
def test_other_departments_get_no_panel(client_for, people, world, who):
    r = client_for(people[who]).get(PANEL)
    assert r.status_code == 200
    body = r.json()
    assert body["enabled"] is False and body["results"] == []
    assert body["counts"] == {"overdue": 0, "today": 0, "upcoming": 0, "completed": 0}


def test_anonymous_is_refused(api_client):
    assert api_client.get(PANEL).status_code in (401, 403)


def test_sorted_overdue_first_then_nearest_with_counts(client_for, people, world):
    loan1 = world["loan1"]
    past = _fu(loan1, -5, "missed")
    _fu(loan1, 100, "later")
    _fu(loan1, 60, "middle")
    r = client_for(people["loan"]).get(PANEL).json()
    assert [x["note"] for x in r["results"]] == ["missed", "loan follow-up", "middle", "later"]
    assert r["results"][0]["state"] == "OVERDUE" and r["counts"]["overdue"] == 1
    assert sum(r["counts"][k] for k in ("overdue", "today", "upcoming")) == 4
    assert past.pk == r["results"][0]["id"]


def test_can_manage_is_true_for_the_processor_only(client_for, people, world, admin_user):
    row = client_for(people["loan"]).get(PANEL).json()["results"][0]
    assert row["can_manage"] is True
    assert client_for(admin_user).get(PANEL).json()["results"][0]["can_manage"] is True


def test_logging_a_call_creates_exactly_one_followup_and_it_appears(client_for, people, world):
    loan1 = world["loan1"]
    before = SourcingFollowUp.objects.count()
    when = (timezone.now() + timedelta(days=2)).isoformat()
    r = client_for(people["loan"]).post(
        f"/api/v1/sourcing/prospects/{loan1.pk}/contacts/",
        {
            "contacted_at": timezone.now().isoformat(),
            "mode": "CALL",
            "outcome": "CALLBACK",
            "notes": "n",
            "next_followup_at": when,
        },
        format="json",
    )
    assert r.status_code == 201, r.content
    assert SourcingFollowUp.objects.count() == before + 1
    assert SourcingContact.objects.filter(prospect=loan1).count() == 1
    panel = client_for(people["loan"]).get(PANEL).json()
    assert [x["note"] for x in panel["results"]].count("After call: CALLBACK") == 1
    # reading the panel creates nothing
    client_for(people["loan"]).get(PANEL)
    assert SourcingFollowUp.objects.count() == before + 1


def test_done_and_reschedule_sync_with_the_lead_history(client_for, people, world):
    c = client_for(people["loan"])
    f = world["f_loan"]
    new_when = (timezone.now() + timedelta(days=5)).isoformat()
    r = c.post(
        f"/api/v1/sourcing/followups/{f.pk}/reschedule/",
        {"due_at": new_when, "reason": "client travelling"},
        format="json",
    )
    assert r.status_code == 200, r.content
    rows = c.get(PANEL).json()["results"]
    assert len(rows) == 1 and rows[0]["id"] != f.pk and rows[0]["note"] == "loan follow-up"
    ws = c.get(f"/api/v1/sourcing/prospects/{world['loan1'].pk}/workspace/").json()
    assert {x["status"] for x in ws["followups"]} == {"RESCHEDULED", "PENDING"}
    assert any(x["reschedule_reason"] == "client travelling" for x in ws["followups"])
    d = c.post(
        f"/api/v1/sourcing/followups/{rows[0]['id']}/complete/", {"outcome": "spoke"}, format="json"
    )
    assert d.status_code == 200, d.content
    pend = c.get(PANEL).json()
    assert pend["results"] == [] and pend["counts"]["completed"] == 1
    done = c.get(PANEL, {"view": "completed"}).json()["results"]
    assert [x["state"] for x in done] == ["COMPLETED"] and done[0]["outcome"] == "spoke"
    ws = c.get(f"/api/v1/sourcing/prospects/{world['loan1'].pk}/workspace/").json()
    assert "COMPLETED" in {x["status"] for x in ws["followups"]}
    ev = c.get(f"/api/v1/sourcing/prospects/{world['loan1'].pk}/events/").json()
    assert any(
        e["kind"] == "FOLLOWUP" for e in (ev if isinstance(ev, list) else ev.get("results", ev))
    )


def test_the_existing_endpoints_still_refuse_cross_department_actions(client_for, people, world):
    # the panel is a convenience: Operations still cannot complete a Loan follow-up
    r = client_for(people["ops"]).post(
        f"/api/v1/sourcing/followups/{world['f_loan'].pk}/complete/", {"outcome": ""}, format="json"
    )
    assert r.status_code in (403, 404)
    assert SourcingFollowUp.objects.get(pk=world["f_loan"].pk).status == "PENDING"
