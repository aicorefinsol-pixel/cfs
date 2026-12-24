"""Static safety checks of the deferred-check intake and Insurance work migrations: ordering,
forward steps that change no existing row, and reverses that refuse to lose history."""

import importlib

import pytest
from django.db import migrations
from django.db.migrations.loader import MigrationLoader

SCHEMA_ONLY = {
    ("crm", "0006_transaction_intake"),
    ("notifications", "0011_insurance_work_kinds"),
    ("insurance", "0014_crm_identity_work"),
    ("insurance", "0016_crm_link_reuse_and_access"),
    ("insurance", "0017_work_sweep_cursor"),
}
# Each app's single leaf after PR #10 was joined with the RM lifecycle / CFS ONE branch (Dec 2026):
# the merge migrations and the append-only corrections that came after the PR #10 leaves.
LEAVES = {
    "accounts": "0032_merge_20261215_0851",
    "clients": "0011_portfolio_review_summary",
    "crm": "0010_appointment_not_held_reschedule_chain",
    "insurance": "0019_insurance_type_set_health_general_life_other",
    "leads": "0012_remove_lead_insurance_type",
    "notifications": "0013_restore_insurance_work_kinds",
}
# The PR #10 migrations those leaves build on: each is still in the history of its app's leaf.
PR10_LEAVES = {
    "accounts": "0031_retire_boss_legacy_grants",
    "clients": "0009_client_intake",
    "crm": "0006_transaction_intake",
    "insurance": "0017_work_sweep_cursor",
    "leads": "0007_internal_entry_source",
    "notifications": "0011_insurance_work_kinds",
}


def _module(app, name):
    return importlib.import_module(f"apps.{app}.migrations.{name}")


@pytest.fixture(scope="module")
def graph():
    return MigrationLoader(None, ignore_no_migrations=True).graph


@pytest.mark.parametrize("app", sorted(LEAVES))
def test_each_app_has_the_expected_single_leaf(graph, app):
    assert [name for _, name in graph.leaf_nodes(app)] == [LEAVES[app]]
    assert (app, PR10_LEAVES[app]) in graph.forwards_plan((app, LEAVES[app]))


def test_the_insurance_work_chain_is_ordered(graph):
    plan = graph.forwards_plan(("insurance", "0017_work_sweep_cursor"))
    chain = [
        ("crm", "0005_rm_schedule"),
        ("insurance", "0013_insurance_client_call"),
        ("insurance", "0014_crm_identity_work"),
        ("insurance", "0015_crm_identity_work_backfill"),
        ("insurance", "0016_crm_link_reuse_and_access"),
        ("insurance", "0017_work_sweep_cursor"),
    ]
    positions = [plan.index(node) for node in chain]
    assert positions == sorted(positions)


@pytest.mark.parametrize("app, name", sorted(SCHEMA_ONLY))
def test_forward_runs_no_data_step(app, name):
    for operation in _module(app, name).Migration.operations:
        if isinstance(operation, migrations.RunPython):
            assert operation.code is migrations.RunPython.noop


def test_the_backfill_is_its_own_insert_only_step():
    module = _module("insurance", "0015_crm_identity_work_backfill")
    (operation,) = module.Migration.operations
    assert operation.code is module.create_pending_work
    assert operation.reverse_code is migrations.RunPython.noop


def test_the_cursor_step_only_adds_a_column_and_an_index():
    module = _module("insurance", "0017_work_sweep_cursor")
    assert [type(o) for o in module.Migration.operations] == [
        migrations.AddField,
        migrations.AddIndex,
        migrations.RunPython,
    ]
    assert module.Migration.operations[0].field.null
    assert module.Migration.operations[-1].code is migrations.RunPython.noop


@pytest.mark.parametrize(
    "app, name, guard",
    [
        ("crm", "0006_transaction_intake", "refuse_losing_intakes"),
        ("insurance", "0014_crm_identity_work", "refuse_losing_links"),
        ("insurance", "0016_crm_link_reuse_and_access", "refuse_losing_reuse"),
        ("insurance", "0017_work_sweep_cursor", "refuse_losing_links"),
    ],
)
def test_reverse_refuses_to_lose_history(app, name, guard):
    module = _module(app, name)
    last = module.Migration.operations[-1]
    assert last.reverse_code is getattr(module, guard)  # runs first when unapplying

    class _Rows:
        objects = None

        def __init__(self, n):
            self.objects = self
            self.n = n

        def filter(self, **kwargs):
            return self

        def count(self):
            return self.n

    class _Apps:
        def __init__(self, n):
            self.n = n

        def get_model(self, *args):
            return _Rows(self.n)

    with pytest.raises(RuntimeError):
        getattr(module, guard)(_Apps(1), None)
    getattr(module, guard)(_Apps(0), None)
