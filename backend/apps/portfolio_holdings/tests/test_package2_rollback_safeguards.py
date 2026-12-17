"""Data-based rollback safeguards of portfolio_holdings 0006, 0007 and 0008 (Package 2).

Each reverse refuses, changing nothing, when its protected data exists and is allowed when it does
not. None reads a setting or a feature flag; each is the LAST operation of its migration (so a
reversal runs it FIRST) and does nothing going forward. Called with the real app registry against
data created through the normal services."""

import importlib
import inspect

import pytest
from django.apps import apps as django_apps
from django.db import migrations

from apps.portfolio_holdings import services
from apps.portfolio_holdings.models import (
    HoldingPosition,
    HoldingsPosting,
    LedgerEntry,
    SipMandate,
    SipMandateMovement,
)
from apps.portfolio_holdings.tests.conftest import (
    YESTERDAY,
    add_evidence,
    add_mandate,
    move,
    new_snapshot,
    run,
    settle,
    submitted,
)

pytestmark = pytest.mark.django_db
M0006 = "apps.portfolio_holdings.migrations.0006_positions_ledger"
M0007 = "apps.portfolio_holdings.migrations.0007_sip_mandate_master"
M0008 = "apps.portfolio_holdings.migrations.0008_verified_zero_and_atomic_posting"


def replica(*statements):
    run("SET LOCAL session_replication_role = replica")
    for statement in statements:
        run(statement)
    run("SET LOCAL session_replication_role = origin")


def check(path):
    importlib.import_module(path).refuse_reverse_with_data(django_apps, None)


def verified_holdings(maker, verifier, client, product):
    snapshot, _, _ = submitted(maker, client, product)
    snapshot.refresh_from_db()
    move(snapshot, verifier, "VERIFIED", "Checked", verified_digest=snapshot.content_digest)
    settle()


def verified_sip(maker, verifier, client, product):
    snapshot = new_snapshot(maker, client)
    add_evidence(maker, mandate_line=add_mandate(snapshot, product, reference="UMRN-RB"))
    snapshot = move(snapshot, maker, "PENDING", "Submitted")
    settle()
    move(snapshot, verifier, "VERIFIED", "Checked", verified_digest=snapshot.content_digest)
    settle()


@pytest.mark.parametrize("path", [M0006, M0007, M0008])
def test_the_safeguard_is_the_last_operation_and_does_nothing_going_forward(path):
    module = importlib.import_module(path)
    last = module.Migration.operations[-1]
    assert isinstance(last, migrations.RunPython)
    assert last.code is migrations.RunPython.noop
    assert last.reverse_code is module.refuse_reverse_with_data


@pytest.mark.parametrize("path", [M0006, M0007, M0008])
def test_the_safeguard_never_reads_a_setting_or_a_feature_flag(path):
    source = inspect.getsource(importlib.import_module(path).refuse_reverse_with_data)
    for forbidden in ("settings", "flags", "baseline_enabled", "PORTFOLIO_", "env."):
        assert forbidden not in source, (path, forbidden)


@pytest.mark.parametrize("path", [M0006, M0007, M0008])
def test_reversal_is_allowed_when_nothing_is_posted(path, maker, pilot, product):
    submitted(maker, pilot, product)  # a PENDING baseline posts nothing
    check(path)


def test_0006_reversal_refuses_while_ledger_entries_exist_and_changes_nothing(
    maker, verifier, pilot, product
):
    verified_holdings(maker, verifier, pilot, product)
    before = (LedgerEntry.objects.count(), HoldingPosition.objects.count())
    with pytest.raises(RuntimeError, match="cannot be reversed") as caught:
        check(M0006)
    assert "ledger entry" in str(caught.value) and "Nothing was changed" in str(caught.value)
    assert before == (LedgerEntry.objects.count(), HoldingPosition.objects.count())
    assert before[0] > 0


def test_0007_reversal_refuses_while_sip_records_exist(maker, verifier, pilot, product):
    verified_sip(maker, verifier, pilot, product)
    assert SipMandate.objects.exists() and SipMandateMovement.objects.exists()
    with pytest.raises(RuntimeError, match="cannot be reversed") as caught:
        check(M0007)
    assert "SIP" in str(caught.value)


def test_0007_reversal_is_allowed_with_ledger_data_but_no_sip(maker, verifier, pilot, product):
    verified_holdings(maker, verifier, pilot, product)
    check(M0007)  # only SIP records protect 0007


def test_0008_reversal_refuses_while_postings_exist(maker, verifier, pilot, product):
    verified_holdings(maker, verifier, pilot, product)
    assert HoldingsPosting.objects.exists()
    with pytest.raises(RuntimeError, match="cannot be reversed") as caught:
        check(M0008)
    assert "posting" in str(caught.value)


def test_0008_reversal_refuses_a_no_holdings_declaration_even_before_verification(
    baseline_on, maker, pilot
):
    snapshot = services.create_draft(
        actor=maker, client_id=pilot.pk, source_as_of_date=YESTERDAY, reason="Opened"
    )
    services.declare_no_holdings(actor=maker, snapshot_id=snapshot.pk, reference="Nil statement")
    assert not HoldingsPosting.objects.exists()
    with pytest.raises(RuntimeError, match="no-holdings declaration"):
        check(M0008)


@pytest.mark.parametrize("path", [M0006, M0007, M0008])
def test_each_reverse_drops_exactly_the_functions_and_triggers_its_forward_creates(path):
    """Found by the real reversal on a scratch database: a reverse naming a stale signature
    fails."""
    import re

    module = importlib.import_module(path)
    forward = module.FORWARD if isinstance(module.FORWARD, str) else ""
    forward += getattr(module, "NEW_FUNCTIONS", "") + getattr(module, "NEW_TRIGGERS", "")
    created = re.findall(
        r"CREATE FUNCTION\s+(\w+)\(([^)]*)\)", getattr(module, "NEW_FUNCTIONS", forward)
    )
    dropped = re.findall(r"DROP FUNCTION\s+(\w+)\(([^)]*)\)", module.REVERSE)
    arity = lambda args: 0 if not args.strip() else len(args.split(","))  # noqa: E731
    assert {(n, arity(a)) for n, a in created if n != "portfolio_holdings_post_queue_run"} == {
        (n, arity(a)) for n, a in dropped
    }
    triggers = set(re.findall(r"CREATE (?:CONSTRAINT )?TRIGGER\s+(\w+)", forward))
    triggers -= {"portfolio_holdings_post_queue_run"}
    assert triggers == set(re.findall(r"DROP TRIGGER\s+(\w+)", module.REVERSE))


# --- Package 3 safeguards (portfolio_holdings 0009, portfolio_changes 0005 / 0006)
# ------------------------

M0009 = "apps.portfolio_holdings.migrations.0009_execution_ledger_entries"
C0005 = "apps.portfolio_changes.migrations.0005_product_change_models"
C0006 = "apps.portfolio_changes.migrations.0006_product_change_guards"


@pytest.mark.parametrize("path", [M0009, C0005, C0006])
def test_package_3_safeguards_are_last_noop_forward_and_flag_free(path):
    module = importlib.import_module(path)
    last = module.Migration.operations[-1]
    assert isinstance(last, migrations.RunPython)
    assert (
        last.code is migrations.RunPython.noop
        and last.reverse_code is module.refuse_reverse_with_data
    )
    source = inspect.getsource(module.refuse_reverse_with_data)
    for forbidden in ("settings", "flags", "baseline_enabled", "PORTFOLIO_", "env."):
        assert forbidden not in source, (path, forbidden)


def test_0009_reversal_is_allowed_without_executions_and_refuses_with_a_manual_position(
    maker, verifier, pilot, product, category
):
    verified_holdings(maker, verifier, pilot, product)
    check(M0009)  # a baseline-only ledger can be reversed
    from apps.portfolio_holdings.models import HoldingPosition

    replica(
        "INSERT INTO portfolio_holdings_position (client_id, product_id, manual_product_name, "
        "manual_product_key, identifier_kind, identifier_value, identifier_key, asset_class, "
        f"first_snapshot_id, created_at) VALUES ({pilot.pk}, NULL, 'Typed Fund', 'typed fund', "
        f"'FOLIO', "
        "'F-9', 'F-9', 'INVESTMENT', 1, now())"
    )
    assert HoldingPosition.objects.filter(product__isnull=True).count() == 1
    with pytest.raises(RuntimeError, match="cannot be reversed"):
        check(M0009)


def test_c0005_and_c0006_reversal_refuse_while_a_product_change_record_exists(
    changes_on_for_rollback, rm_client, category
):
    from apps.clients import portfolio as cp
    from apps.portfolio_changes import product_changes
    from apps.portfolio_changes.tests.p3_fixtures import section

    check(C0005)
    check(C0006)
    review = cp.create_review(
        actor=rm_client.assigned_rm.user, client_id=rm_client.pk, review_date=cp.date.today()
    )
    draft = review.revisions.get()
    product_changes.save_draft(
        actor=rm_client.assigned_rm.user,
        review_id=review.pk,
        revision_version=draft.version,
        sections=[section("SIP_MONTHLY", manual_product_name="A Fund", category_id=category.pk)],
    )
    for path in (C0005, C0006):
        with pytest.raises(RuntimeError, match="cannot be reversed") as caught:
            check(path)
        assert "ProductChangeLine" in str(caught.value) and "Nothing was changed" in str(
            caught.value
        )


@pytest.fixture
def changes_on_for_rollback(settings):
    settings.PORTFOLIO_BASELINE_ENABLED = True
    settings.PORTFOLIO_CHANGES_ENABLED = True
