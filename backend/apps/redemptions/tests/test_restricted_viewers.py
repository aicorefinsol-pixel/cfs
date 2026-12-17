"""Redemption isolation: the Clients app keeps the Digital Marketing confidentiality rule but must
not import or name the Redemptions app. Redemptions registers its own lookups with it at start-up
(redemptions/apps.py, redemptions/restricted_viewers.py). These tests pin that registration, the
exact audit / notice behaviour for every kind of restricted reader, and the dependency direction.
The existing guard in test_regression_untouched.py stays as it is."""

import ast
import pathlib
import re
import uuid

import pytest

from apps.audit import services as audit
from apps.audit.models import AuditLog
from apps.clients import confidentiality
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
from apps.crm.tests.intake_support import RESTRICTION_KINDS, fresh, restrict
from apps.notifications.models import Notification, NotificationKind
from apps.redemptions import restricted_viewers
from apps.redemptions.models import (
    PortfolioUpdateObligation,
    RedemptionExecution,
    RedemptionRequestEvent,
)

from .support import new_request

__all__ = [
    "assign",
    "assigned_lead",
    "client_obj",
    "convert",
    "dm",
    "make_lead",
    "payload",
    "rm2_emp",
    "rm_emp",
]

pytestmark = pytest.mark.django_db
APPS = pathlib.Path(__file__).resolve().parents[2]


@pytest.fixture
def internal_client(rm_emp, client_for):
    response = client_for(rm_emp.user).post(
        "/api/v1/clients/intake/",
        {
            "name": "Internal Person",
            "mobile": "+91 91234 56780",
            "acquisition_source": "SELF_GENERATED",
            "idempotency_key": str(uuid.uuid4()),
        },
        format="json",
    )
    assert response.status_code == 201, response.content
    from apps.clients.models import Client

    return Client.objects.get(pk=response.json()["id"])


def _request_with_event(client, rm_emp, recipient):
    request = new_request(client, rm_emp, rm_emp.user)
    event = RedemptionRequestEvent.objects.create(
        request=request, action="request.submitted", actor=rm_emp.user
    )
    audit.record(
        action="redemption.request_submitted",
        entity_type="redemption_request",
        entity_id=request.pk,
        actor=rm_emp.user,
        use_request_user=False,
        new={"status": "SUBMITTED"},
    )
    note = Notification.objects.create(
        recipient=recipient,
        kind=NotificationKind.REDEMPTION,
        title="A redemption was submitted",
        body="Open Redemptions to review it.",  # no Client ID in the text
        dedup_key=f"rq:{event.pk}:{recipient.pk}",
    )
    return request, note


# --- the registration ----------------------------------------------------------------------------


def test_the_redemptions_app_registers_both_lookups_exactly_once():
    assert confidentiality._AUDIT_HOOKS.count(restricted_viewers.audit_rows) == 1
    assert confidentiality._NOTICE_HOOKS.count(restricted_viewers.hidden_notice_ids) == 1
    confidentiality.register_audit_hook(restricted_viewers.audit_rows)  # idempotent
    confidentiality.register_notice_hook(restricted_viewers.hidden_notice_ids)
    assert confidentiality._AUDIT_HOOKS.count(restricted_viewers.audit_rows) == 1
    assert confidentiality._NOTICE_HOOKS.count(restricted_viewers.hidden_notice_ids) == 1


# --- audit rows ---------------------------------------------------------------------------------


def test_audit_rows_of_an_internal_clients_redemption_are_hidden_and_others_are_not(
    client_obj, internal_client, rm_emp, admin_user
):
    hidden_request, _ = _request_with_event(internal_client, rm_emp, admin_user)
    shown_request, _ = _request_with_event(client_obj, rm_emp, admin_user)
    visible = AuditLog.objects.exclude(confidentiality.audit_q())
    ids = set(visible.filter(entity_type="redemption_request").values_list("entity_id", flat=True))
    assert str(hidden_request.pk) not in ids
    assert str(shown_request.pk) in ids


def test_the_audit_rule_names_every_redemption_entity_type():
    rows = str(restricted_viewers.audit_rows([]))
    for entity in ("redemption_request", "redemption_execution", "redemption_portfolio_update"):
        assert entity in rows
    assert RedemptionExecution and PortfolioUpdateObligation  # the models the lookups cover


# --- notices ------------------------------------------------------------------------------------


@pytest.mark.parametrize("how", RESTRICTION_KINDS + ("superuser",))
def test_a_notice_about_an_internal_clients_redemption_is_hidden_from_every_restricted_reader(
    how, internal_client, rm_emp, make_user
):
    reader = restrict(make_user(email=f"reader.{how}@example.com"), how)
    _, note = _request_with_event(internal_client, rm_emp, reader)
    own = Notification.objects.filter(recipient=reader)
    assert note in own
    assert not confidentiality.visible_notifications(own, reader).filter(pk=note.pk).exists()


def test_the_same_notice_is_visible_to_an_unrestricted_reader_and_for_another_client(
    client_obj, internal_client, rm_emp, make_user, admin_user
):
    plain = fresh(make_user(email="plain.reader@example.com"))
    _, note = _request_with_event(internal_client, rm_emp, plain)
    own = Notification.objects.filter(recipient=plain)
    assert confidentiality.visible_notifications(own, plain).filter(pk=note.pk).exists()
    restricted = restrict(admin_user, "direct")
    _, ordinary = _request_with_event(client_obj, rm_emp, restricted)
    assert (
        confidentiality.visible_notifications(
            Notification.objects.filter(recipient=restricted), restricted
        )
        .filter(pk=ordinary.pk)
        .exists()
    )


def test_a_notice_without_a_matching_key_is_left_alone(internal_client, rm_emp, admin_user):
    restricted = restrict(admin_user, "role")
    request, _ = _request_with_event(internal_client, rm_emp, restricted)
    notes = [(1, "t", "b", "rq:abc:1"), (2, "t", "b", "other:5:1"), (3, "t", "b", "rq:1")]
    assert restricted_viewers.hidden_notice_ids(notes, [request.client_id]) == set()


# --- the dependency direction -------------------------------------------------------------------


def _imports(path):
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
            found.update(f"{node.module}.{a.name}" for a in node.names)
        elif isinstance(node, ast.Import):
            found.update(a.name for a in node.names)
    return found


def test_the_confidentiality_module_does_not_import_or_name_the_redemptions_app():
    path = APPS / "clients" / "confidentiality.py"
    assert not [m for m in _imports(path) if "redemption" in m]
    assert not re.search("redemption", path.read_text(encoding="utf-8-sig"), re.IGNORECASE)


def test_only_the_two_approved_clients_modules_mention_redemptions():
    mentions = sorted(
        path.name
        for path in (APPS / "clients").rglob("*.py")
        if "tests" not in path.parts
        and "migrations" not in path.parts
        and re.search("redemption", path.read_text(encoding="utf-8-sig"), re.IGNORECASE)
    )
    assert mentions == ["portfolio.py", "services.py"]  # the pinned portfolio-update hooks


def test_the_redemptions_lookups_depend_only_on_their_own_models_and_django():
    imports = _imports(APPS / "redemptions" / "restricted_viewers.py")
    assert not [
        m for m in imports if m.startswith("apps.") and not m.startswith("apps.redemptions")
    ]
    assert not [m for m in imports if m.startswith(("apps.clients", "apps.audit"))]
