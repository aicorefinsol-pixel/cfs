"""One Business Leads experience (8 Dec 2026): any employee creates a lead, SIP / Lumpsum needs
a chosen RM that an ordinary employee can load, an RM raising business from a client profile
creates a lead (never a stand-alone transaction), the Insurance record and CRM transactions hang
off the one lead, and nothing is duplicated or double credited."""

import pytest
from django.utils import timezone

from apps.clients.models import Client
from apps.crm.models import BusinessTransaction
from apps.insurance.models import Prospect
from apps.sourcing.models import SourcedProspect, SourcedProspectEvent, SourcingCredit

from .conftest import *  # noqa: F401,F403
from .conftest import SUBMIT
from .test_sourcing_flow import _submit, loan_flow  # noqa: F401  (loan_flow is a fixture)
from .test_workflow import people, ws  # noqa: F401  (people is a fixture)

pytestmark = pytest.mark.django_db

LEADS = "/api/v1/lead-management/"


def test_any_employee_can_load_the_eligible_rm_list_and_it_is_only_active_rms(people, client_for):
    p = people
    r = client_for(p["source"]).get(f"{LEADS}rm-options/")
    assert r.status_code == 200
    names = {x["full_name"] for x in r.json()}
    assert {"Ravi RM", "Rhea RM"} <= names and "Omkar Ops" not in names
    assert set(r.json()[0]) == {"id", "full_name", "department"}  # nothing else about the person
    # the older processor-only endpoint keeps its own rule
    assert (
        client_for(p["source"])
        .get(f"{SUBMIT.rstrip('/').rsplit('/', 1)[0]}/relationship-managers/")
        .status_code
        == 403
    )
    # anonymous callers get nothing
    from rest_framework.test import APIClient

    assert APIClient().get(f"{LEADS}rm-options/").status_code in (401, 403)


@pytest.mark.parametrize("product", ["SIP", "LUMPSUM"])
def test_sip_and_lumpsum_need_a_selected_rm_and_the_selected_rm_receives_it(
    people, client_for, product
):
    p = people
    creator, rm = client_for(p["ops"]), client_for(p["rm"])  # a non-RM employee creates it
    payload = {
        "product": product,
        "name": "Meera Kapoor",
        "mobile": "98290 11122",
        "estimated_value": "500000",
    }
    missing = creator.post(SUBMIT, payload, format="json")
    assert missing.status_code == 400 and "assigned_rm" in missing.json()["fields"]
    not_rm = creator.post(SUBMIT, {**payload, "assigned_rm": p["ops2"].employee.pk}, format="json")
    assert not_rm.status_code == 400 and "assigned_rm" in not_rm.json()["fields"]
    row = _submit(creator, {**payload, "assigned_rm": p["rm"].employee.pk})
    # the selected RM receives it; the creator keeps it under Sent by Me and stays
    # the permanent source
    assert [r["id"] for r in rm.get(LEADS, {"view": "received"}).json()["results"]] == [row["id"]]
    assert [r["id"] for r in creator.get(LEADS, {"view": "sent"}).json()["results"]] == [row["id"]]
    lead = SourcedProspect.objects.get(pk=row["id"])
    assert (
        lead.source_employee_id == p["ops"].employee.pk
        and lead.assigned_rm_id == p["rm"].employee.pk
    )
    assert lead.workflow == "RM_FIRST" and lead.processing_employee_id == p["rm"].employee.pk
    # another RM cannot see it
    assert client_for(p["rm2"]).get(f"{SUBMIT}{row['id']}/").status_code == 404


def test_rm_submit_business_from_a_client_profile_creates_one_lead_and_no_standalone_transaction(
    people, client_for
):
    p = people
    own = Client.objects.create(
        client_code="CFS-00701",
        name="Asha Verma",
        mobile_raw="9829033344",
        mobile_normalized="9829033344",
        assigned_rm=p["rm"].employee,
        onboarded_at=timezone.now(),
        created_by=p["rm"],
    )
    rm = client_for(p["rm"])
    before_clients, before_txns = Client.objects.count(), BusinessTransaction.objects.count()
    # name and mobile come from the client; the RM chooses the product, value and
    # (here) themself as the RM
    row = _submit(
        rm,
        {
            "product": "SIP",
            "existing_client": own.pk,
            "assigned_rm": p["rm"].employee.pk,
            "estimated_value": "25000",
        },
    )
    lead = SourcedProspect.objects.get(pk=row["id"])
    assert (lead.name, lead.mobile, lead.existing_client_id, lead.origin) == (
        "Asha Verma",
        "9829033344",
        own.pk,
        "RM_CLIENT",
    )
    assert (
        lead.source_employee_id == p["rm"].employee.pk
        and lead.assigned_rm_id == p["rm"].employee.pk
    )
    # the same lead is in Sent by Me and in the RM's Received queue: one record
    assert [r["id"] for r in rm.get(LEADS, {"view": "sent"}).json()["results"]] == [row["id"]]
    assert [r["id"] for r in rm.get(LEADS, {"view": "received"}).json()["results"]] == [row["id"]]
    # nothing else was created: no second client, no CRM transaction, no second lead on a repeat
    assert (
        Client.objects.count() == before_clients
        and BusinessTransaction.objects.count() == before_txns
    )
    assert (
        rm.post(
            SUBMIT,
            {"product": "SIP", "existing_client": own.pk, "assigned_rm": p["rm"].employee.pk},
            format="json",
        ).status_code
        == 409
    )
    assert SourcedProspect.objects.count() == 1


def test_rm_can_hand_a_sip_lead_to_another_rm_and_stays_the_source(people, client_for):
    p = people
    own = Client.objects.create(
        client_code="CFS-00702",
        name="Bina Rao",
        mobile_raw="9829044455",
        mobile_normalized="9829044455",
        assigned_rm=p["rm"].employee,
        onboarded_at=timezone.now(),
        created_by=p["rm"],
    )
    row = _submit(
        client_for(p["rm"]),
        {"product": "LUMPSUM", "existing_client": own.pk, "assigned_rm": p["rm2"].employee.pk},
    )
    lead = SourcedProspect.objects.get(pk=row["id"])
    assert (
        lead.source_employee_id == p["rm"].employee.pk
        and lead.assigned_rm_id == p["rm2"].employee.pk
    )
    assert [
        r["id"] for r in client_for(p["rm2"]).get(LEADS, {"view": "received"}).json()["results"]
    ] == [row["id"]]


def test_insurance_lead_reaches_insurance_queue_and_resolves_old_prospect_to_it(
    people, client_for, member, ins_type
):
    p = people
    ins = member("INS", name="Ishaan Insurance")
    row = _submit(
        client_for(p["ops"]),
        {
            "product": "INSURANCE",
            "name": "Dev Patel",
            "mobile": "98290 55566",
            "insurance_type": ins_type.pk,
            "estimated_value": "30000",
        },
    )
    lead = SourcedProspect.objects.get(pk=row["id"])
    assert (
        Prospect.objects.count() == 1 and lead.insurance_prospect_id == Prospect.objects.get().pk
    )  # one domain record
    assert [
        r["id"] for r in client_for(ins).get(LEADS, {"view": "received"}).json()["results"]
    ] == [row["id"]]
    assert [
        r["id"] for r in client_for(p["ops"]).get(LEADS, {"view": "sent"}).json()["results"]
    ] == [row["id"]]
    w = ws(client_for(ins), row["id"])
    assert w["insurance_record"] == {"prospect_id": lead.insurance_prospect_id}
    # the old Insurance Prospect id resolves to the canonical lead for people who may
    # see it, 404 for others
    link = client_for(ins).get(f"{LEADS}by-insurance-prospect/{lead.insurance_prospect_id}/")
    assert link.status_code == 200 and link.json() == {"id": lead.pk, "lead_no": lead.lead_no}
    assert (
        client_for(p["rm2"])
        .get(f"{LEADS}by-insurance-prospect/{lead.insurance_prospect_id}/")
        .status_code
        == 404
    )
    assert client_for(ins).get(f"{LEADS}by-insurance-prospect/999999/").status_code == 404


def test_loan_lead_keeps_source_referring_rm_and_manager_separate(people, client_for):
    p = people
    row = _submit(
        client_for(p["ops"]),
        {
            "product": "LOAN",
            "name": "Kavita Joshi",
            "mobile": "98290 77788",
            "assigned_rm": p["rm"].employee.pk,
            "loan_need": "Home loan",
            "documents_held": ["PAN"],
            "estimated_value": "4000000",
        },
    )
    lead = SourcedProspect.objects.get(pk=row["id"])
    assert (
        lead.source_employee_id == p["ops"].employee.pk
        and lead.assigned_rm_id == p["rm"].employee.pk
    )
    assert (
        lead.processing_employee_id is None
    )  # the Loan Manager is whoever claims it; never the RM
    assert [
        r["id"] for r in client_for(p["rm"]).get(LEADS, {"view": "received"}).json()["results"]
    ] == [row["id"]]


def test_linked_transaction_shows_on_the_lead_once_and_gives_one_source_credit(
    loan_flow, client_for
):  # noqa: F811
    from apps.crm import services as crm

    f = loan_flow
    url = f"{SUBMIT}{f['row']['id']}/link-transaction/"
    first = f["api"].post(
        url, {"version": f["row"]["version"], "transaction": f["txn"].pk}, format="json"
    )
    assert first.status_code == 200, first.content
    version = first.json()["version"]
    again = f["api"].post(url, {"version": version, "transaction": f["txn"].pk}, format="json")
    assert (
        again.status_code == 200 and again.json()["version"] == version
    )  # idempotent: nothing changed
    assert (
        SourcedProspectEvent.objects.filter(prospect_id=f["row"]["id"], kind="LINKED").count() == 1
    )
    w = ws(f["api"], f["row"]["id"])
    assert [t["id"] for t in w["business_transactions"]] == [f["txn"].pk]
    assert (
        w["business_transactions"][0]["amount"] == "2500000.00"
        and w["business_transactions"][0]["reference"] == "LN-1"
    )
    crm.decide_transaction(
        actor=f["verifier"],
        txn_id=f["txn"].pk,
        version=f["txn"].version,
        decision="VERIFIED",
        evidence_ref="Disbursement letter",
    )
    assert (
        SourcingCredit.objects.count() == 1
        and SourcingCredit.objects.get().source_employee_id == f["rm"].employee.pk
    )
    # the creating RM sees the transaction on their own lead; the source is credited,
    # not the Loan Manager
    assert [t["id"] for t in ws(client_for(f["rm"]), f["row"]["id"])["business_transactions"]] == [
        f["txn"].pk
    ]
    # a different lead cannot take the same transaction (no duplicate attribution)
    other = _submit(
        client_for(f["rm"]), {"product": "LOAN", "name": "Someone Else", "mobile": "98290 99900"}
    )
    oapi = f["api"]
    claimed = oapi.post(
        f"{SUBMIT}{other['id']}/assign/",
        {"version": other["version"], "claim": True},
        format="json",
    ).json()
    dup = oapi.post(
        f"{SUBMIT}{other['id']}/link-transaction/",
        {"version": claimed["version"], "transaction": f["txn"].pk},
        format="json",
    )
    assert dup.status_code == 409 and SourcingCredit.objects.count() == 1


def test_list_rows_carry_conversion_and_payment_fields_and_filter_by_stage(people, client_for):
    p = people
    row = _submit(
        client_for(p["source"]), {"product": "LOAN", "name": "Row Check", "mobile": "98290 12121"}
    )
    stage = SourcedProspect.objects.get(pk=row["id"]).stage
    got = client_for(p["source"]).get(LEADS, {"view": "sent", "stage": stage}).json()["results"]
    assert [r["id"] for r in got] == [row["id"]]
    r = got[0]
    assert (
        r["converted"] is False
        and r["actual_amount"] is None
        and r["payment_status"] is None
        and r["origin"] == "LEADS"
    )
    assert (
        client_for(p["source"]).get(LEADS, {"view": "sent", "stage": "NOPE"}).json()["results"]
        == []
    )


# --- 8 Dec 2026 audit corrections ---------------------------------------------------------------


def _client(p, code="CFS-00801", mobile="9829055566", rm="rm"):
    return Client.objects.create(
        client_code=code,
        name="Nisha Bhatt",
        mobile_raw=mobile,
        mobile_normalized=mobile,
        assigned_rm=p[rm].employee,
        onboarded_at=timezone.now(),
        created_by=p[rm],
    )


def test_a_non_rm_links_an_existing_client_only_with_that_clients_own_mobile(people, client_for):
    p = people
    c = _client(p)
    creator = client_for(p["ops"])
    ok = _submit(
        creator,
        {
            "product": "INSURANCE",
            "name": "Nisha Bhatt",
            "mobile": "98290 55566",
            "existing_client": c.pk,
            "insurance_type": _ins_type_id(),
        },
    )
    lead = SourcedProspect.objects.get(pk=ok["id"])
    assert lead.existing_client_id == c.pk and lead.source_employee_id == p["ops"].employee.pk
    # the client's RM is untouched by someone else raising business on the client
    c.refresh_from_db()
    assert c.assigned_rm_id == p["rm"].employee.pk
    # a guessed client id with a different mobile is refused: no way to attach or probe
    # unrelated clients
    bad = creator.post(
        SUBMIT,
        {"product": "LOAN", "name": "Someone", "mobile": "9000011111", "existing_client": c.pk},
        format="json",
    )
    assert bad.status_code == 400 and "existing_client" in bad.json()["fields"]


def test_client_match_is_an_exact_mobile_lookup_returning_only_what_linking_needs(
    people, client_for
):
    p = people
    c = _client(p)
    api = client_for(p["ops"])
    hit = api.get(f"{LEADS}client-match/", {"mobile": "98290 55566"}).json()["match"]
    assert hit == {
        "id": c.pk,
        "name": "Nisha Bhatt",
        "rm": {"id": p["rm"].employee.pk, "full_name": p["rm"].employee.full_name},
    }
    assert (
        api.get(f"{LEADS}client-match/", {"mobile": "982905556"}).json()["match"] is None
    )  # partial: no browsing
    assert api.get(f"{LEADS}client-match/", {"mobile": "9999999999"}).json()["match"] is None
    c.is_active = False
    c.save()
    assert api.get(f"{LEADS}client-match/", {"mobile": "9829055566"}).json()["match"] is None
    from rest_framework.test import APIClient

    assert APIClient().get(f"{LEADS}client-match/", {"mobile": "9829055566"}).status_code in (
        401,
        403,
    )


def test_the_clients_own_rm_does_not_have_to_select_themself_for_sip_or_lumpsum(people, client_for):
    p = people
    c = _client(p)
    rm = client_for(p["rm"])
    row = _submit(
        rm, {"product": "LUMPSUM", "existing_client": c.pk, "estimated_value": "300000"}
    )  # no assigned_rm sent
    lead = SourcedProspect.objects.get(pk=row["id"])
    assert (
        lead.assigned_rm_id == p["rm"].employee.pk
        and lead.source_employee_id == p["rm"].employee.pk
    )
    # but another RM raising SIP on this client must still choose an RM
    other = client_for(p["rm2"]).post(
        SUBMIT,
        {"product": "SIP", "name": "Nisha Bhatt", "mobile": "9829055566", "existing_client": c.pk},
        format="json",
    )
    assert other.status_code == 400 and "assigned_rm" in other.json()["fields"]


def _ins_type_id():
    from apps.insurance.models import InsuranceOption, OptionKind

    return (
        InsuranceOption.objects.filter(kind=OptionKind.INSURANCE_TYPE)
        .exclude(code="OTHER")
        .first()
        .pk
    )


def test_an_insurance_employee_can_source_an_insurance_lead_and_process_it_once_assigned(
    people, client_for, member, ins_type
):
    from apps.accounts import roles
    from apps.sourcing.models import LeadStageSla

    proc = member("INS", held=(roles.EMPLOYEE, roles.INSURANCE), name="Ishaan Self")
    manager = member(
        "INS", held=(roles.EMPLOYEE, roles.INSURANCE, roles.INSURANCE_MANAGER), name="Maya Manager"
    )
    api = client_for(proc)
    row = _submit(
        api,
        {
            "product": "INSURANCE",
            "name": "Own Lead Client",
            "mobile": "9810011122",
            "insurance_type": ins_type.pk,
        },
    )
    # it lands in the Insurance queue; the creator is the permanent source and sees it
    # under Sent by me
    assert [r["id"] for r in api.get(LEADS, {"view": "sent"}).json()["results"]] == [row["id"]]
    lead = SourcedProspect.objects.get(pk=row["id"])
    assert lead.source_employee_id == proc.employee.pk
    # an Insurance employee cannot self-claim an Insurance lead (existing rule); the
    # manager assigns it
    claim = api.post(
        f"{SUBMIT}{row['id']}/assign/", {"version": row["version"], "claim": True}, format="json"
    )
    assert claim.status_code == 403
    r = client_for(manager).post(
        f"{SUBMIT}{row['id']}/assign/",
        {"version": row["version"], "employee": proc.employee.pk, "reason": "own lead"},
        format="json",
    )
    assert r.status_code == 200
    # now the same person is source AND processor: they can work it (first contact), and
    # the source never changes
    ws_ = api.get(f"{SUBMIT}{row['id']}/workspace/").json()
    assert ws_["abilities"]["can_work"] is True or ws_["lead"]["abilities"].get(
        "can_log_contact", True
    )
    contact = api.post(
        f"{SUBMIT}{row['id']}/contacts/",
        {"contacted_at": timezone.now().isoformat(), "outcome": "INTERESTED", "notes": "called"},
        format="json",
    )
    assert contact.status_code in (200, 201), contact.content
    lead.refresh_from_db()
    assert (
        lead.source_employee_id == proc.employee.pk
        and lead.processing_employee_id == proc.employee.pk
    )
    assert LeadStageSla.objects.filter(prospect=lead).exists()
