"""N8 (27 Oct 2026): the read-only activation readiness report lists what each KRA plan still
needs from the owner, and changes nothing."""

import json
from datetime import date
from io import StringIO

import pytest
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.performance import activation_readiness
from apps.performance.tests.test_rm_plan_end_to_end import (  # noqa: F401 (shared fixture)
    _activate_rm_plan,
    people,
)

pytestmark = pytest.mark.django_db
TODAY = date(2026, 10, 27)


def _rm(rows):
    return next(r for r in rows if r["configuration"] == "RM_KRA")


def test_the_seeded_rm_plan_lists_every_pending_owner_item(people):  # noqa: F811
    with CaptureQueriesContext(connection) as queries:
        rows = activation_readiness.report(TODAY)
    writes = [
        q["sql"]
        for q in queries.captured_queries
        if q["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
    ]
    assert writes == []
    rm = _rm(rows)
    assert (rm["status"], rm["effective_from"], rm["activation_overdue"]) == (
        "DRAFT",
        date(2026, 12, 1),
        False,
    )
    assert set(rm["placeholder_targets"]) == {
        "RM_R05",
        "RM_R06",
        "RM_R08",
        "RM_R09",
        "RM_R10",
        "RM_R11",
        "RM_R14",
        "RM_R15",
        "RM_R16",
    }
    assert rm["inactive_deduction_rules"] == [
        "DENIED_NO_EVIDENCE_L1",
        "DENIED_NO_EVIDENCE_L2",
        "NON_COMPLIANT_CONTENT",
    ]
    assert any("placeholder" in p for p in rm["activation_problems"])
    assert rm["defaults"] == [] and rm["employees_resolving"] == 0
    assert {r["configuration"] for r in rows} >= {
        "RM_KRA",
        "DM_KRA",
        "INS_KRA",
        "LOAN_KRA",
        "HR_KRA",
    }


def test_an_activated_plan_shows_its_default_and_employees(people):  # noqa: F811
    _activate_rm_plan(people)
    rm = _rm(activation_readiness.report(TODAY))
    assert rm["status"] == "ACTIVE" and rm["activation_problems"] == []
    assert rm["defaults"] == [
        {"department": "RM", "role": "Relationship Manager", "effective_from": date(2026, 12, 1)}
    ]
    assert rm["employees_resolving"] == 1


def test_the_command_prints_codes_and_counts_only(people):  # noqa: F811
    out = StringIO()
    call_command("cfs_activation_readiness", "--date", "2026-10-27", stdout=out)
    text = out.getvalue()
    assert "RM_KRA v1 DRAFT from 2026-12-01" in text and "placeholder targets:" in text
    assert "@" not in text  # no logins or e-mail addresses
    out = StringIO()
    call_command("cfs_activation_readiness", "--json", "--date", "2026-10-27", stdout=out)
    assert _rm(json.loads(out.getvalue()))["status"] == "DRAFT"
