"""Typed text with no reliable client link: what a Digital Marketing holder gets instead."""

from datetime import date
from types import SimpleNamespace

import pytest

from apps.accounts import roles
from apps.clients import restricted_text
from apps.clients.restricted_text import HIDDEN_TEXT
from apps.crm.tests.intake_support import restrict
from apps.tasks.models import TaskSource


@pytest.mark.parametrize(
    "value,hidden",
    [
        (None, None),
        ("", ""),
        ([], []),
        ({}, {}),
        ("Call Mr Rao", HIDDEN_TEXT),
        ({"note": "x"}, {}),
        (["x"], []),
        (12, None),
    ],
)
def test_the_placeholder_keeps_the_shape(value, hidden):
    assert restricted_text.placeholder(value) == hidden


def _task(**overrides):
    values = {
        "source": TaskSource.SCHEDULED,
        "schedule_id": 1,
        "occurrence_date": date(2026, 12, 1),
        "schedule": SimpleNamespace(title="Daily report", description=""),
        "responsibility": SimpleNamespace(description="Send the report"),
        "title": "Daily report — 01 Dec 2026",
        "description": "Send the report",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_only_unchanged_recurring_setup_text_is_kept():
    keeps = restricted_text.is_setup_text
    assert keeps(_task(), "title") and keeps(_task(), "description")
    assert not keeps(_task(title="Call Mr Rao"), "title")
    assert not keeps(_task(description="Edited"), "description")
    assert not keeps(_task(responsibility=None), "description")
    assert not keeps(_task(), "blocked_reason")
    for unproven in (
        None,
        _task(source="MANUAL"),
        _task(schedule_id=None),
        _task(occurrence_date=None),
    ):
        assert not keeps(unproven, "title")


def test_an_audit_row_of_typed_records_shows_no_values():
    row = {
        "old_value": {"title": "Call Mr Rao"},
        "new_value": {"status": "DONE"},
        "context": {"actor_email": "a@example.com", "reason": "x"},
        "reason": "Typed reason",
    }
    cleaned = restricted_text.redact_audit_row("task", row)
    assert cleaned["old_value"] is None and cleaned["new_value"] is None
    assert cleaned["context"] == {"actor_email": "a@example.com"}
    assert cleaned["reason"] == HIDDEN_TEXT
    assert row["old_value"] == {"title": "Call Mr Rao"}  # the stored row is untouched


def test_other_audit_rows_lose_only_the_typed_keys_however_deep():
    row = {
        "new_value": {"status": "OPEN", "items": [{"Remarks": "private", "count": 2}]},
        "context": {"note": "private", "request_id": "r1"},
    }
    cleaned = restricted_text.redact_audit_row("client", row)
    assert cleaned["new_value"] == {
        "status": "OPEN",
        "items": [{"Remarks": HIDDEN_TEXT, "count": 2}],
    }
    assert cleaned["context"] == {"note": HIDDEN_TEXT, "request_id": "r1"}


@pytest.mark.django_db
def test_the_reader_of_the_request_decides_and_a_job_has_no_reader(make_user):
    assert restricted_text.viewer_is_restricted() is False
    marketing = restrict(make_user(roles.ADMIN, email="text.reader@example.com"), "direct")
    request = SimpleNamespace(user=marketing)
    assert restricted_text.viewer_is_restricted({"request": request}) is True
    assert request._cfs_text_restricted is True
    assert restricted_text.viewer_is_restricted({"request": request}) is True
