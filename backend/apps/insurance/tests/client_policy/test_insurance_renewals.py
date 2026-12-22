"""Renewal dashboard (2 Nov 2026): IST buckets at their boundaries, lapsed counted separately,
cancelled never counted, renewed counter (Q3), month selector, Python/SQL normalisation parity,
and the single-writer guard for policy numbers."""

import ast
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
import time_machine
from django.db.models import CharField, Value

from apps.core.timeutils import IST
from apps.insurance import client_policy_services as svc
from apps.insurance.models import InsurancePolicyTerm

from .support import POLICIES, SUMMARY

pytestmark = pytest.mark.django_db


def _policy_expiring(make_policy, client, expiry, number):
    from ..cov_b_support import general_type

    return make_policy(
        client,
        insurance_type=general_type().pk,  # 19 Dec 2026: General has no grace period
        policy_number=number,
        start_date=(expiry - timedelta(days=364)).isoformat(),
        expiry_date=expiry.isoformat(),
    )


def test_buckets_use_the_ist_date_at_every_boundary(
    ins_client, make_client, make_policy, frozen_today
):
    client = make_client()
    today = frozen_today
    offsets = {
        "overdue": [-1],
        "today": [0],
        "days_1_7": [1, 7],
        "days_8_15": [8, 15],
        "days_16_30": [16, 30],
        "days_30_plus": [31],
    }
    for days in offsets.values():
        for day in days:
            _policy_expiring(make_policy, client, today + timedelta(days=day), f"B{day + 100}")
    body = ins_client.get(SUMMARY).json()
    assert body["as_of"] == "2026-11-10" and body["month"] == "2026-11"
    # 3 Nov 2026: buckets count renewals that are DUE (30-day workflow window). A policy
    # expiring in 31 days is not due yet (UPCOMING), so days_30_plus stays empty.
    expected = {k: (0 if k == "days_30_plus" else len(v)) for k, v in offsets.items()}
    assert body["buckets"] == expected
    for bucket in offsets:
        listed = ins_client.get(POLICIES, {"bucket": bucket}).json()
        assert listed["count"] == expected[bucket]


def test_the_day_turns_at_ist_midnight_not_utc(ins_client, make_client, make_policy):
    with time_machine.travel(datetime(2026, 11, 10, 12, 0, tzinfo=IST), tick=False):
        _policy_expiring(make_policy, make_client(), date(2026, 11, 10), "MID-1")
    # 18:31 UTC on 9 Nov is already 00:01 IST on 10 Nov: the policy expires "today".
    with time_machine.travel(datetime(2026, 11, 10, 0, 1, tzinfo=IST), tick=False):
        assert ins_client.get(SUMMARY).json()["buckets"]["today"] == 1
    # 23:59 IST on 10 Nov (18:29 UTC): still today; one minute later it is overdue.
    with time_machine.travel(datetime(2026, 11, 10, 23, 59, tzinfo=IST), tick=False):
        assert ins_client.get(SUMMARY).json()["buckets"]["today"] == 1
    with time_machine.travel(datetime(2026, 11, 11, 0, 0, tzinfo=IST), tick=False):
        assert ins_client.get(SUMMARY).json()["buckets"]["overdue"] == 1


def test_lapsed_are_separate_and_cancelled_never_counted(
    ins_client, make_client, make_policy, frozen_today
):
    client = make_client()
    lapsed = _policy_expiring(make_policy, client, date(2026, 11, 1), "LAP-1")
    ins_client.post(f"{POLICIES}{lapsed['id']}/lapse/", {"version": 1}, format="json")
    cancelled = _policy_expiring(make_policy, client, date(2026, 11, 20), "CAN-1")
    ins_client.post(f"{POLICIES}{cancelled['id']}/cancel/", {"version": 1}, format="json")
    body = ins_client.get(SUMMARY).json()
    assert sum(body["buckets"].values()) == 0
    assert body["lapsed_count"] == 1


def test_the_renewed_counter_counts_renewal_terms_by_completion_month(
    ins_client, make_client, make_policy, frozen_today
):
    client = make_client()
    first = make_policy(
        client, policy_number="RC-1", start_date="2026-11-05", expiry_date="2027-11-04"
    )  # a first term in Nov: NOT counted
    other = make_policy(
        client, policy_number="RC-2", start_date="2025-12-01", expiry_date="2026-11-30"
    )
    renewed = ins_client.post(
        f"{POLICIES}{other['id']}/renew/",
        {
            "version": 1,
            "premium_amount": "1",
            "premium_frequency": "ANNUAL",
            "start_date": "2026-11-25",
            "expiry_date": "2027-11-24",
        },
        format="json",
    )
    assert renewed.status_code == 200, renewed.content
    later = ins_client.post(
        f"{POLICIES}{first['id']}/renew/",
        {
            "version": 1,
            "premium_amount": "1",
            "premium_frequency": "ANNUAL",
            "start_date": "2027-01-15",
            "expiry_date": "2028-01-14",
        },
        format="json",
    )
    assert later.status_code == 200
    # 3 Nov 2026: counted in the month the renewal was completed (both on 10 Nov), not the
    # month the new term starts (previously Q3: November and January).
    assert ins_client.get(SUMMARY).json()["renewed_count"] == 2
    assert ins_client.get(SUMMARY, {"month": "2027-01"}).json()["renewed_count"] == 0
    assert ins_client.get(SUMMARY, {"month": "2026-10"}).json()["renewed_count"] == 0


@pytest.mark.parametrize("month", ["2026-13", "2026-1", "26-11", "2026/11", "abc", "1899-12"])
def test_a_bad_month_is_400(ins_client, frozen_today, month):
    response = ins_client.get(SUMMARY, {"month": month})
    assert response.status_code == 400 and "month" in response.json()["fields"]


def test_the_month_range_handles_december():
    assert svc.parse_month("2026-12", date(2026, 1, 1))[:2] == (date(2026, 12, 1), date(2027, 1, 1))


# --- normalisation parity and single writer ---------------------------------------------------


@pytest.mark.parametrize("raw", ["sh/2026/0001", " a.b-c d ", "X-1/2.3 4", "abc123", "Z"])
def test_python_and_sql_policy_number_keys_agree(raw):
    """The exact ORM expression used for historical terms yields the Python key."""
    display, key = svc.normalize_policy_number(raw)
    sql_key = InsurancePolicyTerm.objects.annotate(
        raw=Value(display, output_field=CharField())
    ).annotate(k=svc._number_key_sql("raw"))
    from django.db import connection

    compiled, params = sql_key.query.get_compiler(using="default").as_sql()
    assert "regexp_replace" in compiled
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT upper(regexp_replace(%s, %s, '', 'g'))", [display, svc._NUMBER_SQL_PATTERN]
        )
        assert cursor.fetchone()[0] == key


def test_only_the_client_policy_service_writes_policy_numbers():
    """Single-writer guard: outside client_policy_services, no backend code assigns
    policy_number / policy_number_key or passes them as keyword arguments; inside it, every
    writer calls reserve_policy_numbers first."""
    backend = Path(svc.__file__).resolve().parents[2]
    offenders = []
    for path in backend.joinpath("apps").rglob("*.py"):
        if "tests" in path.parts or "migrations" in path.parts:
            continue
        if path.name == "client_policy_services.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            targets = []
            if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Attribute) and target.attr in (
                    "policy_number",
                    "policy_number_key",
                ):
                    offenders.append(f"{path}:{node.lineno}")
            if isinstance(node, ast.Call):
                for kw in node.keywords:
                    if kw.arg in ("policy_number", "policy_number_key") and not (
                        "models.py" == path.name or "serializers" in path.name
                    ):
                        offenders.append(f"{path}:{node.lineno}")
    assert offenders == []
    tree = ast.parse(Path(svc.__file__).read_text(encoding="utf-8-sig"))
    writers = {}
    for func in [
        n
        for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name != "reserve_policy_numbers"
    ]:  # the reservation itself only reads
        src = ast.unparse(func)
        if "policy_number_key=" in src or ".policy_number_key =" in src:
            writers[func.name] = "reserve_policy_numbers(" in src
    assert writers == {"create_policy": True, "renew_policy": True}
