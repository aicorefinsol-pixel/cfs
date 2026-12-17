"""Insurance audit rows follow the assigned-record scope (apps.insurance.scope): a reader sees a
row only if the record it refers to is inside THEIR scope, even if they also hold Admin, HR or
Boss (audit.view_audit_log). Rows that cannot be resolved to such a record stay hidden."""

from datetime import datetime

import pytest
from django.contrib.auth.models import Group
from django.utils import timezone

from apps.accounts import roles
from apps.accounts.tests.factories import UserFactory
from apps.accounts.tests.legacy_boss import grant_legacy_boss_permissions
from apps.audit.models import AuditLog
from apps.audit.services import record
from apps.insurance import client_policy_services as cps
from apps.insurance import services
from apps.insurance.models import InsuranceClient, InsuranceOption, OptionKind
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory

AUDIT = "/api/v1/audit-log/"
pytestmark = pytest.mark.django_db


def _user(email, *held, department="INS"):
    user = UserFactory(email=email)
    if roles.BOSS in held:
        grant_legacy_boss_permissions()
    user.groups.set(Group.objects.filter(name__in=held))
    EmployeeFactory(
        user=user,
        email=email,
        full_name=email.split("@")[0],
        department=Department.objects.get(code=department),
    )
    return user


def _readable(user):
    """Give an Insurance user the Admin role as well, so the audit log opens for them."""
    user.groups.add(Group.objects.get(name=roles.ADMIN))
    return user


def _prospect(actor, name):
    other_type = InsuranceOption.objects.get(kind=OptionKind.INSURANCE_TYPE, code="OTHER")
    other_source = InsuranceOption.objects.get(kind=OptionKind.SOURCE_CATEGORY, code="OTHER")
    return services.create_prospect(
        actor=actor,
        data={
            "name": name,
            "insurance_type": other_type.pk,
            "insurance_type_details": "term",
            "source_category": other_source.pk,
            "source_details": "a friend",
            "initial_remarks": f"remark of {name}",
        },
    )


def _contact(actor, prospect):
    return services.create_insurance_contact(
        actor=actor,
        prospect_id=prospect.pk,
        data={
            "contacted_at": timezone.make_aware(datetime(2026, 11, 2, 10, 0)),
            "mode": "CALL",
            "outcome": "CONNECTED",
            "notes": f"private note for {prospect.name}",
        },
    )


@pytest.fixture
def world(db):
    a = _user("alice@example.com", roles.EMPLOYEE, roles.INSURANCE)
    b = _user("bobby@example.com", roles.EMPLOYEE, roles.INSURANCE)
    prospect_a, prospect_b = _prospect(a, "Alpha Prospect"), _prospect(b, "Bravo Prospect")
    client_a = cps.create_client(actor=a, data={"name": "Alpha Client", "mobile": "9811100001"})
    client_b = cps.create_client(actor=b, data={"name": "Bravo Client", "mobile": "9811100002"})
    contact_a, contact_b = _contact(a, prospect_a), _contact(b, prospect_b)
    record(action="user.created", entity_type="user", entity_id=4)
    record(action="insurance.refused", entity_type="user", entity_id=a.pk)
    record(action="insurance.client_created", entity_type="insurance_client", entity_id=999999)
    return {
        "a": a,
        "b": b,
        "p": (prospect_a, prospect_b),
        "c": (client_a, client_b),
        "k": (contact_a, contact_b),
    }


def _rows(client_for, user, **params):
    response = client_for(user).get(AUDIT, {"page_size": 200, **params})
    assert response.status_code == 200, response.content
    return response.json()["results"]


def _entities(rows):
    return {
        (r["entity_type"], r["entity_id"]) for r in rows if r["action"].startswith("insurance.")
    }


@pytest.mark.parametrize("extra", [roles.ADMIN, roles.HR, roles.BOSS], ids=["admin", "hr", "boss"])
def test_multi_role_users_see_only_their_own_scope(client_for, world, extra):
    mine = _user("multi@example.com", roles.EMPLOYEE, roles.INSURANCE, extra)
    mine_prospect = _prospect(mine, "Mine Prospect")
    mine_client = cps.create_client(
        actor=mine, data={"name": "Mine Client", "mobile": "9811100003"}
    )
    mine_contact = _contact(mine, mine_prospect)
    seen = _entities(_rows(client_for, mine))
    assert seen == {
        ("insurance_prospect", str(mine_prospect.pk)),
        ("insurance_client", str(mine_client.pk)),
        ("insurance_contact", str(mine_contact.pk)),
    }


def test_an_audit_reader_who_owns_nothing_sees_no_insurance_row(client_for, world):
    reader = _user("owns.nothing@example.com", roles.ADMIN, roles.INSURANCE)
    assert _entities(_rows(client_for, reader)) == set()


def test_user_a_sees_own_rows_but_not_user_b_prospect_client_or_contact_rows(client_for, world):
    prospect_a, prospect_b = world["p"]
    client_a, client_b = world["c"]
    contact_a, contact_b = world["k"]
    seen = _entities(_rows(client_for, _readable(world["a"])))
    assert ("insurance_prospect", str(prospect_a.pk)) in seen
    assert ("insurance_client", str(client_a.pk)) in seen
    assert ("insurance_contact", str(contact_a.pk)) in seen
    assert ("insurance_prospect", str(prospect_b.pk)) not in seen
    assert ("insurance_client", str(client_b.pk)) not in seen
    assert ("insurance_contact", str(contact_b.pk)) not in seen


def test_unresolvable_insurance_rows_are_hidden(client_for, world):
    rows = _rows(client_for, _readable(world["a"]))
    assert ("insurance.refused", "user") not in [(r["action"], r["entity_type"]) for r in rows]
    assert not any(r["entity_id"] == "999999" for r in rows)


def test_unrelated_audit_rows_are_unchanged_for_insurance_readers(client_for, world):
    rows = _rows(client_for, _readable(world["a"]))
    assert any(r["action"] == "user.created" for r in rows)


def test_non_insurance_users_still_see_no_insurance_rows(client_for, world):
    reader = _user("hr@example.com", roles.HR, department="OPS")
    rows = _rows(client_for, reader)
    assert not [r for r in rows if r["action"].startswith("insurance.")]
    assert any(r["action"] == "user.created" for r in rows)


def test_an_out_of_scope_entity_filter_is_the_same_as_a_missing_one(client_for, world):
    reader = _readable(world["a"])
    prospect_b = world["p"][1]
    foreign = _rows(
        client_for, reader, entity_type="insurance_prospect", entity_id=str(prospect_b.pk)
    )
    missing = _rows(client_for, reader, entity_type="insurance_prospect", entity_id="987654")
    assert foreign == missing == []


def test_a_manager_sees_the_unassigned_client_queue_but_nobody_else_does(client_for, world):
    manager = _user("mgr@example.com", roles.EMPLOYEE, roles.INSURANCE, roles.INSURANCE_MANAGER)
    _readable(manager)
    orphan = cps.create_client(actor=manager, data={"name": "Orphan", "mobile": "9811100009"})
    InsuranceClient.objects.filter(pk=orphan.pk).update(responsible_employee=None)
    entity = ("insurance_client", str(orphan.pk))
    assert entity in _entities(_rows(client_for, manager))
    assert entity not in _entities(_rows(client_for, _readable(world["a"])))


def test_prospect_and_contact_audit_rows_carry_no_personal_data(world):
    prospect_a = world["p"][0]
    contact_a = world["k"][0]
    prospect_row = AuditLog.objects.get(
        action="insurance.prospect_created", entity_id=str(prospect_a.pk)
    )
    contact_row = AuditLog.objects.get(
        action="insurance.contact_logged", entity_id=str(contact_a.pk)
    )
    text = " ".join(
        str(x)
        for x in (
            prospect_row.old_value,
            prospect_row.new_value,
            prospect_row.context,
            contact_row.old_value,
            contact_row.new_value,
            contact_row.context,
        )
    )
    for secret in ("Alpha", "remark of", "private note", "a friend"):
        assert secret not in text
    assert prospect_row.new_value["status"] == "NEW"
    assert "name" in prospect_row.new_value["fields"]
    assert contact_row.new_value["mode"] == "CALL"
    assert contact_row.new_value["prospect_id"] == prospect_a.pk


def test_prospect_edit_audit_keeps_field_names_and_drops_values(world):
    prospect_a = world["p"][0]
    services.update_prospect(
        actor=world["a"],
        prospect_id=prospect_a.pk,
        version=prospect_a.version,
        data={"name": "Renamed Alpha", "initial_remarks": "new secret remark"},
    )
    row = AuditLog.objects.get(action="insurance.prospect_updated", entity_id=str(prospect_a.pk))
    assert row.new_value == {"fields": ["initial_remarks", "name"]}
    assert row.old_value is None
    # The prospect history keeps the full values.
    event = prospect_a.events.filter(kind="DETAILS_UPDATED").get()
    assert event.changes["fields"]["name"]["new"] == "Renamed Alpha"
