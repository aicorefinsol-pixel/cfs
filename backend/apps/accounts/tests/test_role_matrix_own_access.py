"""Exact role grants for own-record access (Digital Marketing Executive, Relationship Manager).

test_roles_endpoint compares the API with roles.ROLE_PERMISSIONS, so it cannot notice a wrong
grant on its own. These tests pin the approved matrix literally.
"""

import pytest
from django.contrib.auth.models import Group, Permission

from apps.accounts import roles

pytestmark = pytest.mark.django_db

OWN_RESPONSIBILITIES = "recurring.view_own_responsibilities"
OWN_TASKS = "tasks.view_own_tasks"


def _codes(role):
    group = Group.objects.get(name=role)
    return {
        f"{p.content_type.app_label}.{p.codename}"
        for p in group.permissions.select_related("content_type")
    }


def test_only_the_lead_insurance_and_loan_roles_hold_the_own_access_permissions():
    holders = {
        role for role in roles.ROLE_NAMES if {OWN_RESPONSIBILITIES, OWN_TASKS} & _codes(role)
    }
    # Insurance and Loan (accounts 0023) hold the same two own-access pages; no other role does.
    assert holders == {
        roles.DIGITAL_MARKETING_EXECUTIVE,
        roles.RELATIONSHIP_MANAGER,
        roles.INSURANCE,
        roles.LOAN,
    }


def test_dme_and_rm_hold_exactly_the_approved_grants():
    assert _codes(roles.DIGITAL_MARKETING_EXECUTIVE) == {
        "leads.create_lead",
        "leads.edit_lead_details",
        "leads.override_duplicate",
        "leads.assign_lead",
        "leads.decide_closure",
        "leads.view_all_leads",
        "leads.view_lead_source",
        OWN_TASKS,
        OWN_RESPONSIBILITIES,
        "tasks.create_task",
        "tasks.assign",
        "leads.import_leads",  # 18 Oct: bulk lead import (preview, then commit)
    }
    assert _codes(roles.RELATIONSHIP_MANAGER) == {
        "leads.work_own_leads",
        OWN_TASKS,
        OWN_RESPONSIBILITIES,
        "tasks.create_task",
        "tasks.assign",
        # 18 Oct: own clients, own CRM records, own incentive statements (never all-records).
        "clients.work_own_clients",
        "clients.add_own_client",  # RM Add Client (accounts 0025), the RM role only
        "crm.work_own_activities",
        "incentives.view_own_incentives",
    }


@pytest.mark.parametrize("role", [roles.DIGITAL_MARKETING_EXECUTIVE, roles.RELATIONSHIP_MANAGER])
def test_lead_roles_hold_no_management_or_all_records_responsibility_permission(role):
    forbidden = {
        "recurring.view_all_responsibilities",
        "recurring.manage_team_responsibilities",
        "recurring.manage_all_responsibilities",
        "recurring.manage_schedules",
        "tasks.view_all_tasks",
        "tasks.view_team_tasks",
        "tasks.manage_all_tasks",
        "tasks.manage_team_tasks",
        "tasks.edit_all_tasks",
        "tasks.delete_task",
    }
    assert not (forbidden & _codes(role))


def test_management_roles_keep_their_responsibility_grants():
    assert {
        "recurring.view_all_responsibilities",
        "recurring.manage_all_responsibilities",
    } <= _codes(roles.HR)
    assert {
        "recurring.view_all_responsibilities",
        "recurring.manage_all_responsibilities",
        "recurring.manage_schedules",
    } <= _codes(roles.ADMIN)
    assert "recurring.manage_team_responsibilities" in _codes(roles.OPERATIONS_MANAGER)
    assert _codes(roles.EMPLOYEE) == {"tasks.create_task", "tasks.assign"}


def test_permission_rows_are_not_duplicated():
    for code in (OWN_RESPONSIBILITIES, OWN_TASKS):
        app_label, codename = code.split(".")
        assert (
            Permission.objects.filter(content_type__app_label=app_label, codename=codename).count()
            == 1
        )
