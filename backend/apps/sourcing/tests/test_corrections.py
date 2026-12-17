"""Corrections round (5 Dec 2026): SIP / Lumpsum are processed by Operations, the Insurance Type is
required, the processing employee links an existing CRM transaction, the employee contract is
{id, full_name}, and the source employee follows stage, history, calls and the linked
transaction."""

from datetime import date

import pytest

from apps.accounts import roles
from apps.clients.models import Client
from apps.crm import services as crm
from apps.crm.models import BusinessTransaction, ProductCategory
from apps.insurance.models import InsuranceContact, InsuranceOption, OptionKind, Prospect
from apps.sourcing.models import CreditState, SourcingCredit
from apps.verification.tests.support import complete_kyc, department_verifier

from .conftest import SUBMIT
from .test_sourcing_flow import _submit

pytestmark = pytest.mark.django_db


def _txn(
    owner,
    category,
    ref,
    *,
    client=None,
    amount=60000,
    annual=60000,
    frequency="MONTHLY",
    when=date(2026, 11, 20),
):
    client = client or Client.objects.create(
        client_code=f"C9{BusinessTransaction.objects.count():05d}",
        name="Meera Kapoor",
        mobile_raw="9829011122",
        mobile_normalized="9829011122",
        mobile_override=True,
        assigned_rm=owner.employee,
        onboarded_at="2026-11-01T10:00:00+05:30",
        created_by=owner,
    )
    complete_kyc(client)
    return BusinessTransaction.objects.create(
        client=client,
        rm=owner.employee,
        submitted_by=owner,
        product_category=ProductCategory.objects.get(code=category),
        transaction_date=when,
        amount=amount,
        annualized_amount=annual,
        frequency=frequency,
        external_ref=ref,
    )


def _claim(api, row):
    r = api.post(
        f"{SUBMIT}{row['id']}/assign/", {"version": row["version"], "claim": True}, format="json"
    )
    assert r.status_code == 200, r.content
    return r.json()


def _link(api, row, txn):
    return api.post(
        f"{SUBMIT}{row['id']}/link-transaction/",
        {"version": row["version"], "transaction": txn.pk},
        format="json",
    )


def _sip_request(client_for, who, ops_api, **payload):
    """RM-first journey -> the Operations request, as the Operations processor sees it."""
    from .test_workflow import rm_first_request

    _, rid = rm_first_request(client_for, who, "SIP", estimated_value="25000", **payload)
    return ops_api.get(f"{SUBMIT}{rid}/").json()


@pytest.fixture
def sip_flow(member, client_for, submit_payload):
    from apps.accounts import roles

    rm = member("RM", held=(roles.EMPLOYEE, roles.RELATIONSHIP_MANAGER), name="Rita RM")
    source = member("RM", name="Sonia Source")
    ops = member("OPS", name="Omkar Ops")
    api = client_for(ops)
    row = _sip_request(client_for, {"source": source, "rm": rm}, api)
    claimed = _claim(api, row)
    # the RM who actually executes the business submits the CRM transaction
    executor = member("RM", name="Esha Executor")
    txn = _txn(executor, "SIP", "SIP-1")
    return {
        "rm": rm,
        "source": source,
        "ops": ops,
        "row": claimed,
        "api": api,
        "txn": txn,
        "verifier": department_verifier("OPS"),
    }


# --- P1: SIP and Lumpsum are processed by Operations, never by RM ------------------------------


@pytest.mark.parametrize("product", ["SIP", "LUMPSUM"])
def test_sip_and_lumpsum_lead_goes_to_the_rm_and_only_the_request_to_operations(
    member, client_for, product
):
    from apps.accounts import roles

    from .test_workflow import rm_first_request

    people = {
        "source": member("RM"),
        "rm": member("RM", held=(roles.EMPLOYEE, roles.RELATIONSHIP_MANAGER)),
    }
    other_rm, ops, loan = member("RM"), member("OPS"), member("LOAN")
    row = _submit(
        client_for(people["source"]),
        {
            "product": product,
            "name": "Meera Kapoor",
            "mobile": "98290 11122",
            "assigned_rm": people["rm"].employee.pk,
        },
    )
    # RM first: the lead is with the RM, NOT in the Operations queue
    assert row["processing_employee"]["id"] == people["rm"].employee.pk
    assert client_for(ops).get(SUBMIT, {"view": "queue"}).json()["results"] == []
    _, rid = rm_first_request(
        client_for, people, product, name="Second Person", mobile="97110 22233"
    )
    queue = client_for(ops).get(SUBMIT, {"view": "queue"}).json()["results"]
    assert [q["id"] for q in queue] == [rid]
    assert client_for(other_rm).get(SUBMIT, {"view": "queue"}).json()["results"] == []
    assert client_for(loan).get(SUBMIT, {"view": "queue"}).json()["results"] == []
    # an RM colleague cannot claim it; an Operations employee can
    request = client_for(ops).get(f"{SUBMIT}{rid}/").json()
    denied = client_for(other_rm).post(
        f"{SUBMIT}{rid}/assign/", {"version": request["version"], "claim": True}, format="json"
    )
    assert denied.status_code in (403, 404)
    assert _claim(client_for(ops), request)["processing_employee"]["id"] == ops.employee.pk


def test_assignment_of_an_operations_request_only_to_operations_staff(
    member, client_for, admin_user
):
    from apps.accounts import roles

    from .test_workflow import rm_first_request

    people = {
        "source": member("RM"),
        "rm": member("RM", held=(roles.EMPLOYEE, roles.RELATIONSHIP_MANAGER)),
    }
    rm2, ops = member("RM"), member("OPS")
    _, rid = rm_first_request(client_for, people)
    version = client_for(admin_user).get(f"{SUBMIT}{rid}/").json()["version"]
    url = f"{SUBMIT}{rid}/assign/"
    bad = client_for(admin_user).post(
        url, {"version": version, "employee": rm2.employee.pk}, format="json"
    )
    assert bad.status_code == 400
    good = client_for(admin_user).post(
        url, {"version": version, "employee": ops.employee.pk}, format="json"
    )
    assert good.status_code == 200
    # the RM lead itself is never assigned like a queue item: it is moved with the RM action


# --- P4: one employee contract {id, full_name} -------------------------------------------------


def test_source_and_processing_employees_are_returned_as_id_and_full_name(sip_flow, client_for):
    seen = client_for(sip_flow["source"]).get(f"{SUBMIT}{sip_flow['row']['id']}/").json()
    assert seen["source_employee"] == {
        "id": sip_flow["source"].employee.pk,
        "full_name": "Sonia Source",
    }
    assert seen["processing_employee"] == {
        "id": sip_flow["ops"].employee.pk,
        "full_name": "Omkar Ops",
    }


# --- P3: transaction candidates and linking ----------------------------------------------------


def test_candidates_are_limited_to_the_product_open_unlinked_and_the_processing_employee(
    sip_flow, member, client_for
):
    f = sip_flow
    lump = _txn(
        member("RM"), "LUMPSUM_MF", "LS-1", amount=100000, annual=100000, frequency="ONE_TIME"
    )
    rejected = _txn(member("RM"), "SIP", "SIP-REJ")
    crm.decide_transaction(
        actor=f["verifier"],
        txn_id=rejected.pk,
        version=rejected.version,
        decision="REJECTED",
        note="wrong",
    )
    url = f"{SUBMIT}{f['row']['id']}/transaction-candidates/"
    ids = [r["id"] for r in f["api"].get(url).json()]
    assert f["txn"].pk in ids and lump.pk not in ids and rejected.pk not in ids
    assert f["api"].get(url, {"q": "SIP-1"}).json()[0]["id"] == f["txn"].pk
    assert f["api"].get(url, {"q": "NOPE"}).json() == []
    # the source employee is not the processor: no candidate list for them
    assert client_for(f["source"]).get(url).status_code == 403


def test_linking_shows_the_transaction_and_its_verification_status_and_credits_only_on_verification(
    sip_flow, client_for
):
    f = sip_flow
    linked = _link(f["api"], f["row"], f["txn"])
    assert linked.status_code == 200, linked.content
    body = linked.json()
    assert body["linked_transaction"]["id"] == f["txn"].pk
    assert body["linked_transaction"]["status"] == "SUBMITTED"
    assert body["stage"]["source"] == "crm" and not SourcingCredit.objects.exists()
    # candidates exclude it once linked to this prospect? (still offered to its own prospect)
    crm.decide_transaction(
        actor=f["verifier"],
        txn_id=f["txn"].pk,
        version=f["txn"].version,
        decision="VERIFIED",
        evidence_ref="First instalment cleared 21-Nov",
    )
    credit = SourcingCredit.objects.get()
    assert credit.source_employee_id == f["source"].employee.pk and credit.product == "SIP"
    seen = client_for(f["source"]).get(f"{SUBMIT}{f['row']['id']}/").json()
    assert seen["status"] == "COMPLETED"
    assert (
        seen["linked_transaction"]["status"] == "VERIFIED" and seen["credit"]["state"] == "CREDITED"
    )


def test_a_transaction_cannot_be_linked_to_two_prospects_and_credit_is_not_duplicated(
    sip_flow, member, client_for, submit_payload
):
    f = sip_flow
    assert _link(f["api"], f["row"], f["txn"]).status_code == 200
    api2 = client_for(f["ops"])
    other_row = _sip_request(
        client_for,
        {"source": f["source"], "rm": f["rm"]},
        api2,
        name="Different Person",
        mobile="9000000001",
    )
    other = _claim(api2, other_row)
    again = _link(api2, other, f["txn"])
    assert again.status_code == 409
    # the candidates of the second prospect no longer offer it
    ids = [r["id"] for r in api2.get(f"{SUBMIT}{other['id']}/transaction-candidates/").json()]
    assert f["txn"].pk not in ids
    crm.decide_transaction(
        actor=f["verifier"],
        txn_id=f["txn"].pk,
        version=f["txn"].version,
        decision="VERIFIED",
        evidence_ref="E",
    )
    assert SourcingCredit.objects.count() == 1


def test_only_the_assigned_processing_employee_or_admin_can_link(
    sip_flow, member, client_for, admin_user
):
    f = sip_flow
    stranger = member("OPS")
    assert _link(client_for(stranger), f["row"], f["txn"]).status_code in (403, 404)
    assert _link(client_for(f["source"]), f["row"], f["txn"]).status_code == 403
    assert _link(client_for(admin_user), f["row"], f["txn"]).status_code == 200


def test_a_reversal_reverses_the_sourcing_credit_and_the_screen_shows_it(sip_flow, client_for):
    f = sip_flow
    _link(f["api"], f["row"], f["txn"])
    crm.decide_transaction(
        actor=f["verifier"],
        txn_id=f["txn"].pk,
        version=f["txn"].version,
        decision="VERIFIED",
        evidence_ref="E",
    )
    f["txn"].refresh_from_db()
    crm.reverse_transaction(
        actor=f["verifier"], txn_id=f["txn"].pk, version=f["txn"].version, reason="Mandate bounced"
    )
    assert SourcingCredit.objects.get().state == CreditState.REVERSED
    seen = client_for(f["source"]).get(f"{SUBMIT}{f['row']['id']}/").json()
    assert (
        seen["linked_transaction"]["status"] == "REVERSED" and seen["credit"]["state"] == "REVERSED"
    )


# --- P2: the Insurance Type ---------------------------------------------------------------------


def test_an_insurance_prospect_needs_an_insurance_type(member, client_for, submit_payload):
    body = submit_payload("INSURANCE")
    body.pop("insurance_type")
    r = client_for(member("RM")).post(SUBMIT, body, format="json")
    assert r.status_code == 400 and "insurance_type" in r.content.decode()


def test_an_insurance_type_that_needs_details_requires_them(member, client_for, submit_payload):
    other = InsuranceOption.objects.create(
        kind=OptionKind.INSURANCE_TYPE,
        code="ODD",
        label="Other kind",
        requires_details=True,
        sort_order=99,
    )
    api = client_for(member("RM"))
    r = api.post(SUBMIT, submit_payload("INSURANCE", insurance_type=other.pk), format="json")
    assert r.status_code == 400 and "insurance_type_details" in r.content.decode()
    ok = api.post(
        SUBMIT,
        submit_payload("INSURANCE", insurance_type=other.pk, insurance_type_details="Pet cover"),
        format="json",
    )
    assert ok.status_code == 201, ok.content
    assert (
        Prospect.objects.get(pk=ok.json()["insurance_prospect"]).insurance_type_details
        == "Pet cover"
    )


# --- P5: the source employee follows stage, calls and responsible employee ---------------------


def test_the_source_sees_the_insurance_stage_calls_and_responsible_employee(
    member, client_for, submit_payload
):
    rm = member("RM", name="Rita RM")
    manager = member(
        "INS", held=("Employee", "Insurance", "Insurance Manager"), name="Maya Manager"
    )
    processor = member("INS", held=("Employee", "Insurance"), name="Ishaan Processor")
    row = _submit(client_for(rm), submit_payload("INSURANCE"))
    client_for(manager).post(
        f"{SUBMIT}{row['id']}/assign/",
        {"version": row["version"], "employee": processor.employee.pk},
        format="json",
    )
    ip = Prospect.objects.get(pk=row["insurance_prospect"])
    InsuranceContact.objects.create(
        prospect=ip,
        contacted_at="2026-12-01T10:30:00+05:30",
        mode="CALL",
        outcome="CONNECTED",
        notes="Quote shared",
        logged_by=processor,
    )
    seen = client_for(rm).get(f"{SUBMIT}{row['id']}/").json()
    assert seen["processing_employee"]["full_name"] == "Ishaan Processor"
    assert seen["stage"]["source"] == "insurance" and seen["stage"]["code"] == ip.status
    timeline = client_for(rm).get(f"{SUBMIT}{row['id']}/events/").json()
    assert any(
        e["origin"] == "insurance" and e["kind"] == "CALL" and "Quote shared" in e["note"]
        for e in timeline
    )
    assert {e["origin"] for e in timeline} == {"sourcing", "insurance"}


def test_any_employee_can_read_the_insurance_types_for_the_form(
    member, client_for, ins_type, make_user
):
    rows = (
        client_for(member("RM")).get("/api/v1/sourcing/insurance-types/").json()["insurance_types"]
    )
    assert {"id", "code", "label", "requires_details"} <= set(rows[0]) and ins_type.pk in [
        r["id"] for r in rows
    ]
    # while the Insurance module's own endpoint stays closed to a non-Insurance employee
    assert client_for(member("RM")).get("/api/v1/insurance/options/").status_code in (403, 404)
    # a login without an employee record has no business sourcing
    assert (
        client_for(make_user(roles.EMPLOYEE, email="noemp@example.com"))
        .get("/api/v1/sourcing/insurance-types/")
        .status_code
        == 403
    )
