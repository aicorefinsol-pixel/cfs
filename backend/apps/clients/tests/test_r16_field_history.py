# ruff: noqa: F811  (the shared `people` fixture is imported, then requested by name)
"""R16 field-presence history (29 Oct 2026): what the production write paths record, that the
history never holds a field value, that it is append-only, and that it commits or rolls back
with the client change."""

import ast
import pathlib
from datetime import datetime

import pytest
from django.db import DatabaseError, transaction

from apps.clients import field_history
from apps.clients import services as client_services
from apps.clients.models import Client, ClientFieldPresence
from apps.core.timeutils import IST
from apps.performance.tests.test_rm_metrics import _client, at, people  # noqa: F401
from apps.verification.tests.support import department_verifier

pytestmark = pytest.mark.django_db


def _rows(client):
    return list(
        ClientFieldPresence.objects.filter(client=client)
        .order_by("recorded_at", "id")
        .values_list("field", "present", "was_present", "source")
    )


def _update(people, client, actor=None, **data):
    client.refresh_from_db()
    return client_services.update_client(
        actor=actor or people["admin"], client_id=client.pk, version=client.version, data=data
    )


def test_conversion_records_every_tracked_field_once_at_the_server_time(people):
    client = _client(people, "9160000001", when=(2026, 10, 2, 10, 0))
    rows = list(ClientFieldPresence.objects.filter(client=client))
    assert sorted(r.field for r in rows) == sorted(field_history.TRACKED_FIELDS)
    assert {r.source for r in rows} == {"CONVERSION"} and {r.was_present for r in rows} == {None}
    assert {r.recorded_at for r in rows} == {datetime(2026, 10, 2, 10, 0, tzinfo=IST)}
    assert {r.field: r.present for r in rows} == {
        "name": True,
        "mobile": True,
        "pan": False,
        "email": False,
        "city": False,
        "client_type": False,
        "potential": False,
        "kyc_status": False,
    }
    assert {r.actor_id for r in rows} == {people["rm"].user.pk}


def test_updates_record_only_presence_changes_and_noops_record_nothing(people):
    client = _client(people, "9160000002", when=(2026, 10, 2, 10, 0))
    with at(2026, 10, 5, 10, 0):
        _update(people, client, email="c@example.com", city="Jaipur", remarks="note")
        _update(people, client, email="other@example.com")  # still present: no row
        _update(people, client, city="Jaipur")  # no change at all
        _update(people, client, email="")  # removed
    tracked = [r for r in _rows(client) if r[3] == "UPDATE"]
    # One update changing two fields -> two rows (tracked-field order); the second e-mail change
    # keeps it present (no row); the city no-op records nothing; clearing the e-mail is a row.
    assert tracked == [
        ("email", True, False, "UPDATE"),
        ("city", True, False, "UPDATE"),
        ("email", False, True, "UPDATE"),
    ]


def test_kyc_recording_follows_the_existing_meaning_of_recorded(people):
    client = _client(people, "9160000003", when=(2026, 10, 2, 10, 0))
    ops = department_verifier("OPS")
    with at(2026, 10, 6, 10, 0):
        client = client_services.set_kyc(actor=ops, client_id=client.pk, status="PENDING")
        client = client_services.set_kyc(
            actor=ops,
            client_id=client.pk,
            status="COMPLETED",
            completed_on=datetime(2026, 10, 6).date(),
        )
    kyc = [r for r in _rows(client) if r[0] == "kyc_status"]
    # UNKNOWN -> PENDING is "recorded" (one transition); PENDING -> COMPLETED changes nothing.
    assert kyc == [("kyc_status", False, None, "CONVERSION"), ("kyc_status", True, False, "KYC")]


def test_reassignment_and_activation_record_no_field_presence(people):
    client = _client(people, "9160000004", when=(2026, 10, 2, 10, 0))
    before = len(_rows(client))
    with at(2026, 10, 7, 10, 0):
        client = client_services.set_active(
            actor=people["admin"], client_id=client.pk, active=False, reason="Client paused"
        )
        client_services.set_active(
            actor=people["admin"], client_id=client.pk, active=True, reason="Client is back"
        )
    assert len(_rows(client)) == before


def test_the_history_never_holds_a_field_value(people):
    client = _client(people, "9160000005", when=(2026, 10, 2, 10, 0))
    with at(2026, 10, 5, 10, 0):
        _update(people, client, pan="ABCDE1234F", email="secret@example.com", reason="KYC docs")
    columns = {f.column for f in ClientFieldPresence._meta.get_fields() if hasattr(f, "column")}
    assert columns == {
        "id",
        "client_id",
        "field",
        "present",
        "was_present",
        "source",
        "actor_id",
        "recorded_at",
    }
    dumped = repr(list(ClientFieldPresence.objects.filter(client=client).values()))
    for secret in ("ABCDE1234F", "secret@example.com", "9160000005"):
        assert secret not in dumped


def test_rows_are_append_only_in_the_database(people):
    client = _client(people, "9160000006", when=(2026, 10, 2, 10, 0))
    row = ClientFieldPresence.objects.filter(client=client).first()
    for attempt in (
        lambda: ClientFieldPresence.objects.filter(pk=row.pk).update(present=not row.present),
        lambda: ClientFieldPresence.objects.filter(pk=row.pk).delete(),
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            attempt()
    assert ClientFieldPresence.objects.get(pk=row.pk).present == row.present


def test_a_failed_history_write_rolls_the_client_change_back(people, monkeypatch):
    client = _client(people, "9160000007", when=(2026, 10, 2, 10, 0))

    def boom(*args, **kwargs):
        raise DatabaseError("history unavailable")

    monkeypatch.setattr(ClientFieldPresence.objects, "bulk_create", boom)
    with at(2026, 10, 5, 10, 0), pytest.raises(DatabaseError):
        _update(people, client, email="c@example.com")
    client.refresh_from_db()
    assert client.email == "" and client.version == 1


def test_recorded_at_is_the_server_time_never_a_supplied_date(people):
    client = _client(people, "9160000008", when=(2026, 10, 2, 10, 0))
    with at(2026, 10, 9, 15, 30):
        _update(people, client, email="c@example.com", recorded_at="2026-01-01T00:00:00Z")
    row = ClientFieldPresence.objects.filter(client=client, source="UPDATE").get()
    assert row.recorded_at == datetime(2026, 10, 9, 15, 30, tzinfo=IST)


def test_every_production_client_write_goes_through_a_tracked_path():
    """Guard against a bypass: outside tests and migrations, the client row is created only by
    conversion.convert and saved only by the services that record presence changes (or that
    change no tracked field: reassign, set_active); no queryset update / bulk write exists."""
    apps_dir = pathlib.Path(__file__).resolve().parents[2]
    # The three modules that may save an InsuranceClient (each function must append its history
    # row). deactivation.py releases a deactivated employee's clients; work.py hands a
    # CRM-created record on to another Insurance employee. Both write an InsuranceClientEvent.
    INSURANCE_CLIENT_WRITERS = {
        "insurance/client_policy_services.py",
        "insurance/deactivation.py",
        "insurance/work.py",
    }
    allowed_saves = {
        ("clients/services.py", fn) for fn in ("update_client", "set_kyc", "reassign", "set_active")
    }
    # The Insurance app has its OWN client model (InsuranceClient), not clients.Client, so R16
    # presence rows do not apply to it. Its writes are guarded by their own contract instead: each
    # function that saves an InsuranceClient must also append an InsuranceClientEvent history row.
    insurance_saves, insurance_untracked = set(), set()
    found_saves, creates, bulk = set(), [], []
    for path in apps_dir.rglob("*.py"):
        rel = path.relative_to(apps_dir).as_posix()
        if "/tests/" in rel or "/migrations/" in rel or rel.startswith("tests/"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
            for node in ast.walk(fn):
                if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                    continue
                target = ast.unparse(node.func.value)
                if node.func.attr == "save" and target == "client":
                    if rel in INSURANCE_CLIENT_WRITERS:
                        insurance_saves.add(fn.name)
                        records_event = any(
                            isinstance(c, ast.Call)
                            and ast.unparse(c.func) == "InsuranceClientEvent.objects.create"
                            for c in ast.walk(fn)
                        )
                        if not records_event:
                            insurance_untracked.add(fn.name)
                    else:
                        found_saves.add((rel, fn.name))
                if target == "Client.objects" and node.func.attr in (
                    "create",
                    "bulk_create",
                    "bulk_update",
                    "update",
                ):
                    creates.append((rel, fn.name, node.func.attr))
                if node.func.attr == "update" and "Client.objects" in target:
                    bulk.append((rel, fn.name))
    assert found_saves <= allowed_saves, found_saves - allowed_saves
    # Exactly the seven reviewed Insurance client writes exist, and every one records its history.
    assert insurance_saves == {
        "hand_over",
        "update_client",
        "set_client_active",
        "link_prospect",
        "unlink_prospect",
        "assign_client",
        "_release_clients",
    }, insurance_saves
    assert insurance_untracked == set(), insurance_untracked
    # The reviewed creation paths: the Lead conversion, and (5 Dec 2026) the Business Sourcing
    # client
    # creation, which writes the initial field history in the same transaction (record_initial).
    assert sorted(creates) == sorted(
        [
            ("clients/conversion.py", "convert", "create"),
            ("sourcing/client_services.py", "_crm_client", "create"),
        ]
    )
    assert bulk == []


def test_tracked_fields_match_the_r16_supported_keys():
    from apps.performance.metrics import rm

    assert field_history.TRACKED_FIELDS == rm.CLIENT_FIELD_KEYS
    assert set(field_history.TRACKED_FIELDS) == {c.value for c in field_history.ClientField}


def test_presence_has_the_r16_meaning():
    c = Client(
        name="A", mobile_normalized="", pan=None, email="x@y.z", city="", kyc_status="PENDING"
    )
    assert field_history.presence(c) == {
        "name": True,
        "mobile": False,
        "pan": False,
        "email": True,
        "city": False,
        "client_type": False,
        "potential": False,
        "kyc_status": True,
    }
    c.kyc_status = "UNKNOWN"
    assert field_history.presence(c)["kyc_status"] is False
