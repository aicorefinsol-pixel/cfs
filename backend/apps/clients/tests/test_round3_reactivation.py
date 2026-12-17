"""Round 3 (WS-C, C6): client deactivation / reactivation - Admin only, a reason is required,
each change is evented and audited with a version bump, and a repeated request is refused.
Test-only."""

import pytest

from apps.audit.models import AuditLog
from apps.clients.models import Client, ClientEvent

pytestmark = pytest.mark.django_db


@pytest.fixture
def client_obj(assigned_lead, convert):
    assert convert(assigned_lead()).status_code == 201
    return Client.objects.get()


def _post(c, client, action, reason="Client asked to pause"):
    # N3 (27 Oct 2026): the request carries the version the screen shows (stale -> 409).
    version = Client.objects.get(pk=client.pk).version
    return c.post(
        f"/api/v1/clients/{client.pk}/{action}/",
        {"reason": reason, "version": version},
        format="json",
    )


def test_deactivate_and_reactivate_round_trip(client_for, rm_emp, client_obj, admin_client):
    rm = client_for(rm_emp.user)
    assert _post(rm, client_obj, "deactivate").status_code == 403  # the RM cannot
    assert _post(admin_client, client_obj, "deactivate", reason=" ").status_code == 400
    version = client_obj.version
    off = _post(admin_client, client_obj, "deactivate")
    assert off.status_code == 200 and off.json()["is_active"] is False
    assert _post(admin_client, client_obj, "deactivate").status_code == 400  # already
    assert _post(rm, client_obj, "reactivate").status_code == 403
    on = _post(admin_client, client_obj, "reactivate", reason="Client resumed investing")
    assert on.status_code == 200 and on.json()["is_active"] is True
    assert _post(admin_client, client_obj, "reactivate").status_code == 400  # already
    client_obj.refresh_from_db()
    assert client_obj.is_active and client_obj.version == version + 2
    assert list(
        ClientEvent.objects.filter(
            client=client_obj, action__in=("client.deactivated", "client.reactivated")
        )
        .order_by("id")
        .values_list("action", flat=True)
    ) == ["client.deactivated", "client.reactivated"]
    audits = AuditLog.objects.filter(
        entity_type="client",
        entity_id=str(client_obj.pk),
        action__in=("client.deactivated", "client.reactivated"),
    )
    assert sorted(a.new_value["reason"] for a in audits) == [
        "Client asked to pause",
        "Client resumed investing",
    ]
    # the owner RM still sees the reactivated client
    assert rm.get(f"/api/v1/clients/{client_obj.pk}/").status_code == 200
