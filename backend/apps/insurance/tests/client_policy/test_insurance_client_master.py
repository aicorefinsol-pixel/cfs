"""Insurance Client Master (2 Nov 2026): access, create/edit, duplicates (warn + confirm),
version conflicts, activation, prospect link/unlink, append-only history, audit confidentiality.
Separate from the CFS Client Master (apps.clients)."""

import pytest
from django.contrib.auth.models import Permission
from django.db import IntegrityError, transaction

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.clients.models import Client
from apps.insurance.models import (
    InsuranceClient,
    InsuranceClientEvent,
    Prospect,
    ProspectEvent,
)

from .support import AUDIT, CLIENTS

pytestmark = pytest.mark.django_db


# --- access ---------------------------------------------------------------------------------


def test_a_member_of_any_department_with_the_insurance_role_has_access(
    make_member, client_for, ops_department
):
    member = make_member("ops.ins@example.com", department=ops_department)
    assert client_for(member).get(CLIENTS).status_code == 200


@pytest.mark.parametrize("held", [(roles.ADMIN,), (roles.HR,), (roles.EMPLOYEE,)])
def test_admin_hr_or_employee_without_the_insurance_role_are_refused(make_member, client_for, held):
    user = make_member(f"no.role.{held[0].lower()}@example.com", held=held)
    client = client_for(user)
    assert client.get(CLIENTS).status_code == 403
    assert (
        client.post(CLIENTS, {"name": "X", "mobile": "9876543210"}, format="json").status_code
        == 403
    )
    assert not InsuranceClient.objects.exists()


def test_the_role_without_an_active_employee_or_login_is_refused(make_member, client_for):
    no_employee = make_member("no.emp@example.com", with_employee=False)
    inactive_employee = make_member("inactive.emp@example.com", employee_active=False)
    for user in (no_employee, inactive_employee):
        assert client_for(user).get(CLIENTS).status_code == 403


def test_a_direct_permission_or_superuser_status_does_not_grant_access(make_user, client_for):
    direct = make_user(roles.EMPLOYEE, email="direct.perm@example.com")
    direct.user_permissions.add(
        Permission.objects.get(content_type__app_label="insurance", codename="access_prospects")
    )
    superuser = make_user(roles.ADMIN, email="super@example.com", is_superuser=True)
    for user in (direct, superuser):
        assert client_for(user).get(CLIENTS).status_code == 403


def test_anonymous_is_refused(api_client):
    assert api_client.get(CLIENTS).status_code in (401, 403)


# --- create / edit ----------------------------------------------------------------------------


def test_create_requires_name_and_mobile_and_normalises_the_mobile(ins_client):
    missing = ins_client.post(CLIENTS, {"name": "  ", "mobile": ""}, format="json")
    assert missing.status_code == 400
    assert {"name", "mobile"} <= set(missing.json()["fields"])
    bad = ins_client.post(CLIENTS, {"name": "A", "mobile": "abc"}, format="json")
    assert bad.status_code == 400 and "mobile" in bad.json()["fields"]
    ok = ins_client.post(
        CLIENTS, {"name": " Kavita  Sharma ", "mobile": "+91 98765-43210"}, format="json"
    )
    assert ok.status_code == 201, ok.content
    client = InsuranceClient.objects.get(pk=ok.json()["id"])
    assert client.name == "Kavita  Sharma" and client.name_key == "kavita sharma"
    assert client.mobile_key == "9876543210" and client.version == 1


def test_unknown_fields_and_bad_values_are_400_not_500(ins_client, make_client):
    assert (
        ins_client.post(
            CLIENTS, {"name": "A", "mobile": "9876543210", "pan": "X"}, format="json"
        ).status_code
        == 400
    )
    assert (
        ins_client.post(
            CLIENTS,
            {"name": "A", "mobile": "9876543210", "responsible_employee": 999999},
            format="json",
        ).status_code
        == 400
    )
    assert ins_client.get(f"{CLIENTS}999999/").status_code == 404
    assert (
        ins_client.get(f"{CLIENTS}999999/history/").json()["message"]
        == "Insurance client not found."
    )


def test_the_responsible_employee_must_be_an_active_insurance_employee(
    ins_client, make_member, ops_department, client_for
):
    # 4 Nov 2026: reverses the earlier "any active employee" rule (Requirement 6). Enforced by
    # the API, so a direct request with another department's employee is refused.
    from apps.org.models import Employee

    ins_login = make_member("ins.person@example.com")
    ins = Employee.objects.get(user=ins_login)
    ops = Employee.objects.get(
        user=make_member(
            "ops.person@example.com", held=(roles.EMPLOYEE,), department=ops_department
        )
    )
    created = ins_client.post(
        CLIENTS,
        {"name": "B", "mobile": "9876500000", "responsible_employee": ins.pk},
        format="json",
    )
    assert created.status_code == 201
    assert created.json()["responsible_employee"]["id"] == ins.pk
    other_dept = ins_client.post(
        CLIENTS,
        {"name": "D", "mobile": "9876500002", "responsible_employee": ops.pk},
        format="json",
    )
    assert other_dept.status_code == 400 and "responsible_employee" in other_dept.json()["fields"]
    ins.is_active = False
    ins.save()
    refused = ins_client.post(
        CLIENTS,
        {"name": "C", "mobile": "9876500001", "responsible_employee": ins.pk},
        format="json",
    )
    assert refused.status_code == 400
    # An existing assignment is preserved when the record is edited without changing it. The
    # client now belongs to `ins` (it left the manager's scope), so the assignee edits it.
    client = created.json()
    assert ins_client.get(f"{CLIENTS}{client['id']}/").status_code == 404
    ins.is_active = True  # an inactive employee cannot log in to Insurance at all
    ins.save()
    kept = client_for(ins_login).patch(
        f"{CLIENTS}{client['id']}/",
        {
            "version": client["version"],
            "remarks": "Kept",
            "responsible_employee": ins.pk,
        },
        format="json",
    )
    assert kept.status_code == 200 and kept.json()["responsible_employee"]["id"] == ins.pk


def test_edit_is_versioned_and_records_old_and_new_values(ins_client, make_client):
    client = make_client()
    url = f"{CLIENTS}{client['id']}/"
    edited = ins_client.patch(url, {"version": 1, "address": "45 C-Scheme, Jaipur"}, format="json")
    assert edited.status_code == 200 and edited.json()["version"] == 2
    stale = ins_client.patch(url, {"version": 1, "remarks": "x"}, format="json")
    assert stale.status_code == 409 and stale.json()["code"] == "version_conflict"
    nothing = ins_client.patch(url, {"version": 2, "address": "45 C-Scheme, Jaipur"}, format="json")
    assert nothing.status_code == 400
    event = InsuranceClientEvent.objects.filter(client_id=client["id"], event_type="UPDATED").get()
    assert event.changes["fields"] == {
        "address": {"old": "12 MI Road, Jaipur", "new": "45 C-Scheme, Jaipur"}
    }
    history = ins_client.get(f"{url}history/").json()
    assert [h["event_type"] for h in history] == ["CREATED", "UPDATED"]
    assert history[0]["changes"]["values"]["mobile"] == "98765 43210"


def test_prospect_link_cannot_be_changed_through_the_edit_endpoint(ins_client, make_client):
    client = make_client()
    response = ins_client.patch(
        f"{CLIENTS}{client['id']}/", {"version": 1, "source_prospect": 1}, format="json"
    )
    assert response.status_code == 400 and "source_prospect" in response.json()["fields"]


# --- duplicates: warn + explicit confirmation, never a hard block ---------------------------


@pytest.mark.parametrize(
    "variant",
    [
        {"name": "KAVITA   sharma", "mobile": "9000000001"},  # same normalised name
        {"name": "Someone Else", "mobile": "+91 98765-43210"},  # same normalised mobile
    ],
)
def test_a_duplicate_name_or_mobile_needs_explicit_confirmation(ins_client, make_client, variant):
    first = make_client()
    warned = ins_client.post(CLIENTS, variant, format="json")
    assert warned.status_code == 409
    body = warned.json()
    assert body["code"] == "duplicate_client_found"
    match = body["fields"]["duplicates"][0]
    assert match["id"] == first["id"] and match["matched_on"]
    assert InsuranceClient.objects.count() == 1
    confirmed = ins_client.post(CLIENTS, {**variant, "confirm_duplicate": True}, format="json")
    assert confirmed.status_code == 201
    created = InsuranceClientEvent.objects.get(
        client_id=confirmed.json()["id"], event_type="CREATED"
    )
    assert created.changes["duplicate_confirmed"] == [first["id"]]


def test_editing_into_a_duplicate_also_needs_confirmation(ins_client, make_client):
    make_client()
    other = make_client(name="Ravi Mehta", mobile="9123456780", confirm_duplicate=False)
    url = f"{CLIENTS}{other['id']}/"
    warned = ins_client.patch(url, {"version": 1, "mobile": "9876543210"}, format="json")
    assert warned.status_code == 409 and warned.json()["code"] == "duplicate_client_found"
    assert InsuranceClient.objects.get(pk=other["id"]).mobile_key == "9123456780"
    confirmed = ins_client.patch(
        url, {"version": 1, "mobile": "9876543210", "confirm_duplicate": True}, format="json"
    )
    assert confirmed.status_code == 200


# --- activation -------------------------------------------------------------------------------


def test_activation_uses_a_strict_boolean_and_the_version(ins_client, make_client):
    client = make_client()
    url = f"{CLIENTS}{client['id']}/active/"
    assert ins_client.post(url, {"version": 1, "active": "maybe"}, format="json").status_code == 400
    assert ins_client.post(url, {"active": False}, format="json").status_code == 400
    off = ins_client.post(url, {"version": 1, "active": "false"}, format="json")
    assert off.status_code == 200 and off.json()["is_active"] is False  # "false" is False
    again = ins_client.post(url, {"version": 2, "active": False}, format="json")
    assert again.status_code == 409
    on = ins_client.post(url, {"version": 2, "active": True}, format="json")
    assert on.status_code == 200 and on.json()["is_active"] is True
    kinds = list(
        InsuranceClientEvent.objects.filter(client_id=client["id"]).values_list(
            "event_type", flat=True
        )
    )
    assert kinds == ["CREATED", "DEACTIVATED", "ACTIVATED"]


def test_a_client_with_active_policies_cannot_be_deactivated(
    ins_client, make_client, make_policy, frozen_today
):
    client = make_client()
    make_policy(client)
    refused = ins_client.post(
        f"{CLIENTS}{client['id']}/active/", {"version": 1, "active": False}, format="json"
    )
    assert refused.status_code == 409 and refused.json()["code"] == "invalid_state"
    assert InsuranceClient.objects.get(pk=client["id"]).is_active


# --- prospect link / unlink --------------------------------------------------------------------


def test_only_a_converted_prospect_can_be_linked(ins_client, make_client, make_prospect):
    client = make_client()
    new_prospect = make_prospect()
    refused = ins_client.post(
        f"{CLIENTS}{client['id']}/link-prospect/",
        {"version": 1, "prospect": new_prospect["id"]},
        format="json",
    )
    assert refused.status_code == 400 and "prospect" in refused.json()["fields"]
    missing = ins_client.post(
        f"{CLIENTS}{client['id']}/link-prospect/", {"version": 1, "prospect": 999999}, format="json"
    )
    assert missing.status_code == 400


def test_link_and_unlink_never_touch_the_prospect(ins_client, make_client, converted_prospect):
    prospect = converted_prospect(name="Linked Prospect")
    before = Prospect.objects.get(pk=prospect["id"])
    events_before = ProspectEvent.objects.filter(prospect_id=prospect["id"]).count()
    first = make_client()
    second = make_client(name="Second Client", mobile="9111111111")
    for client in (first, second):  # one converted prospect, several clients
        linked = ins_client.post(
            f"{CLIENTS}{client['id']}/link-prospect/",
            {"version": 1, "prospect": prospect["id"]},
            format="json",
        )
        assert linked.status_code == 200, linked.content
        assert linked.json()["source_prospect"]["id"] == prospect["id"]
    again = ins_client.post(
        f"{CLIENTS}{first['id']}/link-prospect/",
        {"version": 2, "prospect": prospect["id"]},
        format="json",
    )
    assert again.status_code == 409
    unlinked = ins_client.post(
        f"{CLIENTS}{first['id']}/unlink-prospect/", {"version": 2}, format="json"
    )
    assert unlinked.status_code == 200 and unlinked.json()["source_prospect"] is None
    assert (
        ins_client.post(
            f"{CLIENTS}{first['id']}/unlink-prospect/", {"version": 3}, format="json"
        ).status_code
        == 409
    )
    after = Prospect.objects.get(pk=prospect["id"])
    assert (after.status, after.version, after.updated_at) == (
        before.status,
        before.version,
        before.updated_at,
    )
    assert ProspectEvent.objects.filter(prospect_id=prospect["id"]).count() == events_before
    link, unlink = InsuranceClientEvent.objects.filter(
        client_id=first["id"], event_type__in=["PROSPECT_LINKED", "PROSPECT_UNLINKED"]
    ).order_by("id")
    assert link.changes["fields"]["source_prospect"]["old"] is None
    assert link.changes["fields"]["source_prospect"]["new"]["id"] == prospect["id"]
    assert unlink.changes["fields"]["source_prospect"]["new"] is None


def test_a_converted_prospect_can_be_linked_on_create(ins_client, converted_prospect):
    prospect = converted_prospect(name="At Create")
    created = ins_client.post(
        CLIENTS,
        {"name": "New One", "mobile": "9222222222", "source_prospect": prospect["id"]},
        format="json",
    )
    assert created.status_code == 201
    assert created.json()["source_prospect"]["serial"] == prospect["serial"]


# --- history and confidentiality --------------------------------------------------------------


def test_client_history_is_append_only_in_the_database(make_client):
    client = make_client()
    event = InsuranceClientEvent.objects.get(client_id=client["id"])
    for operation in (
        lambda: InsuranceClientEvent.objects.filter(pk=event.pk).update(event_type="X"),
        lambda: InsuranceClientEvent.objects.filter(pk=event.pk).delete(),
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            operation()


def test_general_audit_rows_carry_no_client_personal_data(make_client):
    client = make_client()
    row = AuditLog.objects.get(action="insurance.client_created", entity_id=str(client["id"]))
    text = str(row.old_value) + str(row.new_value) + str(row.context)
    for value in ("Kavita", "98765", "kavita@example.com", "MI Road"):
        assert value not in text


@pytest.mark.parametrize("held", [(roles.ADMIN,), (roles.HR,)])
def test_audit_readers_without_insurance_access_never_see_client_rows(
    make_member, client_for, make_client, held
):
    make_client()
    reader = make_member(f"reader.{held[0].lower()}@example.com", held=held)
    rows = client_for(reader).get(AUDIT, {"page_size": 200}).json()["results"]
    assert AuditLog.objects.filter(entity_type="insurance_client").exists()
    assert not [
        r
        for r in rows
        if r["entity_type"].startswith("insurance") or r["action"].startswith("insurance.")
    ]


def test_an_audit_reader_with_a_direct_insurance_permission_still_sees_nothing(
    make_user, client_for, make_client
):
    make_client()
    reader = make_user(roles.ADMIN, email="admin.direct@example.com")
    reader.user_permissions.add(
        Permission.objects.get(content_type__app_label="insurance", codename="access_prospects")
    )
    body = client_for(reader).get(AUDIT, {"entity_type": "insurance_client"}).json()
    assert body["count"] == 0


def test_an_audit_reader_with_exact_insurance_access_sees_client_rows(
    make_member, client_for, make_client
):
    make_client()
    reader = make_member("admin.ins@example.com", held=(roles.ADMIN, roles.INSURANCE))
    body = client_for(reader).get(AUDIT, {"entity_type": "insurance_client"}).json()
    assert body["count"] == 0  # not their record: audit rows follow the assigned scope
    owner = make_member("owner.admin@example.com", held=(roles.ADMIN, roles.INSURANCE))
    owner_client = client_for(owner)
    created = owner_client.post(CLIENTS, {"name": "Own", "mobile": "9811100088"}, format="json")
    assert created.status_code == 201, created.content
    body = owner_client.get(AUDIT, {"entity_type": "insurance_client"}).json()
    assert body["count"] == 1


def test_command_center_never_lists_insurance_client_rows(admin_client, make_client):
    make_client()
    events = admin_client.get("/api/v1/command-center/summary/").json()["recent_events"]
    assert not [e for e in events if e["entity_type"].startswith("insurance")]


def test_the_cfs_client_master_is_untouched(make_client):
    before = Client.objects.count()
    make_client()
    assert Client.objects.count() == before
