import json
import threading

import pytest
from django.contrib.auth.models import Group
from django.db import connection

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.leads.models import Lead, LeadEvent, LeadOriginalSource
from apps.org.models import Department

from .conftest import CANARY

pytestmark = pytest.mark.django_db


# ---------- roles / seed / separation of duties ----------
def test_department_and_roles_seeded():
    assert Department.objects.filter(name__icontains="Digital Marketing").exists()
    assert Group.objects.filter(name=roles.DIGITAL_MARKETING_EXECUTIVE).exists()
    assert Group.objects.filter(name=roles.RELATIONSHIP_MANAGER).exists()


def test_only_marketing_and_admin_hold_source_permission():
    holders = {g.name for g in Group.objects.filter(permissions__codename="view_lead_source")}
    assert holders == {roles.ADMIN, roles.DIGITAL_MARKETING_EXECUTIVE}


def test_rm_and_dm_roles_cannot_be_combined(admin_client, make_user):
    user = make_user(roles.RELATIONSHIP_MANAGER, email="x@example.com")
    r = admin_client.patch(
        f"/api/v1/users/{user.pk}/",
        {"roles": [roles.RELATIONSHIP_MANAGER, roles.DIGITAL_MARKETING_EXECUTIVE]},
        format="json",
    )
    assert r.status_code == 400, r.content


# ---------- create / list / detail ----------
def test_dm_creates_lead_with_source(dm, client_for, payload):
    r = client_for(dm).post("/api/v1/leads/", payload(), format="json")
    assert r.status_code == 201
    body = r.json()
    assert body["ref"] == f"L-{body['id']:06d}"
    assert body["stage"] == "UNASSIGNED"
    assert body["source"]["code"] == "META_ADS"
    assert LeadOriginalSource.objects.get(lead_id=body["id"]).source_code == "META_ADS"
    assert LeadEvent.objects.filter(lead_id=body["id"], action="CREATED").count() == 1


def test_lead_ids_unique_and_never_reused(make_lead):
    a = make_lead(phone="9000000001")
    b = make_lead(phone="9000000002")
    assert a["id"] != b["id"]


@pytest.mark.parametrize(
    "bad",
    [{"name": ""}, {"phone": "abc"}, {"source": "FAX"}, {"source": ""}, {"email": "not-an-email"}],
)
def test_server_side_validation(dm, client_for, payload, bad):
    r = client_for(dm).post("/api/v1/leads/", payload(**bad), format="json")
    assert r.status_code == 400
    assert Lead.objects.count() == 0


def test_unauthorised_roles_cannot_create_or_list(client_for, make_user, rm_emp, payload):
    for user in (
        rm_emp.user,
        make_user(roles.EMPLOYEE, email="e@example.com"),
        make_user(roles.HR, email="hr@example.com"),
    ):
        c = client_for(user)
        assert c.post("/api/v1/leads/", payload(), format="json").status_code == 403
        assert c.get("/api/v1/leads/").status_code == 403
    from rest_framework.test import APIClient

    assert APIClient().get("/api/v1/leads/").status_code in (401, 403)


def test_admin_sees_source_but_cannot_create(admin_client, make_lead):
    lead = make_lead()
    r = admin_client.get(f"/api/v1/leads/{lead['id']}/")
    assert r.status_code == 200 and r.json()["source"]["code"] == "META_ADS"
    assert admin_client.post("/api/v1/leads/", {"name": "x"}, format="json").status_code == 403


def test_list_search_filters(dm, client_for, make_lead):
    make_lead(name="Asha", phone="9000000001")
    make_lead(name="Bharat", phone="9000000002", source="WEBSITE")
    c = client_for(dm)
    assert c.get("/api/v1/leads/?q=bharat").json()["count"] == 1
    assert c.get("/api/v1/leads/?q=9000000001").json()["count"] == 1
    assert c.get("/api/v1/leads/?source=WEBSITE").json()["count"] == 1


# ---------- duplicates ----------
def test_duplicate_warns_then_override_with_reason(dm, client_for, make_lead, payload):
    first = make_lead()
    c = client_for(dm)
    r = c.post("/api/v1/leads/", payload(phone="098765 43210"), format="json")
    assert r.status_code == 409 and r.json()["code"] == "duplicate_phone_found"
    dup = r.json()["fields"]["duplicates"]
    assert dup[0]["id"] == first["id"]
    assert "source" not in json.dumps(dup).lower() and CANARY not in json.dumps(dup)
    assert Lead.objects.count() == 1
    r = c.post(
        "/api/v1/leads/", payload(override_reason="Same family, different person"), format="json"
    )
    assert r.status_code == 201
    assert Lead.objects.count() == 2
    assert LeadEvent.objects.filter(action="DUPLICATE_OVERRIDE").count() == 1


def test_override_reason_too_short_refused(dm, client_for, make_lead, payload):
    make_lead()
    r = client_for(dm).post("/api/v1/leads/", payload(override_reason="ok"), format="json")
    assert r.status_code == 400 and Lead.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_creates_cannot_both_pass_the_duplicate_check(dm, payload):
    from apps.leads import services
    from apps.leads.errors import DuplicatePhoneFound

    results = []

    def go():
        try:
            services.create_lead(actor=dm, data=payload())
            results.append("ok")
        except DuplicatePhoneFound:
            results.append("dup")
        finally:
            connection.close()

    threads = [threading.Thread(target=go) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == ["dup", "dup", "dup", "ok"]
    assert Lead.objects.count() == 1


# ---------- source write-once / confidentiality ----------
def test_source_cannot_be_edited_through_the_api(dm, client_for, make_lead):
    lead = make_lead()
    r = client_for(dm).patch(
        f"/api/v1/leads/{lead['id']}/",
        {"version": 1, "reason": "fixing the source", "source": "WEBSITE"},
        format="json",
    )
    assert r.status_code == 400
    assert LeadOriginalSource.objects.get(lead_id=lead["id"]).source_code == "META_ADS"


def test_database_blocks_source_update_event_update_and_lead_delete(make_lead):
    from django.db import DatabaseError, transaction

    lead = make_lead()
    for sql in (
        "UPDATE leads_original_source SET source_code='WEBSITE'",
        "DELETE FROM leads_original_source",
        "UPDATE leads_event SET reason='x'",
        "DELETE FROM leads_event",
        "DELETE FROM leads_lead",
        f"UPDATE leads_lead SET id=id+1000 WHERE id={lead['id']}",
    ):
        with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cur:
            cur.execute(sql)


def test_source_never_in_events_or_audit(dm, client_for, make_lead, rm_emp):
    lead = make_lead()
    c = client_for(dm)
    c.patch(
        f"/api/v1/leads/{lead['id']}/",
        {"version": 1, "reason": "city corrected", "city": "Kota"},
        format="json",
    )
    blob = json.dumps(list(LeadEvent.objects.values_list("changes", flat=True)))
    blob += json.dumps(
        list(
            AuditLog.objects.filter(entity_type="lead").values_list(
                "old_value", "new_value", "context"
            )
        ),
        default=str,
    )
    assert CANARY not in blob and "META_ADS" not in blob


# ---------- edit ----------
def test_edit_requires_reason_and_version_and_logs(dm, client_for, make_lead):
    lead = make_lead()
    c = client_for(dm)
    url = f"/api/v1/leads/{lead['id']}/"
    assert c.patch(url, {"version": 1, "city": "Kota"}, format="json").status_code == 400
    assert (
        c.patch(url, {"version": 1, "reason": "x", "city": "Kota"}, format="json").status_code
        == 400
    )
    r = c.patch(url, {"version": 1, "reason": "customer moved", "city": "Kota"}, format="json")
    assert r.status_code == 200 and r.json()["city"] == "Kota" and r.json()["version"] == 2
    ev = LeadEvent.objects.get(action="DETAILS_EDITED")
    assert ev.changes["city"] == {"old": "Jaipur", "new": "Kota"} and ev.reason == "customer moved"
    stale = c.patch(url, {"version": 1, "reason": "stale edit here", "city": "Pune"}, format="json")
    assert stale.status_code == 409 and stale.json()["code"] == "version_conflict"


def test_edit_unknown_field_refused(dm, client_for, make_lead):
    lead = make_lead()
    r = client_for(dm).patch(
        f"/api/v1/leads/{lead['id']}/",
        {"version": 1, "reason": "trying stage", "stage": "CONVERTED"},
        format="json",
    )
    assert r.status_code == 400
    assert Lead.objects.get(pk=lead["id"]).stage == "UNASSIGNED"


def test_edit_phone_rechecks_duplicates(dm, client_for, make_lead):
    make_lead(phone="9000000001")
    b = make_lead(phone="9000000002")
    r = client_for(dm).patch(
        f"/api/v1/leads/{b['id']}/",
        {"version": 1, "reason": "corrected number", "phone": "9000000001"},
        format="json",
    )
    assert r.status_code == 409 and r.json()["code"] == "duplicate_phone_found"


# ---------- assign / reassign / RM scope ----------
def test_assign_reassign_rules(dm, client_for, make_lead, rm_emp, rm2_emp, make_user):
    lead = make_lead()
    c = client_for(dm)
    url = f"/api/v1/leads/{lead['id']}/assign/"
    r = c.post(url, {"rm": rm_emp.pk, "version": 1}, format="json")
    assert (
        r.status_code == 200
        and r.json()["stage"] == "ASSIGNED"
        and r.json()["assigned_rm"] == rm_emp.pk
    )
    # same RM refused; reassignment needs a reason and the new version
    assert (
        c.post(
            url, {"rm": rm_emp.pk, "version": 2, "reason": "again same"}, format="json"
        ).status_code
        == 400
    )
    assert c.post(url, {"rm": rm2_emp.pk, "version": 2}, format="json").status_code == 400
    assert (
        c.post(
            url, {"rm": rm2_emp.pk, "version": 1, "reason": "load balancing"}, format="json"
        ).status_code
        == 409
    )
    r = c.post(url, {"rm": rm2_emp.pk, "version": 2, "reason": "load balancing"}, format="json")
    assert r.status_code == 200 and r.json()["assigned_rm"] == rm2_emp.pk
    assert [a["ended_at"] is not None for a in r.json()["assignments"]] == [True, False]
    # a non-RM employee cannot be assigned
    other = make_user(roles.EMPLOYEE, email="plain@example.com")
    from apps.org.tests.factories import EmployeeFactory

    emp = EmployeeFactory(user=other)
    assert (
        c.post(
            url, {"rm": emp.pk, "version": 3, "reason": "wrong person"}, format="json"
        ).status_code
        == 400
    )


def test_only_assign_permission_may_assign(client_for, make_lead, rm_emp, admin_client):
    lead = make_lead()
    url = f"/api/v1/leads/{lead['id']}/assign/"
    assert (
        client_for(rm_emp.user)
        .post(url, {"rm": rm_emp.pk, "version": 1}, format="json")
        .status_code
        == 403
    )
    assert admin_client.post(url, {"rm": rm_emp.pk, "version": 1}, format="json").status_code == 403


def test_rm_sees_only_own_leads_without_source(dm, client_for, make_lead, rm_emp, rm2_emp):
    a = make_lead(phone="9000000001", marketing_remarks="from the Meta campaign")
    b = make_lead(phone="9000000002")
    c = client_for(dm)
    c.post(f"/api/v1/leads/{a['id']}/assign/", {"rm": rm_emp.pk, "version": 1}, format="json")
    c.post(f"/api/v1/leads/{b['id']}/assign/", {"rm": rm2_emp.pk, "version": 1}, format="json")
    rm = client_for(rm_emp.user)
    lst = rm.get("/api/v1/my-leads/")
    assert lst.status_code == 200 and [x["id"] for x in lst.json()["results"]] == [a["id"]]
    det = rm.get(f"/api/v1/my-leads/{a['id']}/")
    assert det.status_code == 200
    raw = det.content.decode() + lst.content.decode()
    assert CANARY not in raw and "META" not in raw.upper() and "source" not in raw.lower()
    assert "marketing_remarks" not in raw and "Meta campaign" not in raw
    # not-yours and missing are the identical 404
    other, missing = rm.get(f"/api/v1/my-leads/{b['id']}/"), rm.get("/api/v1/my-leads/999999/")
    assert other.status_code == missing.status_code == 404 and other.content == missing.content
    # RM cannot reach marketing endpoints
    assert rm.get(f"/api/v1/leads/{a['id']}/").status_code == 403
    assert rm.get("/api/v1/leads/?source=META_ADS").status_code == 403


def test_source_filter_ignored_for_users_without_source_permission(dm, make_lead):
    from apps.accounts.tests.factories import UserFactory
    from apps.leads import selectors

    make_lead()
    plain = UserFactory()
    qs = selectors.apply_marketing_filters(
        selectors.marketing_leads(plain), plain, {"source": "WEBSITE"}
    )
    assert qs.count() == 1  # filter not applied: no side channel


def test_terminal_lead_is_hidden_from_rm_and_not_editable(dm, client_for, make_lead, rm_emp):
    lead = make_lead()
    c = client_for(dm)
    c.post(f"/api/v1/leads/{lead['id']}/assign/", {"rm": rm_emp.pk, "version": 1}, format="json")
    Lead.objects.filter(pk=lead["id"]).update(stage="CONVERTED")
    assert client_for(rm_emp.user).get(f"/api/v1/my-leads/{lead['id']}/").status_code == 404
    r = c.patch(
        f"/api/v1/leads/{lead['id']}/",
        {"version": 2, "reason": "late edit", "city": "X"},
        format="json",
    )
    assert r.status_code == 409 and r.json()["code"] == "lead_terminal"
    from django.db import DatabaseError, transaction

    with pytest.raises(DatabaseError), transaction.atomic():
        Lead.objects.filter(pk=lead["id"]).update(stage="UNASSIGNED")


def test_inactive_rm_flag_computed_on_read(dm, client_for, make_lead, rm_emp):
    lead = make_lead()
    c = client_for(dm)
    c.post(f"/api/v1/leads/{lead['id']}/assign/", {"rm": rm_emp.pk, "version": 1}, format="json")
    assert c.get(f"/api/v1/leads/{lead['id']}/").json()["rm_inactive_reason"] is None
    rm_emp.user.is_active = False
    rm_emp.user.save()
    assert c.get(f"/api/v1/leads/{lead['id']}/").json()["rm_inactive_reason"] == "RM_LOGIN_INACTIVE"
    rm_emp.is_active = False
    rm_emp.save()
    r = c.get(f"/api/v1/leads/{lead['id']}/").json()
    assert (
        r["rm_inactive_reason"] == "RM_DEACTIVATED" and r["assigned_rm"] == rm_emp.pk
    )  # not auto-reassigned


def test_edit_and_assign_preserve_history(dm, client_for, make_lead, rm_emp):
    lead = make_lead()
    c = client_for(dm)
    c.patch(
        f"/api/v1/leads/{lead['id']}/",
        {"version": 1, "reason": "city fix", "city": "Kota"},
        format="json",
    )
    c.post(f"/api/v1/leads/{lead['id']}/assign/", {"rm": rm_emp.pk, "version": 2}, format="json")
    d = c.get(f"/api/v1/leads/{lead['id']}/").json()
    assert [e["action"] for e in d["events"]] == ["CREATED", "DETAILS_EDITED", "ASSIGNED"]
    assert d["call_history"] == []
