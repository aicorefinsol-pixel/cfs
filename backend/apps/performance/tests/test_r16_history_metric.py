# ruff: noqa: F401, F811  (the shared `people` fixture is imported, then requested by name)
"""R16 measured from the field-presence history at the cutoff (29 Oct 2026).

October 2026 is measured just after its month end (cutoff 1 Nov 00:00 IST, exclusive). Every
change goes through the real services under time travel, so the history holds exactly what
production would record."""

import importlib
import json
from datetime import datetime
from fractions import Fraction

import pytest
from django.apps import apps as django_apps
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.clients import field_history
from apps.clients import services as client_services
from apps.clients.models import Client, ClientFieldPresence
from apps.core.errors import AppError
from apps.core.timeutils import IST
from apps.crm import dashboards
from apps.performance import kra_engine, metrics, services
from apps.performance import review_services as review
from apps.performance.metrics import rm as rm_metrics
from apps.performance.models import MonthlyComponentResult
from apps.performance.tests.test_rm_metrics import _client
from apps.performance.tests.test_rm_plan_end_to_end import _activate_rm_plan, at, ist, people
from apps.verification.tests.support import complete_client_details, department_verifier

pytestmark = pytest.mark.django_db
OCT_CLOSE = (2026, 11, 2, 9, 0)
EMAIL_ONLY = ["name", "mobile", "email"]


def _r16(people, month=10, now=OCT_CLOSE, employee=None):
    with at(*now):
        return metrics.compute(
            "RM_R16", dashboards.month_context(employee or people["rm"], 2026, month)
        )


def _update(people, client, when, **data):
    client.refresh_from_db()
    with at(*when):
        return client_services.update_client(
            actor=people["boss"], client_id=client.pk, version=client.version, data=data
        )


def _raw_client(people, code, onboarded=datetime(2026, 10, 2, 10, 0, tzinfo=IST)):
    """A client row written outside the services (no history at all) - the state of every client
    that existed before the clients 0005 baseline."""
    return Client.objects.create(
        client_code=code,
        name="Raw",
        mobile_raw=code,
        mobile_normalized=code,
        assigned_rm=people["rm"],
        onboarded_at=onboarded,
        created_by=people["rm"].user,
    )


# --- 1-8: historical correctness -------------------------------------------------------------


def test_missing_at_the_cutoff_and_completed_later_stays_missing(people, settings):
    settings.CLIENT_REQUIRED_FIELDS = EMAIL_ONLY
    client = _client(people, "9170000001", when=(2026, 10, 2, 10, 0))
    _update(people, client, (2026, 11, 3, 10, 0), email="c@example.com")
    october = _r16(people, now=(2026, 11, 5, 9, 0))
    assert october.actual == Fraction(0) and october.detail["incomplete_client_ids"] == [client.pk]
    assert _r16(people, month=11, now=(2026, 12, 1, 9, 0)).actual == Fraction(100)


def test_present_at_the_cutoff_and_removed_later_stays_present(people, settings):
    settings.CLIENT_REQUIRED_FIELDS = EMAIL_ONLY
    client = _client(people, "9170000002", when=(2026, 10, 2, 10, 0))
    _update(people, client, (2026, 10, 10, 10, 0), email="c@example.com")
    _update(people, client, (2026, 11, 3, 10, 0), email="")
    assert _r16(people, now=(2026, 11, 5, 9, 0)).actual == Fraction(100)
    assert _r16(people, month=11, now=(2026, 12, 1, 9, 0)).actual == Fraction(0)


def test_several_transitions_resolve_at_each_cutoff(people, settings):
    settings.CLIENT_REQUIRED_FIELDS = EMAIL_ONLY
    client = _client(people, "9170000003", when=(2026, 10, 2, 10, 0))
    _update(people, client, (2026, 10, 10, 10, 0), email="a@example.com")
    _update(people, client, (2026, 10, 20, 10, 0), email="")
    _update(people, client, (2026, 11, 5, 10, 0), email="b@example.com")
    _update(people, client, (2026, 11, 5, 10, 0), email="")  # same instant: id breaks the tie
    client.refresh_from_db()
    states = lambda d: field_history.state_at(  # noqa: E731
        [client], ["email"], d
    )[(client.pk, "email")]
    assert states(datetime(2026, 10, 15, tzinfo=IST)) == (True, None)
    assert states(datetime(2026, 11, 1, tzinfo=IST)) == (False, None)
    assert states(datetime(2026, 12, 1, tzinfo=IST)) == (False, None)
    assert _r16(people).actual == Fraction(0)


def test_a_change_exactly_at_the_cutoff_belongs_to_the_next_month_like_assignments(
    people, settings
):
    settings.CLIENT_REQUIRED_FIELDS = EMAIL_ONLY
    client = _client(people, "9170000004", when=(2026, 10, 2, 10, 0))
    cutoff = datetime(2026, 11, 1, 0, 0, tzinfo=IST)
    _update(people, client, (2026, 11, 1, 0, 0), email="c@example.com")  # recorded_at == cutoff
    assert ClientFieldPresence.objects.get(client=client, source="UPDATE").recorded_at == cutoff
    assert _r16(people).actual == Fraction(0)  # not before the cutoff
    # The assignment helper uses the same exclusive convention (assigned_at < cutoff).
    assert client.pk in rm_metrics._clients_held_at(people["rm"], cutoff)


def test_a_kyc_status_recorded_after_the_cutoff_does_not_change_the_month(people, settings):
    settings.CLIENT_REQUIRED_FIELDS = ["name", "mobile", "kyc_status"]
    client = _client(people, "9170000005", when=(2026, 10, 2, 10, 0))
    with at(2026, 11, 3, 10, 0):
        client_services.set_kyc(
            actor=department_verifier("OPS"), client_id=client.pk, status="PENDING"
        )
    assert _r16(people, now=(2026, 11, 5, 9, 0)).actual == Fraction(0)
    # PENDING counts as "KYC status recorded" (unchanged meaning) for November.
    assert _r16(people, month=11, now=(2026, 12, 1, 9, 0)).actual == Fraction(100)


def test_the_required_list_is_configurable_and_untracked_fields_never_matter(people, settings):
    _client(people, "9170000006", when=(2026, 10, 2, 10, 0))
    settings.CLIENT_REQUIRED_FIELDS = ["name", "mobile"]
    assert _r16(people).actual == Fraction(100)
    settings.CLIENT_REQUIRED_FIELDS = ["name", "mobile", "potential"]  # tracked, not default
    assert _r16(people).actual == Fraction(0)
    del settings.CLIENT_REQUIRED_FIELDS
    value = _r16(people)
    assert value.detail["required_fields"] == list(rm_metrics.CLIENT_REQUIRED_FIELDS_DEFAULT)
    assert value.actual == Fraction(0)


def test_complete_through_the_services_counts_as_complete_with_the_default_list(people):
    client = _client(people, "9170000007", when=(2026, 10, 2, 10, 0))
    with at(2026, 10, 12, 10, 0):
        complete_client_details(people["boss"], client)
    value = _r16(people)
    assert value.actual == Fraction(100) and value.detail["complete_client_ids"] == [client.pk]


def test_reassignment_and_activation_history_still_choose_the_clients(people, make_user):
    from apps.accounts import roles
    from apps.org.models import Department
    from apps.org.tests.factories import EmployeeFactory

    other = EmployeeFactory(
        user=make_user(roles.RELATIONSHIP_MANAGER, email="rm2@example.com"),
        department=Department.objects.get(code="RM"),
    )
    moved = _client(people, "9170000011", when=(2026, 10, 2, 10, 0))
    paused = _client(people, "9170000012", when=(2026, 10, 2, 10, 0))
    with at(2026, 10, 20, 10, 0):
        client_services.reassign(
            actor=people["boss"], client_id=moved.pk, rm_id=other.pk, reason="Territory change"
        )
        client_services.set_active(
            actor=people["boss"], client_id=paused.pk, active=False, reason="Client paused"
        )
    with at(2026, 11, 3, 10, 0):  # after the cutoff: does not move October
        client_services.reassign(
            actor=people["boss"],
            client_id=moved.pk,
            rm_id=people["rm"].pk,
            reason="Territory change back",
        )
    mine, theirs = (
        _r16(people, now=(2026, 11, 5, 9, 0)),
        _r16(people, employee=other, now=(2026, 11, 5, 9, 0)),
    )
    assert mine.na_reason == "NO_CLIENTS"
    assert theirs.detail["incomplete_client_ids"] == [moved.pk]


# --- 9-16: missing evidence, baseline, safety ------------------------------------------------


def test_no_history_before_the_cutoff_is_unavailable_never_a_guess(people):
    raw = _raw_client(people, "RAW-17001")
    value = _r16(people)
    assert value.actual is None and value.na_reason == rm_metrics.FIELD_HISTORY_UNAVAILABLE
    assert value.detail["unavailable_client_ids"] == [raw.pk]
    assert value.detail["unavailable_reasons"] == {field_history.UNKNOWN_NO_RECORD: 1}


def test_a_known_missing_field_decides_even_when_another_is_unknown(people, settings):
    """Incomplete is certain once one required field is known to be missing."""
    settings.CLIENT_REQUIRED_FIELDS = EMAIL_ONLY
    client = _client(people, "9170000008", when=(2026, 10, 2, 10, 0))
    Client.objects.filter(pk=client.pk).update(name="")  # an unrecorded write (bypass)
    value = _r16(people)
    assert value.actual == Fraction(0) and value.detail["incomplete_client_ids"] == [client.pk]


def test_an_unrecorded_change_makes_later_cutoffs_unknown_not_earlier_ones(people, settings):
    settings.CLIENT_REQUIRED_FIELDS = EMAIL_ONLY
    client = _client(people, "9170000009", when=(2026, 10, 2, 10, 0))
    _update(people, client, (2026, 10, 10, 10, 0), email="a@example.com")
    Client.objects.filter(pk=client.pk).update(email="")  # bypass: no history row
    october = _r16(people)
    assert october.actual is None
    assert october.detail["unavailable_reasons"] == {field_history.UNKNOWN_UNTRACKED: 1}
    # A later tracked write closes the gap for cutoffs after it, and shows the inconsistency
    # (it saw "missing" where the history said "present") for the cutoffs before it.
    _update(people, client, (2026, 11, 20, 10, 0), email="b@example.com")
    assert _r16(people, now=(2026, 11, 21, 9, 0)).actual is None  # October: unknown
    assert _r16(people, month=11, now=(2026, 12, 1, 9, 0)).actual == Fraction(100)


def test_the_baseline_is_recorded_at_migration_time_and_never_back_dated(people, settings):
    settings.CLIENT_REQUIRED_FIELDS = EMAIL_ONLY
    raw = _raw_client(people, "RAW-17002")
    Client.objects.filter(pk=raw.pk).update(email="a@example.com")
    migration = importlib.import_module("apps.clients.migrations.0005_client_field_presence")
    with at(2026, 11, 10, 12, 0):  # the moment the migration runs
        migration.baseline(django_apps, None)
    rows = ClientFieldPresence.objects.filter(client=raw)
    assert {r.source for r in rows} == {"BASELINE"} and rows.count() == 8
    assert {r.recorded_at for r in rows} == {datetime(2026, 11, 10, 12, 0, tzinfo=IST)}
    assert raw.onboarded_at < min(r.recorded_at for r in rows)
    assert _r16(people, now=(2026, 11, 12, 9, 0)).na_reason == "FIELD_HISTORY_UNAVAILABLE"
    assert _r16(people, month=11, now=(2026, 12, 1, 9, 0)).actual == Fraction(100)
    migration.baseline(django_apps, None)  # never a second baseline
    assert ClientFieldPresence.objects.filter(client=raw).count() == 8


def test_metric_detail_holds_ids_and_codes_only(people):
    client = _client(people, "9170000010", when=(2026, 10, 2, 10, 0))
    _update(
        people,
        client,
        (2026, 10, 5, 10, 0),
        pan="ABCDE1234F",
        email="secret@example.com",
        reason="Documents received",
    )
    raw = _raw_client(people, "RAW-17003")
    for value in (_r16(people), _r16(people, month=11, now=(2026, 12, 1, 9, 0))):
        dumped = json.dumps(value.detail)
        for secret in ("ABCDE1234F", "secret@example.com", "9170000010", "RAW-17003"):
            assert secret not in dumped
    assert raw.pk in _r16(people).detail["unavailable_client_ids"]


def test_query_count_does_not_grow_with_the_number_of_clients(people):
    def queries():
        with at(*OCT_CLOSE), CaptureQueriesContext(connection) as ctx:
            metrics.compute("RM_R16", dashboards.month_context(people["rm"], 2026, 10))
        return len(ctx.captured_queries)

    for n in range(2):
        _client(people, f"917000002{n}", when=(2026, 10, 2, 10, 0))
    few = queries()
    for n in range(4):
        _client(people, f"917000003{n}", when=(2026, 10, 2, 10, 0))
    assert queries() == few


# --- 10, 18, 21: finalization and contracts ---------------------------------------------------


def test_unavailable_evidence_blocks_finalization(people):
    _activate_rm_plan(people)
    _raw_client(people, "RAW-17004", onboarded=datetime(2026, 11, 20, 10, 0, tzinfo=IST))
    record = services.calculate_month(
        actor=None, employee=people["rm"], year=2026, month=12, now=ist(2027, 1, 2, 9, 0)
    )
    r16 = MonthlyComponentResult.objects.get(
        kpi_score__monthly_performance=record, component__metric_code="RM_R16"
    )
    assert not r16.applicable and r16.na_reason == kra_engine.NA.FIELD_HISTORY_UNAVAILABLE
    blockers = kra_engine.finalization_blockers(record)
    assert [b["kind"] for b in blockers] == ["METRIC_EVIDENCE_UNAVAILABLE"]
    assert "not available for 1 client(s)" in review.describe_blocker(blockers[0])
    with at(2027, 1, 2, 10, 0):
        record = review.submit(actor=people["hr"], performance=record, version=record.version)
        with pytest.raises(AppError):
            review.finalize(actor=people["hr"], performance=record, version=record.version)
    record.refresh_from_db()
    assert record.status == "UNDER_REVIEW"


def test_no_clients_stays_plain_na(people):
    value = _r16(people)
    assert value.actual is None and value.na_reason == "NO_CLIENTS"
    assert value.na_reason != kra_engine.NA.FIELD_HISTORY_UNAVAILABLE


def test_detail_is_deterministic_and_sorted(people, settings):
    settings.CLIENT_REQUIRED_FIELDS = EMAIL_ONLY
    ids = [_client(people, f"917000004{n}", when=(2026, 10, 2, 10, 0)).pk for n in range(3)]
    _update(people, Client.objects.get(pk=ids[1]), (2026, 10, 5, 10, 0), email="c@example.com")
    first, second = _r16(people), _r16(people)
    assert first.detail == second.detail
    assert first.detail["incomplete_client_ids"] == [ids[0], ids[2]]
    assert first.detail["complete_client_ids"] == [ids[1]]
    assert first.detail["field_basis"] == rm_metrics.R16_FIELD_BASIS
