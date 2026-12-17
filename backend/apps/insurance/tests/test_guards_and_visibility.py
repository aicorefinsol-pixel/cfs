"""Self-elevation guard, audit visibility and the option-list command."""

from io import StringIO

import pytest
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.insurance.guards import AUTHORITY_REFUSED_ACTION, REFUSED_ACTION
from apps.insurance.models import InsuranceOption, OptionKind
from apps.org import services as org_services
from apps.org.tests.factories import EmployeeFactory

pytestmark = pytest.mark.django_db

USERS = "/api/v1/users/"
AUDIT = "/api/v1/audit-log/"

NEW_PASSWORD = "Harbour-Lantern-2026"


@pytest.fixture
def authorized_admin(make_user):
    """An Admin with user-management authority."""
    return make_user(roles.ADMIN, email="authorized.admin@example.com")


# --- self-elevation ---------------------------------------------------------------------------


@pytest.mark.parametrize("change", ["grant", "remove"])
def test_an_admin_cannot_change_their_own_insurance_role(admin_client, admin_user, change):
    if change == "remove":
        admin_user.groups.add(Group.objects.get(name=roles.INSURANCE))

    new_roles = [roles.ADMIN] + ([roles.INSURANCE] if change == "grant" else [])
    response = admin_client.patch(f"{USERS}{admin_user.pk}/", {"roles": new_roles}, format="json")

    assert response.status_code == 403
    assert response.json()["code"] == "self_insurance_change_refused"

    held = roles.INSURANCE in admin_user.role_names
    assert held is (change == "remove")

    refusal = AuditLog.objects.get(action=REFUSED_ACTION)
    assert refusal.actor_user == admin_user
    assert refusal.new_value["attempted"] == "own_insurance_role"


def test_admin_can_grant_the_insurance_role_to_an_eligible_user(admin_client, make_user):
    target = make_user(roles.EMPLOYEE, email="future.ins@example.com")

    response = admin_client.patch(
        f"{USERS}{target.pk}/",
        {"roles": [roles.EMPLOYEE, roles.INSURANCE]},
        format="json",
    )

    assert response.status_code == 200
    target.refresh_from_db()
    assert roles.INSURANCE in target.role_names
    assert not AuditLog.objects.filter(action=AUTHORITY_REFUSED_ACTION).exists()


def test_admin_can_create_an_insurance_user(admin_client):
    """An Admin can create a login with the Insurance role."""
    from apps.accounts.models import User

    response = admin_client.post(
        USERS,
        {
            "email": "my.other.login@example.com",
            "first_name": "Other",
            "last_name": "User",
            "roles": [roles.EMPLOYEE, roles.INSURANCE],
            "password": NEW_PASSWORD,
        },
        format="json",
    )

    assert response.status_code == 201
    created_user = User.objects.get(email="my.other.login@example.com")
    assert roles.INSURANCE in created_user.role_names
    assert not AuditLog.objects.filter(action=AUTHORITY_REFUSED_ACTION).exists()


def test_authorized_admin_grants_the_role_and_another_admin_may_remove_it(
    admin_client, admin_user, client_for, authorized_admin, make_user
):
    target = make_user(roles.EMPLOYEE, email="future.ins@example.com")
    authorized_client = client_for(authorized_admin)

    response = authorized_client.patch(
        f"{USERS}{target.pk}/",
        {"roles": [roles.EMPLOYEE, roles.INSURANCE]},
        format="json",
    )
    assert response.status_code == 200

    created = authorized_client.post(
        USERS,
        {
            "email": "new.ins@example.com",
            "first_name": "New",
            "last_name": "Ins",
            "roles": [roles.EMPLOYEE, roles.INSURANCE],
            "password": NEW_PASSWORD,
        },
        format="json",
    )
    assert created.status_code == 201

    response = authorized_client.patch(
        f"{USERS}{admin_user.pk}/",
        {"roles": [roles.ADMIN, roles.INSURANCE]},
        format="json",
    )
    assert response.status_code == 200

    response = admin_client.patch(
        f"{USERS}{admin_user.pk}/",
        {"roles": [roles.ADMIN]},
        format="json",
    )
    assert response.status_code == 403
    assert response.json()["code"] == "self_insurance_change_refused"

    response = admin_client.patch(
        f"{USERS}{target.pk}/",
        {"roles": [roles.EMPLOYEE]},
        format="json",
    )
    assert response.status_code == 200
    target.refresh_from_db()
    assert roles.INSURANCE not in target.role_names

    assert AuditLog.objects.filter(action=REFUSED_ACTION).exists()
    assert not AuditLog.objects.filter(action=AUTHORITY_REFUSED_ACTION).exists()


def test_an_admin_still_cannot_grant_the_role_to_themselves(admin_client, admin_user):
    response = admin_client.patch(
        f"{USERS}{admin_user.pk}/",
        {"roles": [roles.ADMIN, roles.INSURANCE]},
        format="json",
    )

    assert response.status_code == 403
    assert response.json()["code"] == "self_insurance_change_refused"
    admin_user.refresh_from_db()
    assert roles.INSURANCE not in admin_user.role_names


def test_admin_can_reset_an_insurance_users_password(admin_client, make_user):
    insured = make_user(roles.EMPLOYEE, roles.INSURANCE, email="ins.pw@example.com")
    url = f"{USERS}{insured.pk}/set-password/"

    response = admin_client.post(url, {"password": NEW_PASSWORD}, format="json")
    assert response.status_code == 204

    insured.refresh_from_db()
    assert insured.check_password(NEW_PASSWORD)


def test_user_without_management_authority_cannot_grant_insurance(client_for, make_user):
    """A non-admin cannot grant Insurance, even through the user API."""
    actor = make_user(roles.EMPLOYEE, email="ordinary.employee@example.com")
    target = make_user(roles.EMPLOYEE, email="target.employee@example.com")

    response = client_for(actor).patch(
        f"{USERS}{target.pk}/",
        {"roles": [roles.EMPLOYEE, roles.INSURANCE]},
        format="json",
    )

    assert response.status_code == 403
    target.refresh_from_db()
    assert roles.INSURANCE not in target.role_names


@pytest.mark.parametrize("change", ["grant", "remove"])
def test_nobody_grants_or_removes_insurance_manager_on_themselves(admin_client, admin_user, change):
    if change == "remove":
        admin_user.groups.add(Group.objects.get_or_create(name=roles.INSURANCE_MANAGER)[0])

    new_roles = [roles.ADMIN] + ([roles.INSURANCE_MANAGER] if change == "grant" else [])
    response = admin_client.patch(f"{USERS}{admin_user.pk}/", {"roles": new_roles}, format="json")

    assert response.status_code == 403, response.content
    assert response.json()["code"] == "self_insurance_change_refused"
    assert (roles.INSURANCE_MANAGER in admin_user.role_names) is (change == "remove")

    refusal = AuditLog.objects.get(action=REFUSED_ACTION)
    assert refusal.actor_user == admin_user
    assert refusal.entity_id == str(admin_user.pk)
    assert refusal.new_value == {"attempted": "own_insurance_manager_role", "refused": True}


def test_another_admin_may_grant_and_remove_insurance_manager(admin_client, make_user):
    target = make_user(roles.EMPLOYEE, roles.INSURANCE, email="future.mgr@example.com")

    # The grant itself now needs an approved role-grant request (accounts.role_grants); the
    # direct grant through the Users API is refused. Removal stays a single-actor change.
    refused = admin_client.patch(
        f"{USERS}{target.pk}/",
        {"roles": [roles.EMPLOYEE, roles.INSURANCE, roles.INSURANCE_MANAGER]},
        format="json",
    )
    assert refused.status_code == 400
    target.groups.add(Group.objects.get(name=roles.INSURANCE_MANAGER))
    target.refresh_from_db()
    assert roles.INSURANCE_MANAGER in target.role_names

    removed = admin_client.patch(
        f"{USERS}{target.pk}/",
        {"roles": [roles.EMPLOYEE, roles.INSURANCE]},
        format="json",
    )
    assert removed.status_code == 200, removed.content
    target.refresh_from_db()
    assert roles.INSURANCE_MANAGER not in target.role_names
    assert not AuditLog.objects.filter(action=REFUSED_ACTION).exists()


def test_a_self_edit_that_keeps_the_insurance_roles_is_not_refused(admin_client, admin_user):
    admin_user.groups.add(Group.objects.get(name=roles.INSURANCE))
    response = admin_client.patch(
        f"{USERS}{admin_user.pk}/",
        {"first_name": "Renamed", "roles": [roles.ADMIN, roles.INSURANCE]},
        format="json",
    )
    assert response.status_code == 200, response.content
    assert not AuditLog.objects.filter(action=REFUSED_ACTION).exists()


def test_an_insurance_manager_cannot_use_the_users_api_to_change_their_own_roles(
    client_for, ins_manager
):
    """The Insurance roles carry no user-management permission, so a manager is refused by the
    existing permission rule; the roles stay exactly as they were."""
    response = client_for(ins_manager).patch(
        f"{USERS}{ins_manager.pk}/",
        {"roles": [roles.EMPLOYEE, roles.INSURANCE]},
        format="json",
    )
    assert response.status_code == 403
    ins_manager.refresh_from_db()
    assert roles.INSURANCE_MANAGER in ins_manager.role_names


def test_the_boss_admin_separation_is_unchanged_by_the_insurance_guards(admin_client, make_user):
    """An Admin still cannot change a Boss account (existing rule); the Insurance guard neither
    widens nor replaces it, and writes no Insurance refusal row."""
    boss = make_user(roles.BOSS, email="the.boss@example.com")
    response = admin_client.patch(
        f"{USERS}{boss.pk}/",
        {"first_name": "Changed"},  # Boss is retired as a role choice; the target guard remains
        format="json",
    )
    assert response.status_code == 403
    assert response.json()["code"] != "self_insurance_change_refused"
    boss.refresh_from_db()
    assert roles.INSURANCE not in boss.role_names
    assert AuditLog.objects.filter(action="user.boss_authority_refused").exists()
    assert not AuditLog.objects.filter(action=REFUSED_ACTION).exists()


# --- employee / login self-elevation -----------------------------------------------------------


@pytest.mark.parametrize("start,target", [("OPS", "INS"), ("INS", "OPS")])
def test_an_admin_cannot_move_their_own_employee_record_into_or_out_of_ins(
    admin_client, admin_user, start, target
):
    """Main's own-record rule (org.services._refuse_own_record) covers what the friend's guard
    covered: nobody changes their own department, so nobody can reach Insurance that way."""
    from apps.org.models import Department

    own = EmployeeFactory(
        user=admin_user,
        email=admin_user.email,
        department=Department.objects.get(code=start),
    )
    response = admin_client.patch(
        f"/api/v1/employees/{own.pk}/",
        {
            "version": own.version,
            "department": Department.objects.get(code=target).pk,
        },
        format="json",
    )

    assert response.status_code == 403, response.content
    assert response.json()["code"] == "own_record_change_not_allowed"
    own.refresh_from_db()
    assert own.department.code == start


def test_moving_someone_else_into_ins_and_own_unrelated_edits_still_work(
    admin_client, admin_user, ins_department, ops_department
):
    other = EmployeeFactory(department=ops_department)
    response = admin_client.patch(
        f"/api/v1/employees/{other.pk}/",
        {"version": other.version, "department": ins_department.pk},
        format="json",
    )
    assert response.status_code == 200

    own = EmployeeFactory(
        user=admin_user,
        email=admin_user.email,
        department=ins_department,
    )
    response = admin_client.patch(
        f"/api/v1/employees/{own.pk}/",
        {"version": own.version, "designation": "Director"},
        format="json",
    )
    assert response.status_code == 200


def test_an_admin_cannot_reactivate_their_own_ins_record(admin_user, ins_department):
    from apps.org.services import OwnRecordChangeNotAllowed

    own = EmployeeFactory(
        user=admin_user,
        email=admin_user.email,
        department=ins_department,
        is_active=False,
    )

    with pytest.raises(OwnRecordChangeNotAllowed):
        org_services.update_employee(
            actor=admin_user,
            employee=own,
            version=own.version,
            is_active=True,
        )

    own.refresh_from_db()
    assert own.is_active is False


def test_an_admin_cannot_link_their_own_login_to_an_ins_employee(
    admin_client, admin_user, ins_department
):
    ins_record = EmployeeFactory(
        email=admin_user.email,
        department=ins_department,
    )
    response = admin_client.post(
        f"/api/v1/employees/{ins_record.pk}/link-login/",
        {"version": ins_record.version, "user": admin_user.pk},
        format="json",
    )

    assert response.status_code == 403, response.content
    ins_record.refresh_from_db()
    assert ins_record.user_id is None


def test_linking_another_users_login_to_an_ins_employee_is_allowed(
    admin_client, make_user, ins_department
):
    user = make_user(roles.EMPLOYEE, roles.INSURANCE, email="new.ins@example.com")
    record = EmployeeFactory(email=user.email, department=ins_department)

    response = admin_client.post(
        f"/api/v1/employees/{record.pk}/link-login/",
        {"version": record.version, "user": user.pk},
        format="json",
    )
    assert response.status_code == 200


# --- audit visibility -------------------------------------------------------------------------


@pytest.mark.parametrize("role", [roles.ADMIN, roles.HR])
def test_audit_readers_without_insurance_access_never_see_insurance_rows(
    role, make_prospect, make_user, client_for
):
    prospect = make_prospect()
    reader = make_user(role, email=f"reader.{role.lower()}@example.com")
    client = client_for(reader)

    response = client.get(AUDIT, {"page_size": 200})
    assert response.status_code == 200
    rows = response.json()["results"]

    assert AuditLog.objects.filter(entity_type="insurance_prospect").exists()
    assert not [row for row in rows if row["entity_type"].startswith("insurance")]

    filtered = client.get(
        AUDIT,
        {
            "entity_type": "insurance_prospect",
            "entity_id": prospect["id"],
        },
    ).json()
    assert filtered["count"] == 0


def test_an_audit_reader_who_meets_the_four_conditions_sees_insurance_rows(
    make_member, make_prospect, client_for, payload
):
    make_prospect()
    reader = make_member(
        email="admin.ins@example.com",
        held=(roles.ADMIN, roles.INSURANCE),
    )
    body = client_for(reader).get(AUDIT, {"entity_type": "insurance_prospect"}).json()

    assert body["count"] == 0  # someone else's prospect: audit rows follow the assigned scope
    owner = make_member(email="owner.admin@example.com", held=(roles.ADMIN, roles.INSURANCE))
    owner_api = client_for(owner)
    created = owner_api.post(
        "/api/v1/insurance/prospects/", payload(name="Own Prospect"), format="json"
    )
    assert created.status_code == 201, created.content
    assert owner_api.get(AUDIT, {"entity_type": "insurance_prospect"}).json()["count"] == 1


@pytest.mark.parametrize("role", [roles.BOSS, roles.LOAN, roles.INSURANCE_MANAGER])
def test_other_roles_without_exact_insurance_access_never_see_insurance_rows(
    role, make_member, make_prospect, client_for
):
    prospect = make_prospect()
    reader = make_member(email=f"reader2.{role.lower().replace(' ', '')}@example.com", held=(role,))
    client = client_for(reader)

    response = client.get(AUDIT, {"page_size": 200})
    # Boss reads the audit log; Loan / bare Insurance Manager are refused by the audit rule itself.
    if response.status_code == 200:
        assert not [
            row
            for row in response.json()["results"]
            if row["entity_type"].startswith("insurance") or row["action"].startswith("insurance.")
        ]
        assert (
            client.get(
                AUDIT,
                {"entity_type": "insurance_prospect", "entity_id": prospect["id"]},
            ).json()["count"]
            == 0
        )
    else:
        assert response.status_code == 403


def test_every_insurance_action_row_is_hidden_without_insurance_access(
    make_prospect, make_user, client_for, ins_user, ins_client
):
    prospect = make_prospect()
    # a refusal row written by the guards (action insurance.* on a USER entity)
    AuditLog.objects.create(
        action=REFUSED_ACTION,
        entity_type="user",
        entity_id=str(ins_user.pk),
        actor_user=ins_user,
        new_value={"attempted": "own_insurance_role", "refused": True},
    )
    assert prospect["id"]

    admin = make_user(roles.ADMIN, email="reader.actions@example.com")
    rows = client_for(admin).get(AUDIT, {"page_size": 200}).json()["results"]
    assert not [row for row in rows if row["action"].startswith("insurance.")]

    # a user WITH exact Insurance access does see them
    seen = ins_client.get(AUDIT, {"page_size": 200})
    if seen.status_code == 200:
        assert [row for row in seen.json()["results"] if row["action"].startswith("insurance.")]


def test_audit_insurance_rows_follow_the_employee_link_of_the_reader(
    make_member, make_prospect, client_for
):
    make_prospect()
    no_employee = make_member(
        email="admin.noemp@example.com", held=(roles.ADMIN, roles.INSURANCE), with_employee=False
    )
    body = client_for(no_employee).get(AUDIT, {"entity_type": "insurance_prospect"}).json()
    assert body["count"] == 0


def test_command_center_recent_events_never_list_insurance_rows(admin_client, make_prospect):
    make_prospect()
    events = admin_client.get("/api/v1/command-center/summary/").json()["recent_events"]

    assert not [event for event in events if event["entity_type"].startswith("insurance")]


# --- option list command ----------------------------------------------------------------------


def _run(*args):
    out = StringIO()
    call_command("manage_insurance_options", *args, stdout=out)
    return out.getvalue()


def test_option_command_is_read_only_without_apply_and_audited_with_it():
    assert "Would add" in _run("--kind", "type", "--add", "Term Life")
    assert not InsuranceOption.objects.filter(code="TERM_LIFE").exists()

    assert "Added" in _run(
        "--kind",
        "type",
        "--add",
        "Term Life",
        "--sort-order",
        "5",
        "--apply",
    )
    option = InsuranceOption.objects.get(kind=OptionKind.INSURANCE_TYPE, code="TERM_LIFE")
    assert option.label == "Term Life"
    assert option.sort_order == 5
    assert option.is_active
    assert AuditLog.objects.get(action="insurance.option_added").entity_id == str(option.pk)
    assert "TERM_LIFE" in _run("--list")

    assert "Would deactivate" in _run("--kind", "type", "--deactivate", "term_life")
    assert "Deactivated" in _run("--kind", "type", "--deactivate", "TERM_LIFE", "--apply")
    assert "already inactive" in _run("--kind", "type", "--deactivate", "TERM_LIFE")
    assert "Reactivated" in _run("--kind", "type", "--reactivate", "TERM_LIFE", "--apply")
    assert AuditLog.objects.filter(entity_type="insurance_option").count() == 3

    assert "Added" in _run(
        "--kind",
        "source",
        "--add",
        "Walk-in",
        "--code",
        "WALK_IN",
        "--requires-details",
        "--apply",
    )
    assert InsuranceOption.objects.get(code="WALK_IN").requires_details is True


@pytest.mark.parametrize(
    "args",
    [
        ("--kind", "type"),
        ("--add", "X"),
        ("--kind", "type", "--add", ""),
        ("--kind", "type", "--add", "Other"),
        ("--kind", "type", "--add", "123"),
        ("--kind", "type", "--add", "Motor", "--code", "bad code"),
        ("--kind", "type", "--add", "Motor", "--sort-order", "-1"),
        ("--kind", "type", "--deactivate", "NOPE"),
        ("--kind", "source", "--deactivate", "OTHER", "--apply"),
    ],
)
def test_option_command_refuses_bad_input(args):
    with pytest.raises(CommandError):
        _run(*args)
