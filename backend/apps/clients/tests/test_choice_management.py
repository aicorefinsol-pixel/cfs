"""C-08 (18 Oct, round 2): client-option management (D-20 seeds; Admin holds
clients.manage_client_options).

GET   /api/v1/clients/choices/          everyone who works with clients; inactive ones only
                                         for managers
POST  /api/v1/clients/choices/          create (code normalised, unique per kind, then fixed)
PATCH /api/v1/clients/choices/<id>/     relabel / reorder / retire / restore - a field not sent
                                         keeps its value; the code never changes
Retiring an option hides it for NEW selections only; clients that carry it keep it."""

import pytest

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.clients.models import Client, ClientChoice

pytestmark = pytest.mark.django_db
CHOICES = "/api/v1/clients/choices/"


@pytest.fixture
def admin(admin_user, client_for):
    return client_for(admin_user)


def test_admin_creates_an_option_with_a_normalised_unique_code(admin):
    created = admin.post(
        CHOICES,
        {"kind": "CLIENT_TYPE", "code": "family office", "label": "Family Office", "sort_order": 8},
        format="json",
    )
    assert created.status_code == 201, created.content
    assert created.json()["code"] == "FAMILY_OFFICE" and created.json()["is_active"] is True
    duplicate = admin.post(
        CHOICES, {"kind": "CLIENT_TYPE", "code": "Family_Office", "label": "Again"}, format="json"
    )
    assert duplicate.status_code == 400 and "code" in duplicate.json()["fields"]
    # The same code under the other kind is a different option.
    other = admin.post(
        CHOICES,
        {"kind": "POTENTIAL", "code": "FAMILY_OFFICE", "label": "Family office"},
        format="json",
    )
    assert other.status_code == 201
    assert (
        admin.post(
            CHOICES, {"kind": "CLIENT_TYPE", "code": "", "label": "No code"}, format="json"
        ).status_code
        == 400
    )
    row = AuditLog.objects.filter(action="client.choice_saved").first()
    assert row is not None and row.actor_user is not None


def test_an_edit_keeps_what_was_not_sent_and_never_changes_the_code(admin):
    hni = ClientChoice.objects.get(kind="CLIENT_TYPE", code="HNI")
    before = (hni.sort_order, hni.is_active)
    relabelled = admin.patch(
        f"{CHOICES}{hni.pk}/",
        {"kind": "CLIENT_TYPE", "label": "High Net Worth", "code": "CHANGED"},
        format="json",
    )
    assert relabelled.status_code == 200, relabelled.content
    hni.refresh_from_db()
    assert hni.label == "High Net Worth" and hni.code == "HNI"
    assert (hni.sort_order, hni.is_active) == before  # not reset by a partial edit
    row = AuditLog.objects.filter(action="client.choice_saved", entity_id=str(hni.pk)).latest("id")
    assert row.old_value["label"] == "HNI" and row.new_value["label"] == "High Net Worth"


def test_retiring_hides_the_option_for_new_selections_only(
    admin, client_for, rm_emp, assigned_lead, convert
):
    minor = ClientChoice.objects.get(kind="CLIENT_TYPE", code="MINOR")
    converted = convert(assigned_lead(), client_type="MINOR")
    assert converted.status_code == 201, converted.content
    retired = admin.patch(
        f"{CHOICES}{minor.pk}/",
        {"kind": "CLIENT_TYPE", "label": "Minor", "is_active": False},
        format="json",
    )
    assert retired.status_code == 200 and retired.json()["is_active"] is False
    rm_codes = [c["code"] for c in client_for(rm_emp.user).get(CHOICES).json()]
    assert "MINOR" not in rm_codes and "HNI" in rm_codes
    assert "MINOR" in [c["code"] for c in admin.get(CHOICES).json()]  # managers see all
    # A new conversion can no longer pick it ...
    refused = convert(assigned_lead(phone="9876500002"), mobile="9876500002", client_type="MINOR")
    assert refused.status_code == 400 and "client_type" in refused.json()["fields"]
    # ... while the existing client keeps it.
    assert Client.objects.get(pk=converted.json()["id"]).client_type_id == minor.pk
    restored = admin.patch(
        f"{CHOICES}{minor.pk}/",
        {"kind": "CLIENT_TYPE", "label": "Minor", "is_active": True},
        format="json",
    )
    assert restored.json()["is_active"] is True


def test_only_option_managers_can_change_options(client_for, make_user, rm_emp):
    hni = ClientChoice.objects.get(kind="CLIENT_TYPE", code="HNI")
    for user in (
        rm_emp.user,
        make_user(roles.HR, email="hr@example.com"),
        make_user(roles.MIS_EXECUTIVE, email="mis@example.com"),
        make_user(roles.ADMIN, roles.BOSS, email="boss-only@example.com"),
    ):
        c = client_for(user)
        if user.has_perm("clients.manage_client_options"):
            continue  # Boss is held on top of Admin, which holds the permission
        assert (
            c.post(
                CHOICES, {"kind": "CLIENT_TYPE", "code": "X", "label": "X"}, format="json"
            ).status_code
            == 403
        )
        assert (
            c.patch(
                f"{CHOICES}{hni.pk}/", {"kind": "CLIENT_TYPE", "label": "Hacked"}, format="json"
            ).status_code
            == 403
        )
    hni.refresh_from_db()
    assert hni.label == "HNI" and not ClientChoice.objects.filter(code="X").exists()


def test_an_edit_must_name_the_options_own_kind(admin):
    hni = ClientChoice.objects.get(kind="CLIENT_TYPE", code="HNI")
    response = admin.patch(
        f"{CHOICES}{hni.pk}/", {"kind": "POTENTIAL", "label": "Moved"}, format="json"
    )
    assert response.status_code == 404
    hni.refresh_from_db()
    assert hni.kind == "CLIENT_TYPE" and hni.label == "HNI"
