"""manage_insurance_options: argument validation and the safe-by-default (read-only) behaviour."""

from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.audit.models import AuditLog
from apps.insurance.models import InsuranceOption, OptionKind

pytestmark = pytest.mark.django_db


def _run(*args):
    out = StringIO()
    call_command("manage_insurance_options", *args, stdout=out)
    return out.getvalue()


@pytest.mark.parametrize("label", ["   ", "X" * 101])
def test_a_label_must_be_between_one_and_one_hundred_characters(label):
    before = InsuranceOption.objects.count()
    with pytest.raises(CommandError, match="1-100 characters"):
        _run("--kind", "type", "--add", label, "--code", "SOMETHING", "--apply")
    assert InsuranceOption.objects.count() == before


def test_a_negative_sort_order_is_refused_before_anything_is_written():
    before = InsuranceOption.objects.count()
    with pytest.raises(CommandError, match="0 or more"):
        _run("--kind", "type", "--add", "Travel", "--sort-order", "-1", "--apply")
    assert InsuranceOption.objects.count() == before
    assert not AuditLog.objects.filter(action="insurance.option_added").exists()


def test_a_code_must_start_with_a_letter_and_an_existing_code_is_refused():
    with pytest.raises(CommandError, match="Give --code"):
        _run("--kind", "type", "--add", "123 Plan")
    with pytest.raises(CommandError, match="capital letters"):
        _run("--kind", "type", "--add", "Travel", "--code", "9bad")
    with pytest.raises(CommandError, match="already exists"):
        _run("--kind", "type", "--add", "Other again", "--code", "other")


def test_adding_is_a_preview_until_apply_and_is_audited_as_a_system_action():
    preview = _run("--kind", "source", "--add", "Walk-in", "--sort-order", "5")
    assert "Would add" in preview and "Re-run with --apply" in preview
    assert not InsuranceOption.objects.filter(kind=OptionKind.SOURCE_CATEGORY, code="WALK_IN")
    applied = _run("--kind", "source", "--add", "Walk-in", "--sort-order", "5", "--apply")
    assert "Added" in applied
    option = InsuranceOption.objects.get(kind=OptionKind.SOURCE_CATEGORY, code="WALK_IN")
    assert option.label == "Walk-in" and option.sort_order == 5 and option.is_active
    audit = AuditLog.objects.get(action="insurance.option_added", entity_id=str(option.pk))
    assert audit.actor_user is None


def test_deactivate_and_reactivate_preview_apply_and_report_no_change():
    extra = InsuranceOption.objects.create(
        kind=OptionKind.SOURCE_CATEGORY, code="EVENT", label="Event", sort_order=50
    )
    preview = _run("--kind", "source", "--deactivate", "event")
    assert "Would deactivate" in preview
    extra.refresh_from_db()
    assert extra.is_active is True
    assert "Deactivated" in _run("--kind", "source", "--deactivate", "EVENT", "--apply")
    extra.refresh_from_db()
    assert extra.is_active is False
    assert "already inactive" in _run("--kind", "source", "--deactivate", "EVENT", "--apply")
    assert "Would reactivate" in _run("--kind", "source", "--reactivate", "EVENT")
    assert "Reactivated" in _run("--kind", "source", "--reactivate", "EVENT", "--apply")
    extra.refresh_from_db()
    assert extra.is_active is True
    assert "already active" in _run("--kind", "source", "--reactivate", "EVENT")


def test_the_last_active_option_of_a_kind_cannot_be_deactivated():
    InsuranceOption.objects.filter(kind=OptionKind.SOURCE_CATEGORY).exclude(code="OTHER").update(
        is_active=False
    )
    with pytest.raises(CommandError, match="last active"):
        _run("--kind", "source", "--deactivate", "OTHER", "--apply")
    assert InsuranceOption.objects.get(kind=OptionKind.SOURCE_CATEGORY, code="OTHER").is_active


def test_a_missing_option_or_missing_arguments_are_reported():
    with pytest.raises(CommandError, match="does not exist"):
        _run("--kind", "type", "--deactivate", "NOPE", "--apply")
    with pytest.raises(CommandError, match="Give --kind"):
        _run("--deactivate", "OTHER")
    with pytest.raises(CommandError, match="Give --add"):
        _run("--kind", "type")


def test_list_shows_every_option_with_its_state():
    InsuranceOption.objects.create(
        kind=OptionKind.INSURANCE_TYPE,
        code="ZZ_PLAN",
        label="Zz plan",
        sort_order=999,
        requires_details=True,
        is_active=False,
    )
    text = _run("--list")
    assert "ZZ_PLAN" in text and "inactive, needs details" in text
    assert "OTHER" in text and "(active" in text
