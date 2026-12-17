from datetime import timedelta

import pytest
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.insurance.models import (
    InsuranceContact,
    InsuranceFollowUp,
    Prospect,
)
from apps.org.tests.factories import EmployeeFactory

pytestmark = pytest.mark.django_db

FOLLOWUPS = "/api/v1/insurance/follow-ups/"


def _assign_employee(prospect_id, employee):
    Prospect.objects.filter(pk=prospect_id).update(responsible_employee=employee)


def _create_followup(ins_client, prospect_id, scheduled_at=None):
    return ins_client.post(
        FOLLOWUPS,
        {
            "prospect_id": prospect_id,
            "scheduled_at": (scheduled_at or timezone.now() + timedelta(days=1)).isoformat(),
        },
        format="json",
    )


def _contact_payload(**overrides):
    data = {
        "contacted_at": timezone.now().isoformat(),
        "mode": "CALL",
        "outcome": "CONNECTED",
        "notes": "Discussed insurance requirements.",
    }
    data.update(overrides)
    return data


def test_followup_creation_snapshots_responsible_employee(ins_client, make_prospect, ins_user):
    # Assigned-only model: the creator is the responsible employee by default.
    employee = ins_user.employee
    prospect = make_prospect()
    assert prospect["responsible_employee"]["id"] == employee.pk

    response = _create_followup(ins_client, prospect["id"])

    assert response.status_code == 201, response.content
    followup = InsuranceFollowUp.objects.get(pk=response.json()["id"])
    assert followup.prospect_id == prospect["id"]
    assert followup.assigned_employee_id == employee.pk
    assert followup.status == InsuranceFollowUp.Status.PENDING


def test_followup_creation_requires_responsible_employee(ins_client, make_prospect):
    prospect = make_prospect()
    # Creator-owned prospect without a responsible employee is still in the creator's scope.
    _assign_employee(prospect["id"], None)

    response = _create_followup(ins_client, prospect["id"])

    assert response.status_code == 400, response.content
    assert "prospect" in response.json()["fields"]
    assert not InsuranceFollowUp.objects.exists()


def test_completed_followup_creates_contact_and_audit(ins_client, make_prospect, ins_user):
    prospect = make_prospect()
    created = _create_followup(ins_client, prospect["id"])
    assert created.status_code == 201, created.content

    followup_id = created.json()["id"]
    response = ins_client.post(
        f"{FOLLOWUPS}{followup_id}/complete/",
        _contact_payload(),
        format="json",
    )

    assert response.status_code == 200, response.content
    followup = InsuranceFollowUp.objects.get(pk=followup_id)
    assert followup.status == InsuranceFollowUp.Status.COMPLETED
    assert followup.completed_by == ins_user
    assert followup.completed_at is not None
    assert followup.completed_contact_id is not None

    contact = InsuranceContact.objects.get(pk=followup.completed_contact_id)
    assert contact.prospect_id == prospect["id"]
    assert contact.logged_by == ins_user

    assert AuditLog.objects.filter(
        action="insurance.followup_completed",
        entity_id=str(followup_id),
    ).exists()


def test_followup_cannot_be_completed_twice(ins_client, make_prospect):
    prospect = make_prospect()
    created = _create_followup(ins_client, prospect["id"])
    assert created.status_code == 201, created.content
    followup_id = created.json()["id"]

    first = ins_client.post(
        f"{FOLLOWUPS}{followup_id}/complete/",
        _contact_payload(),
        format="json",
    )
    assert first.status_code == 200, first.content
    contact_count = InsuranceContact.objects.count()

    second = ins_client.post(
        f"{FOLLOWUPS}{followup_id}/complete/",
        _contact_payload(),
        format="json",
    )

    assert second.status_code == 400, second.content
    assert InsuranceContact.objects.count() == contact_count


def test_completion_with_next_followup_creates_a_distinct_followup(
    ins_client, make_prospect, ins_user
):
    employee = ins_user.employee
    prospect = make_prospect()
    created = _create_followup(ins_client, prospect["id"])
    assert created.status_code == 201, created.content
    old_id = created.json()["id"]
    next_time = timezone.now() + timedelta(days=3)

    response = ins_client.post(
        f"{FOLLOWUPS}{old_id}/complete/",
        _contact_payload(next_followup_at=next_time.isoformat()),
        format="json",
    )

    assert response.status_code == 200, response.content

    old = InsuranceFollowUp.objects.get(pk=old_id)
    assert old.status == InsuranceFollowUp.Status.COMPLETED

    new = (
        InsuranceFollowUp.objects.filter(
            prospect_id=prospect["id"],
            scheduled_at=next_time,
            status=InsuranceFollowUp.Status.PENDING,
        )
        .exclude(pk=old_id)
        .first()
    )

    assert new is not None, (
        "next_followup_at should create a new pending follow-up; "
        "the completed follow-up must not be reopened."
    )
    assert new.assigned_employee_id == employee.pk


# --- assigned-only scope (owner decision, Nov 2026) --------------------------------------------


def _followup_for(ins_client, make_prospect):
    prospect = make_prospect()
    created = _create_followup(ins_client, prospect["id"])
    assert created.status_code == 201, created.content
    return prospect, created.json()["id"]


def test_creating_a_prospect_assigns_it_to_the_creator_by_default(make_prospect, ins_user):
    prospect = make_prospect()
    assert prospect["responsible_employee"]["id"] == ins_user.employee.pk


def test_a_non_manager_cannot_assign_a_prospect_to_another_employee(
    ins_client, payload, ins_department
):
    other = EmployeeFactory(department=ins_department)
    response = ins_client.post(
        "/api/v1/insurance/prospects/",
        payload(responsible_employee=other.pk),
        format="json",
    )
    assert response.status_code == 400, response.content
    assert "responsible_employee" in response.json()["fields"]
    assert not Prospect.objects.exists()


def test_a_manager_may_assign_a_prospect_to_another_ins_employee(
    manager_client, payload, ins_department, make_member
):
    other = make_member("other.ins@example.com").employee  # needs a valid Insurance login
    response = manager_client.post(
        "/api/v1/insurance/prospects/",
        payload(responsible_employee=other.pk),
        format="json",
    )
    assert response.status_code == 201, response.content
    assert response.json()["responsible_employee"]["id"] == other.pk


def test_followup_creation_for_an_out_of_scope_or_missing_prospect_is_the_same_404_or_validation(
    ins_client, ins_client_two, make_prospect
):
    mine = make_prospect()
    # A colleague cannot schedule a follow-up on a prospect that is not theirs...
    foreign = _create_followup(ins_client_two, mine["id"])
    missing = _create_followup(ins_client_two, 999999)
    assert foreign.status_code == missing.status_code
    assert foreign.json()["code"] == missing.json()["code"]
    assert not InsuranceFollowUp.objects.exists()


@pytest.mark.parametrize("action", ["complete", "cancel"])
def test_out_of_scope_and_missing_followups_are_404_not_400(
    ins_client, ins_client_two, make_prospect, action
):
    _, followup_id = _followup_for(ins_client, make_prospect)
    body = _contact_payload() if action == "complete" else {}

    foreign = ins_client_two.post(f"{FOLLOWUPS}{followup_id}/{action}/", body, format="json")
    missing = ins_client.post(f"{FOLLOWUPS}999999/{action}/", body, format="json")
    foreign_missing = ins_client_two.post(f"{FOLLOWUPS}999999/{action}/", body, format="json")

    assert foreign.status_code == 404, foreign.content
    assert missing.status_code == 404, missing.content
    assert foreign.json() == foreign_missing.json()
    assert InsuranceFollowUp.objects.get(pk=followup_id).status == InsuranceFollowUp.Status.PENDING
    assert not InsuranceContact.objects.exists()


def test_followup_lists_and_prospect_filters_never_show_a_colleagues_follow_ups(
    ins_client, ins_client_two, make_prospect
):
    prospect, followup_id = _followup_for(ins_client, make_prospect)

    mine = ins_client.get(FOLLOWUPS).json()
    assert [row["id"] for row in mine["results"]] == [followup_id]

    theirs = ins_client_two.get(FOLLOWUPS).json()
    assert theirs["count"] == 0

    assert ins_client_two.get(FOLLOWUPS, {"prospect": prospect["id"]}).status_code == 404


def test_a_colleague_without_the_prospect_cannot_see_its_contacts_or_history(
    ins_client, ins_client_two, make_prospect
):
    prospect = make_prospect()
    base = f"/api/v1/insurance/prospects/{prospect['id']}/"
    for suffix in ("", "contacts/", "history/"):
        assert ins_client_two.get(base + suffix).status_code == 404, suffix
        assert ins_client.get(base + suffix).status_code == 200, suffix
