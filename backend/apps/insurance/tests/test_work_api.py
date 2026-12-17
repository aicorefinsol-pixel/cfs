"""The Insurance work API over HTTP: what each endpoint does, who is refused, and what the
answers do (not) carry."""

import pytest

from apps.crm.tests.conftest import (  # shared CRM fixtures
    assign,
    assigned_lead,
    client_obj,
    convert,
    dm,
    make_lead,
    payload,
    rm2_emp,
    rm_emp,
)
from apps.crm.tests.intake_support import fresh
from apps.insurance import work
from apps.insurance.models import InsuranceClient, InsuranceCrmLink

from .test_work_decisions import SAME_MOBILE, legacy
from .work_support import (  # shared fixtures
    OVERSIGHT,
    WORK,
    author,
    crm_verifier,
    give_access,
    held_record,
    holder,
    insured,
    item_of,
    make_reviewer,
    manual_record,
    reload,
    reviewer,
    verified_business,
    verify_existing,
)

__all__ = [
    "assign",
    "assigned_lead",
    "author",
    "client_obj",
    "convert",
    "crm_verifier",
    "dm",
    "holder",
    "insured",
    "legacy",
    "make_lead",
    "make_reviewer",
    "payload",
    "reviewer",
    "rm2_emp",
    "rm_emp",
    "verified_business",
]

pytestmark = pytest.mark.django_db


def _post(api, url, **data):
    return api.post(url, data, format="json")


def _action(api, item, action, **data):
    return _post(api, f"{WORK}{item.pk}/{action}/", version=reload(item).version, **data)


def test_the_reviewer_journey_from_queue_to_correction(reviewer, verified_business, client_for):
    item = item_of(verified_business())
    api = client_for(fresh(reviewer))

    rows = api.get(WORK).json()["results"]
    assert [(r["id"], r["next_action"]) for r in rows] == [(item.pk, "Start the review")]
    assert api.get(f"{WORK}summary/").json()["open"] == 1
    assert api.get(f"{WORK}{item.pk}/").status_code == 200

    started = _action(api, item, "start")
    assert started.status_code == 200 and started.json()["status"] == "PROCESSING"
    assert started.json()["next_action"] == "Create a new record or verify an existing one"
    again = _action(api, item, "start")  # starting twice changes nothing
    assert again.json()["version"] == started.json()["version"]

    created = _action(api, item, "create-record", note="")
    assert created.status_code == 200, created.content
    assert (created.json()["status"], created.json()["next_action"]) == ("VERIFIED", "Complete")
    done = api.get(f"{WORK}?view=completed").json()["results"]
    assert [r["id"] for r in done] == [item.pk]
    assert api.get(WORK).json()["results"] == []

    link = InsuranceCrmLink.objects.get(work_item=item, status="ACTIVE")
    links_url = f"/api/v1/insurance/clients/{link.insurance_client_id}/crm-links/"
    assert api.get(links_url).status_code == 404  # deciding the identity opens no record
    InsuranceClient.objects.filter(pk=link.insurance_client_id).update(
        responsible_employee=reviewer.employee
    )
    links = api.get(links_url)
    assert links.status_code == 200, links.content
    assert [row["id"] for row in links.json()] == [link.pk]

    revoked = _post(api, f"/api/v1/insurance/crm-links/{link.pk}/revoke/", reason="Wrong person")
    assert revoked.status_code == 200, revoked.content
    assert revoked.json()["status"] != "VERIFIED"
    link.refresh_from_db()
    assert link.status == "REVOKED"


def test_only_an_eligible_verifier_may_open_the_reviewer_endpoints(
    reviewer, author, crm_verifier, verified_business, client_for
):
    item = item_of(verified_business())
    for user in (author, crm_verifier):  # a manager filed elsewhere, and a non-Insurance role
        api = client_for(fresh(user))
        for url in (WORK, f"{WORK}summary/", f"{WORK}{item.pk}/"):
            assert api.get(url).status_code == 403, (user.email, url)
        assert _action(api, item, "start").status_code == 403
    assert client_for(fresh(reviewer)).get(f"{WORK}999999/").status_code == 404
    assert reload(item).status == "ASSIGNED"


def test_a_returned_item_goes_to_somebody_else(make_reviewer, verified_business, client_for):
    first, second = make_reviewer("return.one"), make_reviewer("return.two")
    item = item_of(verified_business())
    holder_user = first if item.assignee_id == first.employee.pk else second
    other = second if holder_user is first else first

    api = client_for(fresh(holder_user))
    assert _action(api, item, "return", reason="  ").status_code == 400
    returned = _action(api, item, "return", reason="I know this person")
    assert returned.status_code == 200, returned.content
    assert reload(item).assignee_id == other.employee.pk


def test_management_runs_the_sweep_and_asks_for_another_reviewer(
    make_reviewer, verified_business, admin_user, client_for
):
    first = make_reviewer("only.reviewer")
    item = item_of(verified_business())
    management = client_for(admin_user)

    run = _post(management, f"{OVERSIGHT}run/")
    assert run.status_code == 200 and run.json()["failed"] == 0, run.content

    alone = _post(management, f"{OVERSIGHT}{item.pk}/reassign/")
    assert alone.status_code == 409, alone.content
    assert reload(item).assignee_id == first.employee.pk  # nothing was taken away

    second = make_reviewer("second.reviewer")
    moved = _post(management, f"{OVERSIGHT}{item.pk}/reassign/")
    assert moved.status_code == 200, moved.content
    assert reload(item).assignee_id == second.employee.pk
    assert not {"client_code", "client_name", "rm_name"} & set(moved.json())

    assert _post(management, f"{OVERSIGHT}999999/reassign/").status_code == 404
    reviewer_api = client_for(fresh(first))
    assert _post(reviewer_api, f"{OVERSIGHT}{item.pk}/reassign/").status_code == 403
    assert _post(reviewer_api, f"{OVERSIGHT}run/").status_code == 403


def test_a_manager_grants_one_item_access_and_learns_only_its_state(
    reviewer, author, verified_business, client_for
):
    record = manual_record(author, None, name="Family Member", mobile=SAME_MOBILE)
    item = item_of(verified_business())
    assert reload(item).assignee_id is None
    assert work.next_action(reload(item)) == "A reviewer needs access to a record"

    api = client_for(fresh(author))
    listed = api.get(f"{WORK}access-requests/").json()["results"]
    assert [row["work_item"] for row in listed] == [item.pk]
    record.refresh_from_db()
    granted = _post(
        api,
        f"{WORK}access-requests/{item.pk}/grant/",
        insurance_client=record.pk,
        client_version=record.version,
        reviewer=reviewer.employee.pk,
        reason="Needed to compare identity",
    )
    assert granted.status_code == 200, granted.content
    assert set(granted.json()) == {"id", "status", "status_label", "attention"}
    assert reload(item).assignee_id == reviewer.employee.pk


def test_an_earlier_verification_is_applied_only_when_one_exists_and_still_holds(
    reviewer, author, holder, verified_business, insured, client_for, monkeypatch
):
    record = held_record(author, holder, name=insured.name, mobile=SAME_MOBILE)
    first = give_access(author, item_of(verified_business("AV-1")), record, reviewer)
    api = client_for(fresh(reviewer))

    nothing_yet = _action(api, first, "apply-verified", insurance_client=record.pk)
    assert nothing_yet.status_code == 409, nothing_yet.content
    missing = _action(api, first, "apply-verified", insurance_client=999999)
    assert missing.status_code == 404
    verify_existing(reviewer, first, record)

    monkeypatch.setattr(work, "try_reuse", lambda item: False)  # not applied automatically
    second = give_access(author, item_of(verified_business("AV-2")), record, reviewer)
    applied = _action(api, second, "apply-verified", insurance_client=record.pk)
    assert applied.status_code == 200, applied.content
    link = InsuranceCrmLink.objects.get(work_item=second, status="ACTIVE")
    assert link.method == "PRIOR_VERIFICATION" and link.source_link.work_item_id == first.pk

    third = give_access(author, item_of(verified_business("AV-3")), record, reviewer)
    InsuranceClient.objects.filter(pk=record.pk).update(is_active=False)
    inactive = _action(api, third, "apply-verified", insurance_client=record.pk)
    assert inactive.status_code == 409, inactive.content
    assert not InsuranceCrmLink.objects.filter(work_item=third).exists()


def test_the_record_owner_hands_over_only_a_record_the_workflow_created(
    make_reviewer, verified_business, client_for
):
    owner = make_reviewer("record.owner")
    item = item_of(verified_business("HO-1"))
    api = client_for(fresh(owner))
    assert _action(api, item, "create-record").status_code == 200
    record = InsuranceCrmLink.objects.get(work_item=item, status="ACTIVE").insurance_client
    url = f"/api/v1/insurance/clients/{record.pk}/handover/"

    assert api.get(url).status_code == 404  # verifying is not owning
    InsuranceClient.objects.filter(pk=record.pk).update(responsible_employee=owner.employee)
    target = make_reviewer("handover.target")
    choices = api.get(url)
    assert choices.status_code == 200, choices.content
    assert target.employee.pk in [row["id"] for row in choices.json()]
    record.refresh_from_db()

    def hand(**overrides):
        data = {
            "version": record.version,
            "responsible_employee": target.employee.pk,
            "reason": "Moving to servicing",
            **overrides,
        }
        return _post(api, url, **data)

    assert hand(reason=" ").status_code == 400
    assert hand(version=record.version + 7).status_code == 409
    assert hand(responsible_employee=owner.employee.pk).status_code == 400
    done = hand()
    assert done.status_code == 200, done.content
    record.refresh_from_db()
    assert record.responsible_employee_id == target.employee.pk


def test_an_earlier_link_is_confirmed_over_the_api(legacy, reviewer, client_for):
    _, receipt, item = legacy
    api = client_for(fresh(reviewer))
    assert work.next_action(reload(item)) == "Confirm or reject the earlier link"
    confirmed = _action(
        api, item, "confirm-legacy", same_person_confirmed=True, evidence_ref="ID file 9"
    )
    assert confirmed.status_code == 200, confirmed.content
    assert confirmed.json()["status"] == "VERIFIED"
    assert InsuranceCrmLink.objects.get(work_item=item, status="ACTIVE").receipt_id == receipt.pk


def test_an_earlier_link_is_rejected_over_the_api(legacy, reviewer, client_for):
    _, _, item = legacy
    api = client_for(fresh(reviewer))
    assert _action(api, item, "reject-legacy", reason=" ").status_code == 400
    rejected = _action(api, item, "reject-legacy", reason="Different person")
    assert rejected.status_code == 200, rejected.content
    assert not InsuranceCrmLink.objects.filter(work_item=item, status="ACTIVE").exists()
