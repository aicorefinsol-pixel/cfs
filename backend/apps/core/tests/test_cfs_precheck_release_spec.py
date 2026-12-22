"""cfs_precheck: the Package 0 / Release A / Release B required-protection spec (no database).

Everything here runs without a database: the expectations are compared with the migration modules
and the models themselves (so the spec cannot drift from what the migrations really create), and
the pure checker is driven with hand-built schema catalogs."""

import importlib
import re
from io import StringIO
from types import SimpleNamespace

import pytest
from django.apps import apps as django_apps
from django.db.migrations.loader import MigrationLoader

from apps.accounts import roles
from apps.core.management.commands import cfs_precheck as pc

M0014 = ("performance", "0014_plan_params_digest_columns")
M0015 = ("performance", "0015_record_kpi_business_decision_permission")
M0016 = ("performance", "0016_plan_config_trigger_guards")
M0017 = ("performance", "0017_target_override_end_requests")
M0018 = ("performance", "0018_target_override_end_request_guards")
C0008 = ("clients", "0008_one_terminal_decision_per_review")
NEW_SIX = [M0014, M0015, M0016, M0017, M0018, C0008]
LV1 = ("leave", "0001_initial")
LV2 = ("leave", "0002_seed_leave_types")
LV3 = ("leave", "0003_integrity_guards")
LEAVE3 = [LV1, LV2, LV3]
LV4 = ("leave", "0004_lwp_carry_forward_guard")
LEAVE4 = [*LEAVE3, LV4]
LV5 = ("leave", "0005_employee_entitlements")
LEAVE5 = [*LEAVE4, LV5]
LV6 = ("leave", "0006_leave_ledger")
LEAVE6 = [*LEAVE5, LV6]
LV7 = ("leave", "0007_leave_requests")
NF9 = ("notifications", "0009_leave_requests")
LEAVE7 = [*LEAVE6, LV7]
# Portfolio redesign phase 1 (Nov 2026): REQUIRED like Leave (flags OFF or not)
PF1 = ("portfolio_changes", "0001_initial")
PF2 = ("portfolio_changes", "0002_integrity_triggers")
PF3 = ("verification", "0003_portfolio_category")
PF4 = ("accounts", "0021_manage_products_permission")
PORTFOLIO4 = [PF1, PF2, PF3, PF4]
# Portfolio holdings baseline, Phase 2A (Nov 2026): REQUIRED too
PH1 = ("portfolio_holdings", "0001_initial")
PH2 = ("portfolio_holdings", "0002_integrity_triggers")
PH3 = ("accounts", "0022_portfolio_holdings_permissions")
PHOLD3 = [PH1, PH2, PH3]
# the completion batch (Nov 2026): REQUIRED too, in the frozen graph order
PF5 = ("portfolio_changes", "0003_product_admin_only_guard")
PF6 = ("portfolio_changes", "0004_product_category_active_guard")
PH4 = ("portfolio_holdings", "0003_baseline_without_pilot_requirement")
PH5 = ("portfolio_holdings", "0004_snapshot_digest_versioning")
PH6 = ("portfolio_holdings", "0005_authorship_independence_mandate_ownership")
COMPLETION5 = [PF5, PF6, PH4, PH5, PH6]
# Package 2 (Nov 2026): product-level holdings, the SIP master, atomic posting - REQUIRED too
PH7 = ("portfolio_holdings", "0006_positions_ledger")
PH8 = ("portfolio_holdings", "0007_sip_mandate_master")
PH9 = ("portfolio_holdings", "0008_verified_zero_and_atomic_posting")
PACKAGE2 = [PH7, PH8, PH9]
# Package 3 (Nov 2026)
PH10 = ("portfolio_holdings", "0009_execution_ledger_entries")
PC5 = ("portfolio_changes", "0005_product_change_models")
PC6 = ("portfolio_changes", "0006_product_change_guards")
PH11 = ("portfolio_holdings", "0010_loan_sanctioned_value_kind")
PC7 = ("portfolio_changes", "0007_sip_and_sanction_posting")
PC8 = ("portfolio_changes", "0008_redemption_and_sip_stop_actions")
PC9 = ("portfolio_changes", "0009_rebaseline_safeguard")
PC10 = ("portfolio_changes", "0010_cancellation_retry_and_positive_amounts")
PC11 = ("portfolio_changes", "0011_task_escalation_no_eligible_executor")
PACKAGE3 = [PH10, PC5, PC6, PH11, PC7, PC8, PC9, PC10, PC11]
# Package 4 (Nov 2026): the quarterly Portfolio Review Completion
PR1 = ("portfolio_review_kra", "0001_quarterly_review_completion")
PR2 = ("portfolio_review_kra", "0002_result_percentage_integrity")
PR3 = ("portfolio_review_kra", "0003_evidence_resolution")
PACKAGE4 = [PR1, PR2, PR3]
# Integration release (Nov 2026): insurance, the roles, the notification kinds, Daily Progress
INTEGRATION16 = [
    *[
        ("insurance", name)
        for name in (
            "0001_initial",
            "0002_seed_other_options",
            "0003_integrity_triggers",
            "0004_add_insurance_contact",
            "0005_insurancefollowup",
            "0006_insurancesecurityapproval",
            "0007_insuranceclient_insuranceclientevent_and_more",
            "0008_client_policy_guards",
            "0009_business_receipt_and_type_details",
            "0010_seed_life_motor_fire_types",
            "0011_client_event_append_only_guard",
            "0012_renewal_cases",
            "0013_insurance_client_call",
        )
    ],
    ("accounts", "0023_insurance_and_loan_roles"),
    ("notifications", "0010_insurance_renewal_kinds"),
    ("performance", "0019_daily_progress"),
]
# Insurance Manager role-grant maker-checker (accounts 0024): REQUIRED, registered last
ROLE_GRANT = ("accounts", "0024_role_grant_requests")
# CFS ONE (Dec 2026): conversion log, separate renewal date, Insurance KPI matrix draft plan
CFS_ONE3 = [
    ("insurance", "0014_prospect_conversion_and_renewal_date"),
    ("insurance", "0015_term_renewal_due"),
    ("insurance", "0016_seed_kpi_matrix_plan"),
]
# The merge that joins the Insurance work chain and CFS ONE: the insurance leaf, REQUIRED, last
INS_MERGE = ("insurance", "0018_merge_20261215_0851")
INS_NO_WORK = ("insurance", "0019_insurance_type_set_health_general_life_other")  # 19 Dec 2026
# RM Add Client, CRM deferred-check intake and Insurance work: REQUIRED, registered after 0024
CI_SOURCE = ("leads", "0007_internal_entry_source")
CI_INTAKE = ("clients", "0009_client_intake")
CI_GRANT = ("accounts", "0025_rm_add_client_permission")
CRM_INTAKE = ("crm", "0006_transaction_intake")
IW_NOTICE = ("notifications", "0011_insurance_work_kinds")
IW_SCHEMA = ("insurance", "0014_crm_identity_work")
IW_BACKFILL = ("insurance", "0015_crm_identity_work_backfill")
IW_REUSE = ("insurance", "0016_crm_link_reuse_and_access")
IW_CURSOR = ("insurance", "0017_work_sweep_cursor")
# Role governance (permission wording in performance, the HR / Admin grants, then the Boss group
# emptied): REQUIRED, registered last, in dependency order
RG_PERF = ("performance", "0020_hr_permission_descriptions")
RG_GRANTS = ("accounts", "0030_role_governance_reconciliation")
RG_BOSS = ("accounts", "0031_retire_boss_legacy_grants")
ROLE_GOV3 = [RG_PERF, RG_GRANTS, RG_BOSS]
INTAKE_WORK9 = [
    CI_SOURCE,
    CI_INTAKE,
    CI_GRANT,
    CRM_INTAKE,
    IW_NOTICE,
    IW_SCHEMA,
    IW_BACKFILL,
    IW_REUSE,
    IW_CURSOR,
]
M0013 = ("performance", "0013_target_override_guard_hardening")
C0006 = ("clients", "0006_portfolio_review_workflow")
# required six + 0013 and clients 0006 (their triggers are checked once applied) + leave and the
# notification link + the four Portfolio phase 1 migrations
ALL_REQUIRED = [
    M0013,
    *NEW_SIX[:5],
    C0006,
    C0008,
    *LEAVE7,
    NF9,
    *PORTFOLIO4,
    *PHOLD3,
    *COMPLETION5,
    *PACKAGE2,
    *PACKAGE3,
    *PACKAGE4,
    *INTEGRATION16,
    ROLE_GRANT,
    *INTAKE_WORK9,
    *ROLE_GOV3,
    *CFS_ONE3,
    INS_MERGE,
    INS_NO_WORK,
]

# The real PostgreSQL index definitions (pg_indexes.indexdef) of the two partial unique indexes.
ONE_OPEN_DEF = (
    "CREATE UNIQUE INDEX pholdings_snapshot_one_open ON public.portfolio_holdings_snapshot "
    "USING btree (client_id) WHERE ((status)::text = ANY ((ARRAY['DRAFT'::character varying, "
    "'PENDING'::character varying])::text[]))"
)
PACKAGE3_INDEX_DEFS = {
    "pholdings_position_manual_uniq": (
        "portfolio_holdings_position",
        "CREATE UNIQUE INDEX pholdings_position_manual_uniq ON public.portfolio_holdings_position "
        "USING btree (client_id, manual_product_key, identifier_kind, identifier_key) "
        "WHERE (product_id IS NULL)",
    ),
    "pholdings_ledger_one_per_task_position": (
        "portfolio_holdings_ledger_entry",
        "CREATE UNIQUE INDEX pholdings_ledger_one_per_task_position ON "
        "public.portfolio_holdings_ledger_entry USING btree (source_task_id, position_id) "
        "WHERE (source_task_id IS NOT NULL)",
    ),
    "pchanges_line_one_per_position": (
        "portfolio_changes_line",
        "CREATE UNIQUE INDEX pchanges_line_one_per_position ON public.portfolio_changes_line "
        "USING btree (revision_id, existing_position_id) WHERE (existing_position_id IS NOT NULL)",
    ),
    "pchanges_escalation_one_open": (
        "portfolio_changes_escalation",
        "CREATE UNIQUE INDEX pchanges_escalation_one_open ON public.portfolio_changes_escalation "
        "USING btree (exec_review_id) WHERE ((status)::text = 'OPEN'::text)",
    ),
    "pchanges_escalation_one_open_task": (
        "portfolio_changes_escalation",
        "CREATE UNIQUE INDEX pchanges_escalation_one_open_task ON "
        "public.portfolio_changes_escalation "
        "USING btree (task_id) WHERE ((status)::text = 'OPEN'::text)",
    ),
    "pchanges_task_one_live_retry": (
        "portfolio_changes_task",
        "CREATE UNIQUE INDEX pchanges_task_one_live_retry ON public.portfolio_changes_task "
        "USING btree (retry_of_id) WHERE (retry_of_id IS NOT NULL)",
    ),
    "pchanges_cancel_one_pending": (
        "portfolio_changes_cancellation",
        "CREATE UNIQUE INDEX pchanges_cancel_one_pending ON public.portfolio_changes_cancellation "
        "USING btree (task_id) WHERE ((status)::text = 'PENDING'::text)",
    ),
}
LEDGER_OPENING_DEF = (
    "CREATE UNIQUE INDEX pholdings_ledger_one_opening_per_position ON "
    "public.portfolio_holdings_ledger_entry USING btree (snapshot_id, position_id) "
    "WHERE ((entry_type)::text = 'OPENING'::text)"
)
ONE_VERIFIED_DEF = (
    "CREATE UNIQUE INDEX pholdings_snapshot_one_verified ON public.portfolio_holdings_snapshot "
    "USING btree (client_id) WHERE ((status)::text = 'VERIFIED'::text)"
)
ONE_ORIGINAL_DEF = (
    "CREATE UNIQUE INDEX leave_wdsnap_one_original ON public.leave_working_day_snapshot "
    "USING btree (employee_id, period_start, period_end, metric_code) "
    "WHERE (supersedes_id IS NULL)"
)
SUPERSEDED_ONCE_DEF = (
    "CREATE UNIQUE INDEX leave_wdsnap_superseded_once ON public.leave_working_day_snapshot "
    "USING btree (supersedes_id) WHERE (supersedes_id IS NOT NULL)"
)
PENDING_DEF = (
    "CREATE UNIQUE INDEX performance_override_end_one_pending ON "
    "public.performance_target_override_end_request USING btree (override_id) "
    "WHERE ((status)::text = 'PROPOSED'::text)"
)
PORTFOLIO_EVENT_DEF = (
    "CREATE UNIQUE INDEX portfolio_product_event_version_uniq ON "
    "public.portfolio_changes_product_event USING btree (product_id, version)"
)
RECEIPT_DEF = (
    "CREATE UNIQUE INDEX ins_receipt_source_txn_uniq ON public.insurance_business_receipt "
    "USING btree (source_transaction_id) WHERE (source_transaction_id IS NOT NULL)"
)
ROLE_GRANT_DEF = (  # accounts 0024: one open (PENDING or APPROVED) request per target and role
    "CREATE UNIQUE INDEX acc_rgr_one_open_per_target_role ON public.accounts_role_grant_request "
    "USING btree (target_user_id, requested_role) WHERE ((status)::text = ANY "
    "((ARRAY['PENDING'::character varying, 'APPROVED'::character varying])::text[]))"
)
IW_LINK_INDEX_DEFS = {  # insurance 0014: one ACTIVE link per transaction and per work item
    name: (
        "insurance_crm_link",
        f"CREATE UNIQUE INDEX {name} ON public.insurance_crm_link USING btree ({column}) "
        "WHERE ((status)::text = 'ACTIVE'::text)",
    )
    for name, column in (
        ("ins_crmlink_one_active_txn", "business_transaction_id"),
        ("ins_crmlink_one_active_work", "work_item_id"),
    )
}
TERMINAL_DEF = (
    "CREATE UNIQUE INDEX clients_decision_one_terminal_per_review ON "
    "public.clients_portfolio_review_decision USING btree (review_id) "
    "WHERE ((action)::text = ANY ((ARRAY['APPROVE'::character varying, "
    "'REJECT'::character varying])::text[]))"
)


def migration(key):
    return importlib.import_module(f"apps.{key[0]}.migrations.{key[1]}")


def _function_sources():
    """Marker text for the marker functions (the older check), then - for every function with a
    definition history - the exact body the latest migration installs (the D-13 check)."""
    sources = {
        name: " ".join(markers)
        for group in pc.REQUIRED_FUNCTION_MARKERS.values()
        for name, markers in group.items()
    }
    for function in pc.FUNCTION_HISTORY:
        sources[function] = pc.expected_function_definition(function, ALL_APPLIED)[1]
    return sources


def full_catalog():
    """A schema that has everything the spec requires, built from the spec itself."""
    triggers = {}
    for mapping in pc.REQUIRED_TRIGGERS.values():
        for trigger, (table, function, tgtype) in mapping.items():
            triggers[(table, trigger)] = ("O", function, tgtype)
    return {
        "tables": {t for tables in pc.REQUIRED_TABLES.values() for t in tables},
        "columns": {c for columns in pc.REQUIRED_COLUMNS.values() for c in columns},
        "permissions": {p for perms in pc.REQUIRED_PERMISSIONS.values() for p in perms},
        "functions": {f for fns in pc.REQUIRED_FUNCTIONS.values() for f in fns},
        "triggers": triggers,
        "indexes": {
            "performance_override_end_one_pending": (
                "performance_target_override_end_request",
                PENDING_DEF,
            ),
            "clients_decision_one_terminal_per_review": (
                "clients_portfolio_review_decision",
                TERMINAL_DEF,
            ),
            "leave_wdsnap_one_original": ("leave_working_day_snapshot", ONE_ORIGINAL_DEF),
            "leave_wdsnap_superseded_once": ("leave_working_day_snapshot", SUPERSEDED_ONCE_DEF),
            "leave_ent_one_draft": ("leave_entitlement", ENT_DRAFT_DEF),
            "leave_ent_one_verified_entry": ("leave_entitlement", ENT_VERIFIED_DEF),
            "leave_ent_successor_once": ("leave_entitlement", ENT_SUCCESSOR_DEF),
            "leave_led_one_credit": ("leave_ledger_entry", LEDGER_CREDIT_DEF),
            "leave_led_one_reversal": ("leave_ledger_entry", LEDGER_REVERSAL_DEF),
            "leave_esc_one_open": ("leave_escalation", ESC_OPEN_DEF),
            "leave_reqevt_key_uniq": ("leave_request_event", EVENT_KEY_DEF),
            "portfolio_product_event_version_uniq": (
                "portfolio_changes_product_event",
                PORTFOLIO_EVENT_DEF,
            ),
            "pholdings_snapshot_one_open": ("portfolio_holdings_snapshot", ONE_OPEN_DEF),
            "pholdings_ledger_one_opening_per_position": (
                "portfolio_holdings_ledger_entry",
                LEDGER_OPENING_DEF,
            ),
            "ins_receipt_source_txn_uniq": ("insurance_business_receipt", RECEIPT_DEF),
            "acc_rgr_one_open_per_target_role": ("accounts_role_grant_request", ROLE_GRANT_DEF),
            **PACKAGE3_INDEX_DEFS,
            **IW_LINK_INDEX_DEFS,
        },
        "constraints": {c for cons in pc.REQUIRED_CONSTRAINTS.values() for c in cons},
        "leave_types": set(pc.REQUIRED_SEED_LEAVE_TYPES),
        "function_sources": _function_sources(),
    }


ALL_APPLIED = frozenset(ALL_REQUIRED)


def problems(applied=ALL_APPLIED, **changes):
    catalog = full_catalog()
    catalog.update(changes)
    return pc.check_required_protections(set(applied), catalog)


# --- migrations ---


def test_all_new_migrations_are_required_listed_and_labelled():
    assert set(pc.REQUIRED_MIGRATIONS) == (
        set(NEW_SIX)
        | set(LEAVE7)
        | {NF9}
        | set(PORTFOLIO4)
        | set(PHOLD3)
        | set(COMPLETION5)
        | set(PACKAGE2)
        | set(PACKAGE3)
        | set(PACKAGE4)
        | set(INTEGRATION16)
        | {ROLE_GRANT}
        | set(INTAKE_WORK9)
        | set(ROLE_GOV3)
        | set(CFS_ONE3)
        | {INS_MERGE, INS_NO_WORK}
    )
    assert (
        len(pc.REQUIRED_MIGRATIONS)
        == len(set(pc.REQUIRED_MIGRATIONS))
        == 6 + 7 + 1 + 4 + 3 + 5 + 3 + 9 + 3 + 16 + 1 + 9 + 3 + 3 + 1 + 1
    )
    assert set(pc.CHECKED_WHEN_APPLIED) == set(ALL_REQUIRED)
    # appended in release order (Package 0 / A / B, then Leave); nothing removed before them
    # the four Portfolio phase 1 migrations come last; they are REQUIRED like Leave: a database
    # without any of them is NOT READY even while both Portfolio flags are OFF
    # integration release, then 0024, then intake and Insurance work in dependency order
    # ... then the three role-governance migrations (performance 0020, accounts 0030, 0031), then
    # CFS ONE (insurance 0014-0016 of the conversion branch), then the insurance merge 0018
    assert pc.NEW_MIGRATIONS[-34:] == [
        *INTEGRATION16,
        ROLE_GRANT,
        *INTAKE_WORK9,
        *ROLE_GOV3,
        *CFS_ONE3,
        INS_MERGE,
        INS_NO_WORK,
    ]
    assert {pc.ROUND_OF[k] for k in ROLE_GOV3} == {"Role governance"}
    released = pc.NEW_MIGRATIONS[:-34]  # the earlier releases keep their order, as before
    assert {pc.ROUND_OF[k] for k in (CI_SOURCE, CI_INTAKE, CI_GRANT)} == {"RM Add Client"}
    assert pc.ROUND_OF[CRM_INTAKE] == "CRM deferred-check intake"
    assert {pc.ROUND_OF[k] for k in INTAKE_WORK9[4:]} == {"Insurance work"}
    assert released[-3:] == PACKAGE4  # Package 4, last of them
    assert {pc.ROUND_OF[k] for k in PACKAGE4} == {"Portfolio package 4"}
    assert released[-12:-3] == PACKAGE3  # Package 3, in graph order
    assert {pc.ROUND_OF[k] for k in PACKAGE3} == {"Portfolio package 3"}
    assert released[-15:-12] == PACKAGE2  # Package 2
    assert released[-20:-15] == COMPLETION5  # the completion batch, in graph order
    assert released[-23:-20] == PHOLD3  # Portfolio holdings baseline 2A
    assert released[-27:-23] == PORTFOLIO4
    assert released[-41:-27] == [*NEW_SIX, *LEAVE7, NF9]
    assert {pc.ROUND_OF[k] for k in PACKAGE2} == {"Portfolio package 2"}
    assert {pc.ROUND_OF[k] for k in (PF5, PF6)} == {"Portfolio phase 1"}
    assert {pc.ROUND_OF[k] for k in (PH4, PH5, PH6)} == {"Portfolio holdings 2A"}
    assert {pc.ROUND_OF[k] for k in PHOLD3} == {"Portfolio holdings 2A"}
    assert PORTFOLIO4 == [k for k in pc.REQUIRED_MIGRATIONS if k in PORTFOLIO4]  # same order
    assert set(PORTFOLIO4) <= set(pc.REQUIRED_MIGRATIONS)
    assert {pc.ROUND_OF[k] for k in PORTFOLIO4} == {"Portfolio phase 1"}
    assert {pc.ROUND_OF[k] for k in LEAVE4} == {"Leave Phase 1"}
    labels = {key: pc.ROUND_OF[key] for key in NEW_SIX}
    assert labels == {
        M0014: "Package 0",
        M0015: "Package 0",
        M0016: "Package 0",
        M0017: "Release A",
        M0018: "Release A",
        C0008: "Release B",
    }


def test_the_earlier_required_migrations_are_all_still_there():
    for key in [
        ("accounts", "0014_boss_mis_roles_and_grants"),
        ("performance", "0013_target_override_guard_hardening"),
        ("clients", "0007_admin_only_portfolio_review"),
        ("accounts", "0020_admin_only_portfolio_review"),
        ("redemptions", "0004_portfolio_update_obligation"),
        ("notifications", "0008_redemption_kind"),
    ]:
        assert key in pc.NEW_MIGRATIONS, key
    assert pc.NEW_MIGRATIONS.index(
        ("notifications", "0008_redemption_kind")
    ) < pc.NEW_MIGRATIONS.index(M0014)


def test_the_new_migrations_exist_in_the_code_in_dependency_order():
    loader = MigrationLoader(None, load=False)
    loader.load_disk()
    for key in NEW_SIX:
        assert key in loader.disk_migrations, key
    deps = {key: set(loader.disk_migrations[key].dependencies) for key in NEW_SIX}
    assert M0014 in deps[M0015] and M0015 in deps[M0016]
    assert M0016 in deps[M0017] or M0016 in deps[M0018]
    assert (
        M0017 in deps[M0018] or ("performance", "0017_target_override_end_requests") in deps[M0018]
    )
    assert ("clients", "0007_admin_only_portfolio_review") in deps[C0008]


# --- the spec equals what the migrations create ---


def _models_by_table():
    return {m._meta.db_table: m for m in django_apps.get_models()}


def test_required_columns_are_real_model_columns_of_their_migrations():
    models = _models_by_table()
    for key, pairs in pc.REQUIRED_COLUMNS.items():
        assert key in (
            M0014,
            M0017,
            LV1,
            LV7,
            NF9,
            PH5,
            PH10,
            PC8,
            PC9,
            PC10,
            PC11,
            *INTEGRATION16,
            ROLE_GRANT,
            IW_REUSE,
            IW_CURSOR,
        )
        for table, column in pairs:
            columns = {f.column for f in models[table]._meta.concrete_fields}
            assert column in columns, (table, column)


TRIGGER_SQL = re.compile(
    r"CREATE (?:CONSTRAINT )?TRIGGER\s+(\w+)\s+(BEFORE|AFTER)\s+([A-Z ]+?)\s+ON\s+(\w+)\s+"
    r"(?:DEFERRABLE INITIALLY DEFERRED\s+)?FOR EACH\s+(ROW|STATEMENT)\s+"
    r"EXECUTE FUNCTION\s+(\w+)\(\)",
    re.S,
)
EVENT_BITS = {"INSERT": 4, "DELETE": 8, "UPDATE": 16, "TRUNCATE": 32}


def created_triggers(key):
    """{trigger: (table, function, tgtype)} parsed from the migration's FORWARD SQL (pg_trigger
    .tgtype: ROW=1, BEFORE=2, INSERT=4, DELETE=8, UPDATE=16, TRUNCATE=32)."""
    m = migration(key)
    source = {
        M0013: lambda: m.FORWARD,
        M0016: lambda: "\n".join(m.FORWARD_STATEMENTS),
        M0018: lambda: "\n".join(m.FORWARD_STATEMENTS),
        C0006: lambda: m.REVISION_GUARD,
        LV3: lambda: "\n".join(m.FORWARD_STATEMENTS),
        LV5: lambda: "\n".join(m.FORWARD_STATEMENTS),
        LV6: lambda: "\n".join(m.FORWARD_STATEMENTS),
        LV7: lambda: "\n".join(m.REQUEST_FORWARD),
        PF2: lambda: m.FORWARD,
        PH2: lambda: m.FORWARD + "\n" + m.TRUNCATE_FORWARD,
        PF6: lambda: m.FORWARD,
        PH6: lambda: m.NEW_TRIGGERS,
        PH7: lambda: m.FORWARD,
        PH8: lambda: m.FORWARD,
        PH9: lambda: m.NEW_TRIGGERS,
        PC6: lambda: m.FORWARD,
        PC10: lambda: "\n".join(m.STATEMENTS),
        PR1: lambda: "\n".join(m.STATEMENTS),
        PR3: lambda: "\n".join(m.STATEMENTS),
        CI_INTAKE: lambda: "\n".join((m.TABLE_GUARDS, m.CAPTURE, m.CHECK)),
        CRM_INTAKE: lambda: m.GUARDS,
        IW_SCHEMA: lambda: m.GUARDS,
    }[key]()
    found = {}
    for name, timing, events, table, level, function in TRIGGER_SQL.findall(source):
        tgtype = (
            (2 if timing == "BEFORE" else 0)
            + (1 if level == "ROW" else 0)
            + sum(EVENT_BITS[e] for e in events.split(" OR "))
        )
        found[name] = (table, function, tgtype)
    return found


@pytest.mark.parametrize(
    "key",
    [
        M0013,
        M0016,
        M0018,
        C0006,
        LV3,
        LV5,
        LV6,
        LV7,
        PF2,
        PH2,
        PF6,
        PH6,
        PH7,
        PH8,
        PH9,
        PC6,
        PC10,
        PR1,
        PR3,
        CI_INTAKE,
        CRM_INTAKE,
        IW_SCHEMA,
    ],
    ids=lambda k: f"{k[0]}.{k[1][:4]}",
)
def test_the_trigger_spec_equals_the_triggers_the_migration_creates(key):
    created = created_triggers(key)
    assert created, key
    assert pc.REQUIRED_TRIGGERS[key] == created


def test_every_required_trigger_group_belongs_to_a_required_migration():
    assert set(pc.REQUIRED_TRIGGERS) <= set(pc.CHECKED_WHEN_APPLIED)
    names = [n for group in pc.REQUIRED_TRIGGERS.values() for n in group]
    # 0013 + 0016 + 0018 + clients 0006 + leave 0003 + leave 0005 + leave 0006
    # (guard + TRUNCATE guard) + leave 0007 (two guards, the event log, four TRUNCATE guards)
    # + portfolio 0002 (product guard, event writer, event guard, two TRUNCATE guards)
    assert (
        len(names)
        == len(set(names))
        # + RM Add Client (clients 0009) + CRM intake (crm 0006) + insurance 0014 (Insurance work)
        # + insurance 0014 of CFS ONE (source guard, conversion log)
        == 2
        + 8
        + 3
        + 6
        + 10
        + 2
        + 2
        + 7
        + 5
        + 18
        + 1
        + 7
        + 12
        + 14
        + 2
        + 7
        + 2
        + 11
        + 2
        + 13
        + 2
        + 3
        + 2
    )


def test_the_function_spec_covers_every_trigger_function():
    for key, group in pc.REQUIRED_TRIGGERS.items():
        functions = set(pc.REQUIRED_FUNCTIONS.get(key, ()))
        assert {fn for _, fn, _ in group.values()} <= functions | {
            fn for g in pc.REQUIRED_FUNCTIONS.values() for fn in g
        }


def test_package_0_functions_equal_migration_0016():
    m = migration(M0016)
    assert set(pc.REQUIRED_FUNCTIONS[M0016]) == {
        m.FN_LOCKED,
        m.FN_VERSION,
        m.FN_CHILD,
        m.FN_TRUNCATE,
    }


def test_release_a_spec_equals_migration_0017_and_0018():
    migration(M0017)  # imported to prove it loads
    request = django_apps.get_model("performance", "TargetOverrideEndRequest")._meta
    assert pc.REQUIRED_TABLES[M0017] == (request.db_table,)
    constraint = {c.name: c for c in request.constraints}["performance_override_end_one_pending"]
    index_table, index_columns, statuses = pc.REQUIRED_INDEXES[constraint.name][1:]
    assert index_table == request.db_table
    assert (
        index_columns
        == "(" + ", ".join(request.get_field(f).column for f in constraint.fields) + ")"
    )
    assert statuses == frozenset({"PROPOSED"})
    forward = "\n".join(s for s in migration(M0018).FORWARD_STATEMENTS)
    for function in pc.REQUIRED_FUNCTIONS[M0018]:
        assert f"FUNCTION {function}()" in forward, function


def test_release_b_spec_equals_migration_0008_and_the_decision_model():
    decision = django_apps.get_model("clients", "PortfolioReviewDecision")._meta
    constraint = {c.name: c for c in decision.constraints}[
        "clients_decision_one_terminal_per_review"
    ]
    name, (key, table, columns, statuses) = next(
        iter((n, v) for n, v in pc.REQUIRED_INDEXES.items() if v[0] == C0008)
    )
    assert name == constraint.name and key == C0008 and table == decision.db_table
    assert columns == "(" + ", ".join(decision.get_field(f).column for f in constraint.fields) + ")"
    assert (
        statuses == frozenset(migration(C0008).TERMINAL_ACTIONS) == frozenset({"APPROVE", "REJECT"})
    )
    assert pc.REQUIRED_TABLES[C0008] == (decision.db_table,)


def test_the_permission_is_the_one_migration_0015_registers():
    kpi_version = django_apps.get_model("performance", "KPIWeightVersion")._meta
    codes = {codename for codename, _ in kpi_version.permissions}
    assert ("performance", "record_kpi_business_decision") in pc.REQUIRED_PERMISSIONS[M0015]
    assert "record_kpi_business_decision" in codes


# --- the checker: ready, then each kind of gap ---


def test_a_complete_schema_is_ready():
    assert problems() == []


def test_each_missing_migration_is_reported_and_its_objects_are_not_blamed():
    for key in [
        *NEW_SIX,
        *LEAVE7,
        NF9,
        *PORTFOLIO4,
        *PHOLD3,
        *COMPLETION5,
        *INTAKE_WORK9,
        *ROLE_GOV3,
    ]:
        found = problems(
            applied=ALL_APPLIED - {key},
            tables=set(),
            columns=set(),
            triggers={},
            functions=set(),
            indexes={},
            permissions=set(),
        )
        migrations_missing = [text for kind, text in found if kind == "MIGRATION"]
        assert migrations_missing == [f"{key[0]}.{key[1]} is not applied"], key
        # objects of the OTHER (applied) migrations are blamed individually; this one's are not
        blamed = " ".join(text for kind, text in found if kind != "MIGRATION")
        assert f"{key[0]}.{key[1]}:" not in blamed


def test_nothing_applied_reports_every_required_migration_and_nothing_else():
    found = problems(applied=frozenset())
    # 58 up to accounts 0024 + RM Add Client 3 + CRM intake 1 + Insurance work 5 + role governance 3
    # + insurance 0014-0016 of CFS ONE + the insurance merge 0018
    assert [kind for kind, _ in found] == ["MIGRATION"] * 75
    assert len(pc.REQUIRED_MIGRATIONS) == 75


@pytest.mark.parametrize("earlier", [M0013, C0006])
def test_a_pending_earlier_migration_is_not_itself_required_and_its_triggers_are_not_blamed(
    earlier,
):
    found = problems(applied=ALL_APPLIED - {earlier}, triggers={}, functions=set())
    assert not [1 for kind, text in found if earlier[1] in text]
    assert "MIGRATION" not in {kind for kind, _ in found}


def test_a_missing_table_is_reported_with_its_application_and_name():
    found = problems(tables=set())
    assert (
        "TABLE",
        "performance.0017_target_override_end_requests: table "
        "performance_target_override_end_request is missing",
    ) in found
    assert (
        "TABLE",
        "clients.0008_one_terminal_decision_per_review: table "
        "clients_portfolio_review_decision is missing",
    ) in found


@pytest.mark.parametrize(
    "migration_key,table,column",
    [
        (M0014, "performance_weight_version", "params_digest"),
        (M0014, "performance_weight_version", "params_manifest"),
        (M0014, "performance_kpi_weight", "metric_params"),
        (M0014, "performance_kpi_weight", "params_digest"),
        (M0017, "performance_target_override", "plan_version_id"),
        (M0017, "performance_target_override", "bound_target_basis"),
    ],
)
def test_each_missing_column_is_reported(migration_key, table, column):
    catalog = full_catalog()
    catalog["columns"].discard((table, column))
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert found == [
        ("COLUMN", f"{migration_key[0]}.{migration_key[1]}: column {table}.{column} is missing")
    ]


def test_the_missing_business_decision_permission_is_reported():
    catalog = full_catalog()
    catalog["permissions"].discard(("performance", "record_kpi_business_decision"))
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert [k for k, _ in found] == ["PERMISSION"]
    assert "performance.record_kpi_business_decision" in found[0][1]


ALL_TRIGGERS = [(key, trigger) for key, group in pc.REQUIRED_TRIGGERS.items() for trigger in group]
TRIGGER_IDS = [trigger for _, trigger in ALL_TRIGGERS]


def _without(key, trigger):
    table = pc.REQUIRED_TRIGGERS[key][trigger][0]
    catalog = full_catalog()
    return table, catalog


@pytest.mark.parametrize("key,trigger", ALL_TRIGGERS, ids=TRIGGER_IDS)
def test_each_required_trigger_must_exist(key, trigger):
    table, catalog = _without(key, trigger)
    del catalog["triggers"][(table, trigger)]
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert found == [("TRIGGER", f"{key[0]}.{key[1]}: trigger {trigger} on {table} is missing")]


@pytest.mark.parametrize("key,trigger", ALL_TRIGGERS, ids=TRIGGER_IDS)
@pytest.mark.parametrize("flag", ["D", "R"])
def test_each_required_trigger_must_be_enabled_truncate_guards_included(key, trigger, flag):
    table, catalog = _without(key, trigger)
    _, function, tgtype = catalog["triggers"][(table, trigger)]
    catalog["triggers"][(table, trigger)] = (flag, function, tgtype)
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert [kind for kind, _ in found] == ["TRIGGER-DISABLED"]
    text = found[0][1]
    assert f"{key[0]}.{key[1]}: trigger {trigger} on {table} is " in text
    assert ("DISABLED" if flag == "D" else "enabled for replica sessions only") in text
    assert "ENABLE it" in text


@pytest.mark.parametrize("flag", ["O", "A"])
def test_origin_and_always_enabled_triggers_are_ready(flag):
    catalog = full_catalog()
    for name, (_flag, function, tgtype) in list(catalog["triggers"].items()):
        catalog["triggers"][name] = (flag, function, tgtype)
    assert pc.check_required_protections(set(ALL_APPLIED), catalog) == []


def test_there_are_truncate_guards_among_the_required_triggers_and_all_must_be_enabled():
    truncate = [t for _, t in ALL_TRIGGERS if t.endswith("_no_truncate")]
    assert len(truncate) >= 9  # package 0 (4) + override + end request + clients (3)
    catalog = full_catalog()
    for (table, name), (_flag, function, tgtype) in list(catalog["triggers"].items()):
        if name in truncate:
            catalog["triggers"][(table, name)] = ("D", function, tgtype)
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert sorted(kind for kind, _ in found) == ["TRIGGER-DISABLED"] * len(truncate)


def test_a_trigger_that_runs_another_function_or_has_another_type_is_reported():
    catalog = full_catalog()
    key = ("performance_target_override", "performance_target_override_overlap_guard")
    catalog["triggers"][key] = ("O", "some_other_function", 31)
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert [kind for kind, _ in found] == ["TRIGGER-DEFINITION"]
    assert (
        "runs some_other_function() instead of performance_target_override_overlap_guard()"
        in found[0][1]
    )
    assert "has trigger type 31 instead of 23" in found[0][1]


def test_missing_disabled_and_changed_are_three_different_kinds():
    catalog = full_catalog()
    del catalog["triggers"][("performance_kpi_weight", "performance_kpi_weight_plan_guard")]
    catalog["triggers"][("performance_kpi_component", "performance_kpi_component_no_truncate")] = (
        "D",
        "performance_plan_config_no_truncate",
        34,
    )
    catalog["triggers"][
        ("clients_portfolio_review_decision", "clients_portfolio_decision_guard")
    ] = ("O", "other_fn", 31)
    kinds = sorted(kind for kind, _ in pc.check_required_protections(set(ALL_APPLIED), catalog))
    assert kinds == ["TRIGGER", "TRIGGER-DEFINITION", "TRIGGER-DISABLED"]


def test_a_trigger_on_the_wrong_table_is_not_accepted():
    catalog = full_catalog()
    catalog["triggers"].pop(
        ("performance_target_override", "performance_target_override_overlap_guard")
    )
    catalog["triggers"][
        ("performance_month_acknowledgement", "performance_target_override_overlap_guard")
    ] = ("O", "x", 23)
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert [k for k, _ in found] == ["TRIGGER"]


def test_missing_functions_are_reported():
    found = problems(functions=set())
    assert {kind for kind, _ in found} == {"FUNCTION"}
    names = " ".join(text for _, text in found)
    assert "performance_plan_version_guard()" in names
    assert "performance_target_override_overlap_guard()" in names


def test_a_migration_record_alone_is_never_enough():
    found = problems(
        tables=set(), columns=set(), triggers={}, functions=set(), indexes={}, permissions=set()
    )
    assert not [1 for kind, _ in found if kind == "MIGRATION"]  # every migration IS applied
    assert {"TABLE", "COLUMN", "TRIGGER", "FUNCTION", "INDEX", "PERMISSION"} <= {
        kind for kind, _ in found
    }


# --- the two partial unique indexes ---


def test_the_real_postgresql_index_definitions_are_accepted():
    assert problems() == []


def test_a_missing_release_b_index_is_reported():
    catalog = full_catalog()
    del catalog["indexes"]["clients_decision_one_terminal_per_review"]
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert found == [
        (
            "INDEX",
            "clients.0008_one_terminal_decision_per_review: index "
            "clients_decision_one_terminal_per_review is missing",
        )
    ]


@pytest.mark.parametrize(
    "bad,reason",
    [
        (TERMINAL_DEF.replace(", 'REJECT'::character varying", ""), "covers ['APPROVE']"),
        (
            TERMINAL_DEF.replace(
                "'REJECT'::character varying",
                "'REJECT'::character varying, 'RETURN'::character varying",
            ),
            "'RETURN'",
        ),
        (TERMINAL_DEF.replace("CREATE UNIQUE INDEX", "CREATE INDEX"), "not UNIQUE"),
        (TERMINAL_DEF.replace("(review_id)", "(actor_id)"), "key is not (review_id)"),
        (TERMINAL_DEF.split(" WHERE ")[0], "covers every row"),
    ],
)
def test_a_wrong_terminal_decision_index_definition_is_reported(bad, reason):
    catalog = full_catalog()
    catalog["indexes"]["clients_decision_one_terminal_per_review"] = (
        "clients_portfolio_review_decision",
        bad,
    )
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert [k for k, _ in found] == ["INDEX"]
    assert "wrong definition" in found[0][1] and reason in found[0][1]


def test_the_index_on_another_table_is_reported():
    catalog = full_catalog()
    catalog["indexes"]["clients_decision_one_terminal_per_review"] = (
        "clients_portfolio_review",
        TERMINAL_DEF,
    )
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert (
        "table clients_portfolio_review (expected clients_portfolio_review_decision)" in found[0][1]
    )


def test_a_pending_index_that_covers_every_status_is_reported():
    catalog = full_catalog()
    catalog["indexes"]["performance_override_end_one_pending"] = (
        "performance_target_override_end_request",
        PENDING_DEF.split(" WHERE ")[0],
    )
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert [k for k, _ in found] == ["INDEX"] and "performance.0017" in found[0][1]


# --- the command section (mocked catalog; no database) ---


def _section(monkeypatch, *, applied=ALL_APPLIED, catalog=None, vendor="postgresql"):
    command = pc.Command()
    monkeypatch.setattr(pc, "connection", SimpleNamespace(vendor=vendor))
    monkeypatch.setattr(command, "_catalog", lambda: catalog or full_catalog())
    out = StringIO()
    result = command._required_protections(_Writer(out), set(applied))
    return result, out.getvalue()


class _Writer:
    def __init__(self, buffer):
        self.buffer = buffer

    def __call__(self, text):
        self.buffer.write(text + "\n")


def test_the_section_says_ready_when_everything_is_in_place(monkeypatch):
    result, text = _section(monkeypatch)
    assert result == []
    assert "== Required protections (Package 0, Release A, Release B, Leave Phase 1)" in text
    assert "all required migrations are applied" in text and "NOT READY" not in text


def test_the_section_prints_actionable_lines_and_returns_the_problems(monkeypatch):
    catalog = full_catalog()
    del catalog["indexes"]["clients_decision_one_terminal_per_review"]
    del catalog["triggers"][
        ("performance_target_override", "performance_target_override_overlap_guard")
    ]
    result, text = _section(monkeypatch, applied=ALL_APPLIED - {M0015}, catalog=catalog)
    kinds = [kind for kind, _ in result]
    assert kinds.count("MIGRATION") == 1 and "INDEX" in kinds and "TRIGGER" in kinds
    assert (
        "NOT READY - MIGRATION: performance.0015_record_kpi_business_decision_permission "
        "is not applied" in text
    )
    assert (
        "NOT READY - INDEX: clients.0008_one_terminal_decision_per_review: index "
        "clients_decision_one_terminal_per_review is missing"
    ) in text
    assert (
        "NOT READY - TRIGGER: performance.0018_target_override_end_request_guards: trigger "
        "performance_target_override_overlap_guard on performance_target_override is "
        "missing"
    ) in text
    assert "all required migrations are applied" not in text


def test_a_non_postgresql_backend_is_reported_not_failed(monkeypatch):
    result, text = _section(monkeypatch, vendor="sqlite", applied=frozenset())
    assert result == []  # follows the existing behaviour: facts only, no new failure on SQLite
    assert "not checked: the database backend is sqlite" in text


# --- the Boss + Admin architecture is untouched ---


def test_boss_and_admin_stay_a_valid_combination():
    pairs = roles.EXCLUSIVE_ROLE_PAIRS
    assert (roles.BOSS, roles.ADMIN) not in pairs and (roles.ADMIN, roles.BOSS) not in pairs
    assert len(pairs) == 9  # the approved list in test_role_pairs.py, unchanged
    assert not hasattr(pc, "EXCLUSIVE_ROLE_PAIRS")  # the precheck reads it, never redefines it


# --- Leave Management phase 1 (leave 0001-0004) ---


def test_leave_migrations_exist_chain_and_are_in_the_project_history_comparison():
    loader = MigrationLoader(None, load=False)
    loader.load_disk()
    for key in [*LEAVE7, NF9]:
        assert key in loader.disk_migrations, key
    assert LV7 in loader.disk_migrations[NF9].dependencies
    assert LV6 in loader.disk_migrations[LV7].dependencies
    assert LV1 in loader.disk_migrations[LV2].dependencies
    assert LV2 in loader.disk_migrations[LV3].dependencies
    assert LV3 in loader.disk_migrations[LV4].dependencies
    assert "leave" in pc.PROJECT_APPS  # so an unregistered leave migration shows as a gap/drift


def test_leave_tables_columns_and_permissions_are_real_model_metadata():
    from apps.leave import perms as leave_perms

    models = {m._meta.db_table: m for m in django_apps.get_models() if m._meta.app_label == "leave"}
    # leave 0005, 0006 and 0007 have their own lists
    later = {"leave_entitlement", "leave_ledger_entry", *pc.REQUIRED_TABLES[LV7]}
    assert set(pc.REQUIRED_TABLES[LV1]) == set(models) - later
    assert {f"leave.{code}" for _, code in pc.REQUIRED_PERMISSIONS[LV1]} == set(leave_perms.ALL)
    for table, column in pc.REQUIRED_COLUMNS[LV1]:
        assert column in {f.column for f in models[table]._meta.concrete_fields}, (table, column)


def test_leave_constraints_equal_the_models_check_and_unique_constraints():
    from django.db.models import CheckConstraint, UniqueConstraint

    expected = set()
    for model in django_apps.get_app_config("leave").get_models():
        if model._meta.db_table in (
            "leave_entitlement",
            "leave_ledger_entry",
            *pc.REQUIRED_TABLES[LV7],
        ):
            continue  # leave 0005, 0006 and 0007 have their own lists (checked below)
        for constraint in model._meta.constraints:
            is_check = isinstance(constraint, CheckConstraint)
            plain_unique = isinstance(constraint, UniqueConstraint) and constraint.condition is None
            if is_check or plain_unique:  # partial unique constraints are indexes, checked below
                expected.add((model._meta.db_table, constraint.name))
    assert set(pc.REQUIRED_CONSTRAINTS[LV1]) == expected


def test_leave_partial_indexes_equal_the_models_partial_unique_constraints():
    from django.db.models import UniqueConstraint

    model = django_apps.get_model("leave", "WorkingDaySnapshot")
    partial = {
        c.name: c
        for c in model._meta.constraints
        if isinstance(c, UniqueConstraint) and c.condition is not None
    }
    assert set(partial) == {"leave_wdsnap_one_original", "leave_wdsnap_superseded_once"}
    for name, constraint in partial.items():
        key, table, columns, statuses = pc.REQUIRED_INDEXES[name]
        assert key == LV1 and table == model._meta.db_table and statuses == frozenset()
        assert (
            columns
            == "(" + ", ".join(model._meta.get_field(f).column for f in constraint.fields) + ")"
        )
    assert pc.REQUIRED_INDEX_WHERE["leave_wdsnap_one_original"] == "supersedes_id IS NULL"
    assert pc.REQUIRED_INDEX_WHERE["leave_wdsnap_superseded_once"] == "supersedes_id IS NOT NULL"


def test_leave_functions_equal_the_guard_migration():
    m = migration(LV3)
    forward = "\n".join(m.FORWARD_STATEMENTS)
    for function in pc.REQUIRED_FUNCTIONS[LV3]:
        assert f"CREATE FUNCTION {function}()" in forward, function
    assert len(pc.REQUIRED_FUNCTIONS[LV3]) == 7


def test_the_seeded_leave_types_equal_the_seed_migration():
    seed = migration(LV2)
    assert tuple(code for code, *_ in seed.TYPES) == pc.REQUIRED_SEED_LEAVE_TYPES


def test_a_complete_leave_schema_is_ready_and_each_leave_object_kind_is_reported():
    assert problems() == []
    constraints = full_catalog()["constraints"] - {("leave_type", "leave_type_lwp_no_balance_chk")}
    found = problems(constraints=constraints)
    assert found == [
        (
            "CONSTRAINT",
            "leave.0001_initial: constraint leave_type_lwp_no_balance_chk on leave_type is missing",
        )
    ]
    assert problems(leave_types={"CL", "SL"}) == [
        ("SEED", "leave.0002_seed_leave_types: leave type EL is not seeded"),
        ("SEED", "leave.0002_seed_leave_types: leave type LWP is not seeded"),
    ]
    catalog = full_catalog()
    catalog["permissions"].discard(("leave", "activate_leave_policy"))
    catalog["tables"].discard("leave_year_config")
    kinds = sorted(k for k, _ in pc.check_required_protections(set(ALL_APPLIED), catalog))
    assert kinds == ["PERMISSION", "TABLE"]


@pytest.mark.parametrize("index", ["leave_wdsnap_one_original", "leave_wdsnap_superseded_once"])
def test_a_missing_leave_snapshot_index_is_reported(index):
    catalog = full_catalog()
    del catalog["indexes"][index]
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert found == [("INDEX", f"leave.0001_initial: index {index} is missing")]


@pytest.mark.parametrize(
    "index,definition,reason",
    [
        (
            "leave_wdsnap_one_original",
            ONE_ORIGINAL_DEF.split(" WHERE ")[0],
            "is not restricted to the rows where supersedes_id IS NULL",
        ),
        (
            "leave_wdsnap_one_original",
            ONE_ORIGINAL_DEF.replace("CREATE UNIQUE", "CREATE"),
            "not UNIQUE",
        ),
        (
            "leave_wdsnap_one_original",
            ONE_ORIGINAL_DEF.replace("IS NULL", "IS NOT NULL"),
            "is not restricted to the rows where supersedes_id IS NULL",
        ),
        ("leave_wdsnap_one_original", ONE_ORIGINAL_DEF.replace(", metric_code", ""), "key is not"),
        (
            "leave_wdsnap_superseded_once",
            SUPERSEDED_ONCE_DEF.split(" WHERE ")[0],
            "is not restricted to the rows where supersedes_id IS NOT NULL",
        ),
    ],
)
def test_a_wrong_leave_snapshot_index_definition_is_reported(index, definition, reason):
    catalog = full_catalog()
    catalog["indexes"][index] = ("leave_working_day_snapshot", definition)
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert [k for k, _ in found] == ["INDEX"] and reason in found[0][1]


def test_each_leave_trigger_is_covered_by_the_enabled_and_definition_checks():
    keys = pc.REQUIRED_TRIGGERS[LV3]
    assert len(keys) == 10 and sum(1 for n in keys if n.endswith("_no_truncate")) == 4
    catalog = full_catalog()
    for name, (table, function, tgtype) in keys.items():
        catalog["triggers"][(table, name)] = ("D", function, tgtype)
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert [k for k, _ in found] == ["TRIGGER-DISABLED"] * 10


# --- leave 0004: the LWP carry-forward guard is a required Leave Phase 1 migration ---


def test_leave_0004_is_registered_required_labelled_and_expected_not_a_baseline_gap():
    assert LV4 in pc.NEW_MIGRATIONS and LV4 in pc.REQUIRED_MIGRATIONS
    assert LV4 in pc.CHECKED_WHEN_APPLIED and pc.ROUND_OF[LV4] == "Leave Phase 1"
    assert pc.NEW_MIGRATIONS.index(LV3) < pc.NEW_MIGRATIONS.index(LV4)  # release order
    assert set(LEAVE4) <= set(pc.NEW_MIGRATIONS)  # so a pending one is expected, not a gap


def test_a_missing_leave_0004_is_reported_as_the_only_problem():
    found = problems(applied=ALL_APPLIED - {LV4})
    assert found == [("MIGRATION", "leave.0004_lwp_carry_forward_guard is not applied")]


def test_a_missing_leave_0004_is_printed_as_not_ready(monkeypatch):
    result, text = _section(monkeypatch, applied=ALL_APPLIED - {LV4})
    assert [kind for kind, _ in result] == ["MIGRATION"]
    assert ("NOT READY - MIGRATION: leave.0004_lwp_carry_forward_guard is not applied") in text
    assert "all required migrations are applied" not in text


def test_an_applied_leave_0004_with_its_function_is_recognised_as_ready(monkeypatch):
    assert problems() == []
    result, text = _section(monkeypatch)
    assert result == [] and "NOT READY" not in text
    assert "Leave Phase 1" in text  # the section header names it


def test_the_markers_are_exactly_what_migration_0004_adds_to_the_0003_function():
    markers = pc.REQUIRED_FUNCTION_MARKERS[LV4]["leave_policy_version_guard"]
    forward = migration(LV4).FORWARD_STATEMENTS[0]
    previous = migration(LV3).POLICY_GUARD
    for marker in markers:
        assert marker in forward and marker not in previous, marker


def portfolio_sources():
    """The real body of EVERY Portfolio function, as the latest migration installs it (the same text
    the D-13 definition check compares with; it also carries every marker). The Leave tests below
    replace the whole function_sources mapping; they keep these so that only the Leave function
    under test is wrong (or missing)."""
    return {
        function: pc.expected_function_definition(function, ALL_APPLIED)[1]
        for function in pc.FUNCTION_HISTORY
    }


def test_applied_0004_with_the_old_0003_function_is_not_ready():
    previous = migration(LV3).POLICY_GUARD  # what the function is after 0004 is reversed
    catalog = full_catalog()
    catalog["function_sources"] = {
        **portfolio_sources(),
        "leave_policy_version_guard": previous,
    }
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert [kind for kind, _ in found] == ["FUNCTION-DEFINITION"]
    assert (
        "leave.0004_lwp_carry_forward_guard: function leave_policy_version_guard() is not the "
        "version this migration installs" in found[0][1]
    )
    assert "NOT lt.generates_balance" in found[0][1]


def test_the_real_0004_function_satisfies_the_marker_check():
    catalog = full_catalog()
    catalog["function_sources"] = {
        **portfolio_sources(),
        "leave_policy_version_guard": migration(LV4).FORWARD_STATEMENTS[0],
    }
    assert pc.check_required_protections(set(ALL_APPLIED), catalog) == []


def test_a_reversed_0004_is_one_clear_problem_not_two():
    """0004 recorded as not applied while the 0003 function is live (the state after a reverse)."""
    catalog = full_catalog()
    catalog["function_sources"] = {
        **portfolio_sources(),
        "leave_policy_version_guard": migration(LV3).POLICY_GUARD,
    }
    found = pc.check_required_protections(set(ALL_APPLIED - {LV4}), catalog)
    assert [kind for kind, _ in found] == ["MIGRATION"]


def test_an_unread_function_source_is_reported_not_ignored():
    catalog = full_catalog()
    catalog["function_sources"] = portfolio_sources()  # the Leave function's source is missing
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert [kind for kind, _ in found] == ["FUNCTION-DEFINITION"]
    assert "was not read" in found[0][1] and "leave_policy_version_guard" in found[0][1]


def test_an_unread_portfolio_function_source_is_reported_not_ignored():
    catalog = full_catalog()
    catalog["function_sources"] = {
        "leave_policy_version_guard": migration(LV4).FORWARD_STATEMENTS[0],
    }  # every Portfolio source is missing: 6 marker-checked ones (phase 1: two, phase 2A: four)
    # and, in addition, every function of the D-13 definition history
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert [kind for kind, _ in found] == ["FUNCTION-DEFINITION"] * (6 + len(pc.FUNCTION_HISTORY))
    assert all("was not read" in text and "portfolio_" in text for _, text in found)


def test_the_real_portfolio_function_sources_satisfy_the_marker_check():
    catalog = full_catalog()
    catalog["function_sources"] = {
        **portfolio_sources(),
        "leave_policy_version_guard": migration(LV4).FORWARD_STATEMENTS[0],
    }
    assert pc.check_required_protections(set(ALL_APPLIED), catalog) == []


# --- Leave Management phase 2 (leave 0005: employee entitlements) ---

ENT_DRAFT_DEF = (
    "CREATE UNIQUE INDEX leave_ent_one_draft ON public.leave_entitlement USING btree "
    "(employee_id, leave_type_id, year_start) WHERE ((status)::text = 'DRAFT'::text)"
)
ENT_VERIFIED_DEF = (
    "CREATE UNIQUE INDEX leave_ent_one_verified_entry ON public.leave_entitlement USING btree "
    "(employee_id, leave_type_id, year_start) WHERE (((status)::text = 'VERIFIED'::text) AND "
    "((kind)::text = 'ENTRY'::text))"
)
ENT_SUCCESSOR_DEF = (
    "CREATE UNIQUE INDEX leave_ent_successor_once ON public.leave_entitlement USING btree "
    "(supersedes_id) WHERE (((status)::text = 'VERIFIED'::text) AND (supersedes_id IS NOT NULL))"
)
ENT_INDEXES = ("leave_ent_one_draft", "leave_ent_one_verified_entry", "leave_ent_successor_once")


def test_leave_0005_is_registered_required_labelled_and_expected_not_a_baseline_gap():
    assert LV5 in pc.NEW_MIGRATIONS and LV5 in pc.REQUIRED_MIGRATIONS
    assert LV5 in pc.CHECKED_WHEN_APPLIED and pc.ROUND_OF[LV5] == "Leave Phase 2"
    assert pc.NEW_MIGRATIONS.index(LV4) < pc.NEW_MIGRATIONS.index(LV5)  # release order
    loader = MigrationLoader(None, load=False)
    loader.load_disk()
    assert LV5 in loader.disk_migrations and LV4 in loader.disk_migrations[LV5].dependencies


def test_a_missing_leave_0005_is_reported_as_the_only_problem():
    found = problems(applied=ALL_APPLIED - {LV5})
    assert found == [("MIGRATION", "leave.0005_employee_entitlements is not applied")]


def test_the_entitlement_table_columns_and_permissions_are_real_model_metadata():
    from apps.leave import perms as leave_perms

    models = {m._meta.db_table: m for m in django_apps.get_models() if m._meta.app_label == "leave"}
    assert set(pc.REQUIRED_TABLES[LV5]) == {"leave_entitlement"} <= set(models)
    assert {f"leave.{code}" for _, code in pc.REQUIRED_PERMISSIONS[LV5]} == set(
        leave_perms.ENTITLEMENT
    )
    # registered, and granted to no configuration reader: they are not in perms.ALL / READERS
    assert not set(leave_perms.ENTITLEMENT) & set(leave_perms.ALL)


def test_the_entitlement_constraints_equal_the_models_check_constraints():
    from django.db.models import CheckConstraint

    model = django_apps.get_model("leave", "LeaveEntitlement")
    expected = {
        (model._meta.db_table, c.name)
        for c in model._meta.constraints
        if isinstance(c, CheckConstraint)
    }
    assert set(pc.REQUIRED_CONSTRAINTS[LV5]) == expected and len(expected) == 7


def test_the_entitlement_partial_indexes_equal_the_models_partial_unique_constraints():
    from django.db.models import UniqueConstraint

    model = django_apps.get_model("leave", "LeaveEntitlement")
    partial = {
        c.name: c
        for c in model._meta.constraints
        if isinstance(c, UniqueConstraint) and c.condition is not None
    }
    assert set(partial) == set(ENT_INDEXES)
    for name, constraint in partial.items():
        key, table, columns, literals = pc.REQUIRED_INDEXES[name]
        assert key == LV5 and table == model._meta.db_table
        assert (
            columns
            == "(" + ", ".join(model._meta.get_field(f).column for f in constraint.fields) + ")"
        )
        assert literals <= {"DRAFT", "VERIFIED", "ENTRY"}
    assert pc.REQUIRED_INDEXES["leave_ent_one_draft"][3] == frozenset({"DRAFT"})
    assert pc.REQUIRED_INDEXES["leave_ent_one_verified_entry"][3] == frozenset(
        {"VERIFIED", "ENTRY"}
    )
    assert pc.REQUIRED_INDEXES["leave_ent_successor_once"][3] == frozenset({"VERIFIED"})
    assert pc.REQUIRED_INDEX_WHERE["leave_ent_successor_once"] == "supersedes_id IS NOT NULL"


def test_the_entitlement_function_and_triggers_equal_the_migration():
    forward = "\n".join(migration(LV5).FORWARD_STATEMENTS)
    assert "CREATE FUNCTION leave_entitlement_guard()" in forward
    assert pc.REQUIRED_FUNCTIONS[LV5] == ("leave_entitlement_guard",)
    assert set(pc.REQUIRED_TRIGGERS[LV5]) == {
        "leave_entitlement_guard",
        "leave_entitlement_no_truncate",
    }


@pytest.mark.parametrize("index", ENT_INDEXES)
def test_a_missing_entitlement_index_is_reported(index):
    catalog = full_catalog()
    del catalog["indexes"][index]
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert found == [("INDEX", f"leave.0005_employee_entitlements: index {index} is missing")]


@pytest.mark.parametrize(
    "index,definition,reason",
    [
        ("leave_ent_one_draft", ENT_DRAFT_DEF.split(" WHERE ")[0], "covers every row"),
        (
            "leave_ent_one_draft",
            ENT_DRAFT_DEF.replace("'DRAFT'", "'VERIFIED'"),
            "covers ['VERIFIED']",
        ),
        (
            "leave_ent_one_verified_entry",
            ENT_VERIFIED_DEF.replace(" AND ((kind)::text = 'ENTRY'::text)", ""),
            "covers ['VERIFIED']",
        ),
        (
            "leave_ent_one_verified_entry",
            ENT_VERIFIED_DEF.replace("year_start", "created_at"),
            "key is not",
        ),
        (
            "leave_ent_successor_once",
            ENT_SUCCESSOR_DEF.replace("IS NOT NULL", "IS NULL"),
            "is not restricted to the rows where supersedes_id IS NOT NULL",
        ),
        (
            "leave_ent_successor_once",
            ENT_SUCCESSOR_DEF.replace("CREATE UNIQUE", "CREATE"),
            "not UNIQUE",
        ),
    ],
)
def test_a_wrong_entitlement_index_definition_is_reported(index, definition, reason):
    catalog = full_catalog()
    catalog["indexes"][index] = ("leave_entitlement", definition)
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert [k for k, _ in found] == ["INDEX"] and reason in found[0][1], found


def test_the_entitlement_triggers_are_covered_by_the_enabled_and_definition_checks():
    catalog = full_catalog()
    for name, (table, function, tgtype) in pc.REQUIRED_TRIGGERS[LV5].items():
        catalog["triggers"][(table, name)] = ("D", function, tgtype)
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert [k for k, _ in found] == ["TRIGGER-DISABLED"] * 2
    catalog = full_catalog()
    catalog["triggers"].pop(("leave_entitlement", "leave_entitlement_guard"))
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert [k for k, _ in found] == ["TRIGGER"]


def test_a_complete_entitlement_schema_is_ready_and_each_object_kind_is_reported():
    assert problems() == []
    catalog = full_catalog()
    catalog["tables"].discard("leave_entitlement")
    catalog["permissions"].discard(("leave", "verify_employee_entitlement"))
    catalog["constraints"].discard(("leave_entitlement", "leave_ent_days_chk"))
    catalog["functions"].discard("leave_entitlement_guard")
    kinds = sorted(k for k, _ in pc.check_required_protections(set(ALL_APPLIED), catalog))
    assert kinds == ["CONSTRAINT", "FUNCTION", "PERMISSION", "TABLE"]


# --- Leave Management phase 3 (leave 0006: the append-only balance ledger) ---

LEDGER_CREDIT_DEF = (
    "CREATE UNIQUE INDEX leave_led_one_credit ON public.leave_ledger_entry USING btree "
    "(entitlement_id) WHERE ((entry_type)::text = 'CREDIT'::text)"
)
LEDGER_REVERSAL_DEF = (
    "CREATE UNIQUE INDEX leave_led_one_reversal ON public.leave_ledger_entry USING btree "
    "(reference_entry_id) WHERE ((entry_type)::text = 'CREDIT_REVERSAL'::text)"
)
LEDGER_INDEXES = ("leave_led_one_credit", "leave_led_one_reversal")


def test_leave_0006_is_registered_required_labelled_and_expected_not_a_baseline_gap():
    assert LV6 in pc.NEW_MIGRATIONS and LV6 in pc.REQUIRED_MIGRATIONS
    assert LV6 in pc.CHECKED_WHEN_APPLIED and pc.ROUND_OF[LV6] == "Leave Phase 3"
    assert pc.NEW_MIGRATIONS.index(LV5) < pc.NEW_MIGRATIONS.index(LV6)  # release order
    loader = MigrationLoader(None, load=False)
    loader.load_disk()
    assert LV6 in loader.disk_migrations and LV5 in loader.disk_migrations[LV6].dependencies


def test_a_missing_leave_0006_is_reported_as_the_only_problem():
    found = problems(applied=ALL_APPLIED - {LV6})
    assert found == [("MIGRATION", "leave.0006_leave_ledger is not applied")]


def test_the_ledger_table_and_permissions_are_real_model_metadata():
    from apps.leave import perms as leave_perms

    model = django_apps.get_model("leave", "LeaveLedgerEntry")
    assert set(pc.REQUIRED_TABLES[LV6]) == {"leave_ledger_entry"} == {model._meta.db_table}
    assert {f"leave.{code}" for _, code in pc.REQUIRED_PERMISSIONS[LV6]} == set(leave_perms.LEDGER)
    registered = {f"leave.{code}" for code, _ in model._meta.permissions}
    assert registered == set(leave_perms.LEDGER)
    assert not set(leave_perms.LEDGER) & (set(leave_perms.ALL) | set(leave_perms.ENTITLEMENT))


def test_the_ledger_constraints_equal_the_models_check_and_plain_unique_constraints():
    from django.db.models import CheckConstraint, UniqueConstraint

    model = django_apps.get_model("leave", "LeaveLedgerEntry")
    expected = {
        (model._meta.db_table, c.name)
        for c in model._meta.constraints
        if isinstance(c, CheckConstraint)
        or (isinstance(c, UniqueConstraint) and c.condition is None)
    }
    assert set(pc.REQUIRED_CONSTRAINTS[LV6]) == expected and len(expected) == 10


def test_the_ledger_partial_indexes_equal_the_models_partial_unique_constraints():
    from django.db.models import UniqueConstraint

    model = django_apps.get_model("leave", "LeaveLedgerEntry")
    partial = {
        c.name: c
        for c in model._meta.constraints
        if isinstance(c, UniqueConstraint) and c.condition is not None
    }
    assert set(partial) == set(LEDGER_INDEXES)
    for name, constraint in partial.items():
        key, table, columns, literals = pc.REQUIRED_INDEXES[name]
        assert key == LV6 and table == model._meta.db_table
        assert (
            columns
            == "(" + ", ".join(model._meta.get_field(f).column for f in constraint.fields) + ")"
        )
    assert pc.REQUIRED_INDEXES["leave_led_one_credit"][3] == frozenset({"CREDIT"})
    assert pc.REQUIRED_INDEXES["leave_led_one_reversal"][3] == frozenset({"CREDIT_REVERSAL"})


def test_the_ledger_function_and_triggers_equal_the_migration():
    forward = "\n".join(migration(LV6).FORWARD_STATEMENTS)
    assert "CREATE FUNCTION leave_ledger_guard()" in forward
    assert pc.REQUIRED_FUNCTIONS[LV6] == ("leave_ledger_guard",)
    assert set(pc.REQUIRED_TRIGGERS[LV6]) == {
        "leave_ledger_guard",
        "leave_ledger_entry_no_truncate",
    }


@pytest.mark.parametrize("index", LEDGER_INDEXES)
def test_a_missing_ledger_index_is_reported(index):
    catalog = full_catalog()
    del catalog["indexes"][index]
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert found == [("INDEX", f"leave.0006_leave_ledger: index {index} is missing")]


@pytest.mark.parametrize(
    "index,definition,reason",
    [
        ("leave_led_one_credit", LEDGER_CREDIT_DEF.split(" WHERE ")[0], "covers every row"),
        (
            "leave_led_one_credit",
            LEDGER_CREDIT_DEF.replace("'CREDIT'", "'RESERVE'"),
            "covers ['RESERVE']",
        ),
        (
            "leave_led_one_reversal",
            LEDGER_REVERSAL_DEF.replace("(reference_entry_id)", "(entitlement_id)"),
            "key is not",
        ),
        (
            "leave_led_one_reversal",
            LEDGER_REVERSAL_DEF.replace("CREATE UNIQUE", "CREATE"),
            "not UNIQUE",
        ),
    ],
)
def test_a_wrong_ledger_index_definition_is_reported(index, definition, reason):
    catalog = full_catalog()
    catalog["indexes"][index] = ("leave_ledger_entry", definition)
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert [k for k, _ in found] == ["INDEX"] and reason in found[0][1], found


def test_the_ledger_triggers_are_covered_by_the_enabled_and_definition_checks():
    catalog = full_catalog()
    for name, (table, function, tgtype) in pc.REQUIRED_TRIGGERS[LV6].items():
        catalog["triggers"][(table, name)] = ("D", function, tgtype)
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert [k for k, _ in found] == ["TRIGGER-DISABLED"] * 2
    catalog = full_catalog()
    catalog["triggers"].pop(("leave_ledger_entry", "leave_ledger_guard"))
    assert [k for k, _ in pc.check_required_protections(set(ALL_APPLIED), catalog)] == ["TRIGGER"]


def test_a_complete_ledger_schema_is_ready_and_each_object_kind_is_reported():
    assert problems() == []
    catalog = full_catalog()
    catalog["tables"].discard("leave_ledger_entry")
    catalog["permissions"].discard(("leave", "correct_consumed_leave"))
    catalog["constraints"].discard(("leave_ledger_entry", "leave_led_days_chk"))
    catalog["functions"].discard("leave_ledger_guard")
    kinds = sorted(k for k, _ in pc.check_required_protections(set(ALL_APPLIED), catalog))
    assert kinds == ["CONSTRAINT", "FUNCTION", "PERMISSION", "TABLE"]


def test_verified_entitlements_without_a_credit_are_reported_and_nothing_else_is():
    catalog = full_catalog()
    catalog["ledger_missing_credits"] = [4, 9]
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert [k for k, _ in found] == ["RECONCILIATION"] * 2
    assert "verified entitlement 4 has no ledger credit" in found[0][1]
    assert "leave_ledger_reconcile" in found[0][1]
    assert pc.check_required_protections(set(ALL_APPLIED), full_catalog()) == []
    # not applied: the ledger migration is the problem, not its reconciliation
    found = pc.check_required_protections(set(ALL_APPLIED - {LV6}), catalog)
    assert [k for k, _ in found] == ["MIGRATION"]


def test_the_reconciliation_query_excludes_monthly_revoked_and_superseded_entitlements():
    sql = pc.MISSING_CREDITS_SQL
    assert sql.startswith("SELECT") and "INSERT" not in sql and "UPDATE" not in sql
    assert "e.method <> 'MONTHLY_ACCRUAL'" in sql and "e.kind <> 'REVOCATION'" in sql
    assert "s.supersedes_id = e.id" in sql and "l.entry_type = 'CREDIT'" in sql


# --- Leave Management phase 4 (leave 0007 + notifications 0009: leave requests) ---

ESC_OPEN_DEF = (
    "CREATE UNIQUE INDEX leave_esc_one_open ON public.leave_escalation USING btree "
    "(request_id) WHERE ((status)::text = 'OPEN'::text)"
)
EVENT_KEY_DEF = (
    "CREATE UNIQUE INDEX leave_reqevt_key_uniq ON public.leave_request_event USING btree "
    "(request_id, event_key) WHERE ((event_key)::text <> ''::text)"
)
REQUEST_INDEXES = ("leave_esc_one_open", "leave_reqevt_key_uniq")
REQUEST_TABLES = (
    "leave_request",
    "leave_request_day",
    "leave_request_event",
    "leave_escalation",
    "leave_request_settings",
)
NINE = {
    "leave.submit_leave_request",
    "leave.review_leave_request",
    "leave.review_hr_leave_request",
    "leave.review_admin_boss_leave_request",
    "leave.view_leave_requests",
    "leave.revoke_leave_request",
    "leave.view_leave_escalations",
    "leave.resolve_leave_escalations",
    "leave.configure_leave_reminder_settings",
}


def test_leave_0007_and_notifications_0009_are_registered_required_labelled_and_chained():
    for key in (LV7, NF9):
        assert key in pc.NEW_MIGRATIONS and key in pc.REQUIRED_MIGRATIONS
        assert key in pc.CHECKED_WHEN_APPLIED and pc.ROUND_OF[key] == "Leave Phase 4"
    order = pc.NEW_MIGRATIONS.index
    assert order(LV6) < order(LV7) < order(NF9)
    loader = MigrationLoader(None, load=False)
    loader.load_disk()
    assert LV6 in loader.disk_migrations[LV7].dependencies
    assert LV7 in loader.disk_migrations[NF9].dependencies


@pytest.mark.parametrize("key", [LV7, NF9], ids=["leave0007", "notifications0009"])
def test_a_missing_phase_4_migration_is_reported_as_the_only_problem(key):
    found = problems(applied=ALL_APPLIED - {key})
    assert found == [("MIGRATION", f"{key[0]}.{key[1]} is not applied")]


def test_the_request_tables_and_nine_permissions_are_real_model_metadata():
    from apps.leave import perms as leave_perms

    models = {m._meta.db_table: m for m in django_apps.get_models() if m._meta.app_label == "leave"}
    assert set(pc.REQUIRED_TABLES[LV7]) == set(REQUEST_TABLES) <= set(models)
    assert {f"leave.{code}" for _, code in pc.REQUIRED_PERMISSIONS[LV7]} == NINE
    assert NINE == set(leave_perms.REQUEST) and len(NINE) == 9
    registered = {
        f"leave.{code}" for table in REQUEST_TABLES for code, _ in models[table]._meta.permissions
    }
    assert registered == NINE
    # registered, granted to nobody: none is in the configuration, entitlement or ledger lists
    older = set(leave_perms.ALL) | set(leave_perms.ENTITLEMENT) | set(leave_perms.LEDGER)
    assert not NINE & older


def test_the_notification_link_column_is_a_real_model_column():
    notification = django_apps.get_model("notifications", "Notification")
    assert ("notification", "leave_request_id") in pc.REQUIRED_COLUMNS[NF9]
    assert "leave_request_id" in {f.column for f in notification._meta.concrete_fields}


def test_the_request_columns_are_real_model_columns():
    models = {m._meta.db_table: m for m in django_apps.get_models()}
    for table, column in pc.REQUIRED_COLUMNS[LV7]:
        assert column in {f.column for f in models[table]._meta.concrete_fields}, (table, column)


def test_the_request_constraints_equal_the_models_check_and_plain_unique_constraints():
    from django.db.models import CheckConstraint, UniqueConstraint

    expected = set()
    for model in django_apps.get_app_config("leave").get_models():
        if model._meta.db_table not in REQUEST_TABLES:
            continue
        for c in model._meta.constraints:
            if isinstance(c, CheckConstraint) or (
                isinstance(c, UniqueConstraint) and c.condition is None
            ):
                expected.add((model._meta.db_table, c.name))
    assert set(pc.REQUIRED_CONSTRAINTS[LV7]) == expected and len(expected) == 28


def test_the_request_partial_indexes_equal_the_models_partial_unique_constraints():
    from django.db.models import UniqueConstraint

    partial = {}
    for table in REQUEST_TABLES:
        model = next(m for m in django_apps.get_models() if m._meta.db_table == table)
        partial.update(
            {
                c.name: (model, c)
                for c in model._meta.constraints
                if isinstance(c, UniqueConstraint) and c.condition is not None
            }
        )
    assert set(partial) == set(REQUEST_INDEXES)
    for name, (model, constraint) in partial.items():
        key, table, columns, _ = pc.REQUIRED_INDEXES[name]
        assert key == LV7 and table == model._meta.db_table
        assert (
            columns
            == "(" + ", ".join(model._meta.get_field(f).column for f in constraint.fields) + ")"
        )
    assert pc.REQUIRED_INDEXES["leave_esc_one_open"][3] == frozenset({"OPEN"})


def test_the_request_functions_and_triggers_equal_the_migration():
    forward = "\n".join(migration(LV7).REQUEST_FORWARD)
    for function in pc.REQUIRED_FUNCTIONS[LV7]:
        assert f"CREATE FUNCTION {function}()" in forward, function
    assert set(pc.REQUIRED_FUNCTIONS[LV7]) == {"leave_request_guard", "leave_request_day_guard"}
    assert set(pc.REQUIRED_TRIGGERS[LV7]) == {
        "leave_request_guard",
        "leave_request_day_guard",
        "leave_request_event_append_only",
        "leave_request_no_truncate",
        "leave_request_day_no_truncate",
        "leave_request_event_no_truncate",
        "leave_escalation_no_truncate",
    }


@pytest.mark.parametrize("index", REQUEST_INDEXES)
def test_a_missing_request_index_is_reported(index):
    catalog = full_catalog()
    del catalog["indexes"][index]
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert found == [("INDEX", f"leave.0007_leave_requests: index {index} is missing")]


@pytest.mark.parametrize(
    "index,definition,reason",
    [
        ("leave_esc_one_open", ESC_OPEN_DEF.split(" WHERE ")[0], "covers every row"),
        ("leave_esc_one_open", ESC_OPEN_DEF.replace("'OPEN'", "'RESOLVED'"), "covers ['RESOLVED']"),
        ("leave_esc_one_open", ESC_OPEN_DEF.replace("(request_id)", "(id)"), "key is not"),
        ("leave_esc_one_open", ESC_OPEN_DEF.replace("CREATE UNIQUE", "CREATE"), "not UNIQUE"),
        ("leave_reqevt_key_uniq", EVENT_KEY_DEF.split(" WHERE ")[0], "is not restricted"),
    ],
)
def test_a_wrong_request_index_definition_is_reported(index, definition, reason):
    catalog = full_catalog()
    catalog["indexes"][index] = (catalog["indexes"][index][0], definition)
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert [k for k, _ in found] == ["INDEX"] and reason in found[0][1], found


def test_the_request_triggers_are_covered_by_the_enabled_missing_and_definition_checks():
    catalog = full_catalog()
    for name, (table, function, tgtype) in pc.REQUIRED_TRIGGERS[LV7].items():
        catalog["triggers"][(table, name)] = ("D", function, tgtype)
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert [k for k, _ in found] == ["TRIGGER-DISABLED"] * 7
    catalog = full_catalog()
    catalog["triggers"].pop(("leave_request_day", "leave_request_day_guard"))
    assert [k for k, _ in pc.check_required_protections(set(ALL_APPLIED), catalog)] == ["TRIGGER"]
    catalog = full_catalog()
    catalog["triggers"][("leave_request_event", "leave_request_event_append_only")] = (
        "O",
        "leave_append_only",
        pc.ROW_IUD,
    )
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert [k for k, _ in found] == ["TRIGGER-DEFINITION"]


def test_a_complete_request_schema_is_ready_and_each_object_kind_is_reported():
    assert problems() == []
    catalog = full_catalog()
    catalog["tables"].discard("leave_escalation")
    catalog["permissions"].discard(("leave", "revoke_leave_request"))
    catalog["constraints"].discard(("leave_request_day", "leave_reqday_taken_chk"))
    catalog["functions"].discard("leave_request_guard")
    catalog["columns"].discard(("notification", "leave_request_id"))
    kinds = sorted(k for k, _ in pc.check_required_protections(set(ALL_APPLIED), catalog))
    assert kinds == ["COLUMN", "CONSTRAINT", "FUNCTION", "PERMISSION", "TABLE"]


# --- the read-only integrity checks and facts ---

INTEGRITY_NAMES = [
    "charged_day_without_reservation",
    "taken_day_without_consumption",
    "unreferenced_ledger_entry",
    "ended_day_not_consumed",
    "taken_before_day_end",
    "status_disagrees_with_days",
]


def test_every_integrity_query_is_a_plain_select_and_the_set_is_the_documented_one():
    assert set(pc.REQUEST_INTEGRITY_SQL) == set(INTEGRITY_NAMES)
    queries = [sql for _, sql in pc.REQUEST_INTEGRITY_SQL.values()] + [
        pc.OPEN_ESCALATIONS_SQL,
        pc.HR_MISMATCH_SQL,
        pc.PERMISSION_HOLDERS_SQL,
    ]
    for sql in queries:
        assert sql.startswith("SELECT")
        for word in ("INSERT", "UPDATE", "DELETE", "TRUNCATE", "ALTER", "DROP", "CREATE"):
            assert not re.search(rf"\b{word}\b", sql), (word, sql)
    ended = pc.REQUEST_INTEGRITY_SQL["ended_day_not_consumed"][1]
    taken = pc.REQUEST_INTEGRITY_SQL["taken_before_day_end"][1]
    assert "'Asia/Kolkata'" in ended and "d.leave_date <" in ended
    assert "'Asia/Kolkata'" in taken and "d.leave_date >=" in taken
    reference = pc.REQUEST_INTEGRITY_SQL["unreferenced_ledger_entry"][1]
    assert "source_type = 'LEAVE_REQUEST'" in reference
    for entry in ("reserve_entry_id", "consume_entry_id", "release_entry_id"):
        assert entry in reference
    assert "PARTIALLY_REVOKED" in pc.REQUEST_INTEGRITY_SQL["status_disagrees_with_days"][1]


@pytest.mark.parametrize("name", INTEGRITY_NAMES)
def test_each_integrity_gap_makes_the_run_not_ready(name):
    catalog = full_catalog()
    catalog["request_integrity"] = {name: [41, 42]}
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert [k for k, _ in found] == ["REQUEST-INTEGRITY"]
    text = found[0][1]
    assert pc.REQUEST_INTEGRITY_SQL[name][0] in text and "2 row(s)" in text and "[41, 42]" in text
    clean = full_catalog()
    clean["request_integrity"] = {n: [] for n in pc.REQUEST_INTEGRITY_SQL}
    assert pc.check_required_protections(set(ALL_APPLIED), clean) == []


def test_integrity_gaps_are_ignored_while_leave_0007_is_not_applied():
    catalog = full_catalog()
    catalog["request_integrity"] = {"taken_before_day_end": [1]}
    found = pc.check_required_protections(set(ALL_APPLIED - {LV7}), catalog)
    assert [k for k, _ in found] == ["MIGRATION"]


def facts(**over):
    base = {"open_escalations": 0, "hr_mismatch": (0, 0), "holders": {}}
    base.update(over)
    return base


def test_open_escalations_and_holders_are_facts_not_failures_by_themselves():
    held = {"view_leave_escalations": (1, 1), "resolve_leave_escalations": (1, 1)}
    for case in (
        facts(),
        facts(open_escalations=3, holders=held),
        facts(holders={"submit_leave_request": (4, 1)}, hr_mismatch=(2, 1)),
    ):
        catalog = full_catalog()
        catalog["request_facts"] = case
        assert pc.check_required_protections(set(ALL_APPLIED), catalog) == []


def test_zero_designated_viewers_is_a_problem_only_while_an_escalation_is_open():
    catalog = full_catalog()
    catalog["request_facts"] = facts(open_escalations=2, holders={"view_leave_escalations": (0, 0)})
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert [k for k, _ in found] == ["ESCALATION-AUTHORITY"]
    assert "2 escalation(s) are open" in found[0][1]
    catalog["request_facts"] = facts(holders={"view_leave_escalations": (0, 0)})
    assert pc.check_required_protections(set(ALL_APPLIED), catalog) == []


def test_the_printed_facts_state_the_operational_condition_and_the_expected_holders():
    text = "\n".join(pc.describe_request_facts(facts()))
    assert "open leave escalations: 0" in text
    assert "OPERATIONAL CONDITION: nobody is designated" in text
    assert "active users holding leave.view_leave_escalations: 0" in text
    assert "active users holding leave.resolve_leave_escalations: 0" in text
    assert "expected none until the separately approved grant" in text
    for code in pc.REQUEST_PERMISSION_CODES:
        assert f"{code}=0/0" in text
    held = "\n".join(
        pc.describe_request_facts(
            facts(
                hr_mismatch=(2, 1),
                holders={"view_leave_escalations": (2, 1), "revoke_leave_request": (1, 0)},
            )
        )
    )
    assert "active users holding leave.view_leave_escalations: 2" in held
    assert "department HR without the HR role: 2; HR role outside the HR department: 1" in held
    assert "revoke_leave_request=1/0" in held and "view_leave_escalations=2/1" in held


# --- Portfolio redesign phase 1: the Product Master migrations are REQUIRED ---------------------


def test_the_four_portfolio_migrations_are_required_listed_labelled_and_chained():
    for key in PORTFOLIO4:
        assert key in pc.REQUIRED_MIGRATIONS and key in pc.CHECKED_WHEN_APPLIED, key
        assert key in pc.NEW_MIGRATIONS and pc.ROUND_OF[key] == "Portfolio phase 1", key
    loader = MigrationLoader(None, load=False)
    loader.load_disk()
    for key in PORTFOLIO4:
        assert key in loader.disk_migrations, key
    assert PF1 in loader.disk_migrations[PF2].dependencies
    assert PF1 in loader.disk_migrations[PF4].dependencies


@pytest.mark.parametrize("key", PORTFOLIO4, ids=lambda k: f"{k[0]}.{k[1][:4]}")
def test_a_missing_portfolio_migration_is_the_only_problem_whatever_the_flags_say(key, settings):
    settings.PORTFOLIO_BASELINE_ENABLED = False  # flags OFF: still NOT READY
    settings.PORTFOLIO_CHANGES_ENABLED = False
    assert problems(applied=ALL_APPLIED - {key}) == [
        ("MIGRATION", f"{key[0]}.{key[1]} is not applied")
    ]


def test_a_missing_portfolio_migration_is_printed_as_not_ready(monkeypatch):
    result, text = _section(monkeypatch, applied=ALL_APPLIED - {PF3})
    assert [kind for kind, _ in result] == ["MIGRATION"]
    assert "NOT READY - MIGRATION: verification.0003_portfolio_category is not applied" in text
    assert "all required migrations are applied" not in text
    assert "Portfolio Phase 1" in text


def test_the_portfolio_tables_and_permission_are_real_model_metadata():
    models = _models_by_table()
    assert (
        set(pc.REQUIRED_TABLES[PF1])
        == {
            "portfolio_changes_product",
            "portfolio_changes_product_event",
        }
        <= set(models)
    )
    product = models["portfolio_changes_product"]._meta
    assert dict(product.permissions) and {c for c, _ in product.permissions} == {"manage_products"}
    assert pc.REQUIRED_PERMISSIONS[PF4] == (("portfolio_changes", "manage_products"),)
    assert product.app_label == "portfolio_changes"


def test_the_portfolio_constraints_and_index_equal_the_initial_migration():
    sql = migration(PF1).CHECKS
    named = re.findall(r"ADD CONSTRAINT\s+(\w+)", sql)
    assert len(named) == len(set(named)) == 11
    assert {name for _, name in pc.REQUIRED_CONSTRAINTS[PF1]} == set(named)
    tables = re.findall(r"ALTER TABLE\s+(\w+)", sql)
    assert set(tables) == {"portfolio_changes_product", "portfolio_changes_product_event"}
    index = re.findall(r"CREATE UNIQUE INDEX\s+(\w+)\s+ON\s+(\w+)\s+\(([^)]*)\)", sql)
    assert index == [
        (
            "portfolio_product_event_version_uniq",
            "portfolio_changes_product_event",
            "product_id, version",
        )
    ]
    assert pc.REQUIRED_INDEXES["portfolio_product_event_version_uniq"] == (
        PF1,
        "portfolio_changes_product_event",
        "(product_id, version)",
        frozenset(),
    )


def test_the_portfolio_functions_and_markers_equal_the_trigger_migration():
    forward = migration(PF2).FORWARD
    functions = set(re.findall(r"CREATE FUNCTION\s+(\w+)\(\)", forward))
    assert set(pc.REQUIRED_FUNCTIONS[PF2]) == functions
    assert len(functions) == 4
    for function, markers in pc.REQUIRED_FUNCTION_MARKERS[PF2].items():
        body = forward.split(f"CREATE FUNCTION {function}()")[1].split("END $$")[0]
        for marker in markers:
            assert marker in body, (function, marker)
    # every Portfolio protection - the TRUNCATE guards included - is in the newer-trigger report
    assert set(pc.REQUIRED_TRIGGERS[PF2]) == {
        n for n, key in pc.NEW_TRIGGERS.items() if n.startswith("portfolio_changes_") and key == PF2
    }


def test_the_after_trigger_type_is_21_and_the_truncate_type_is_34():
    spec = pc.REQUIRED_TRIGGERS[PF2]
    assert spec["portfolio_changes_product_event_writer"][2] == 21  # ROW + INSERT + UPDATE
    assert spec["portfolio_changes_product_guard"][2] == 31
    assert spec["portfolio_changes_product_event_guard"][2] == 31
    assert spec["portfolio_changes_product_no_truncate"][2] == 34
    assert spec["portfolio_changes_product_event_no_truncate"][2] == 34


def test_each_missing_portfolio_table_permission_constraint_and_index_is_reported():
    catalog = full_catalog()
    catalog["tables"] -= {"portfolio_changes_product_event"}
    catalog["permissions"].discard(("portfolio_changes", "manage_products"))
    catalog["constraints"].discard(("portfolio_changes_product", "portfolio_product_code_chk"))
    del catalog["indexes"]["portfolio_product_event_version_uniq"]
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert sorted(kind for kind, _ in found) == ["CONSTRAINT", "INDEX", "PERMISSION", "TABLE"]
    text = " ".join(t for _, t in found)
    assert (
        "portfolio_changes.0001_initial: table portfolio_changes_product_event is missing" in text
    )
    assert "accounts.0021_manage_products_permission: permission portfolio_changes" in text


@pytest.mark.parametrize(
    "bad,reason",
    [
        (PORTFOLIO_EVENT_DEF.replace("CREATE UNIQUE INDEX", "CREATE INDEX"), "not UNIQUE"),
        (PORTFOLIO_EVENT_DEF.replace("(product_id, version)", "(product_id)"), "key is not"),
        (PORTFOLIO_EVENT_DEF + " WHERE ((action)::text = 'CREATED'::text)", "covers"),
    ],
)
def test_a_wrong_portfolio_event_index_is_reported(bad, reason):
    catalog = full_catalog()
    catalog["indexes"]["portfolio_product_event_version_uniq"] = (
        "portfolio_changes_product_event",
        bad,
    )
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert [k for k, _ in found] == ["INDEX"] and reason in found[0][1]


@pytest.mark.parametrize("trigger", sorted(pc.REQUIRED_TRIGGERS[PF2]))
def test_every_portfolio_protection_trigger_must_exist_be_enabled_and_be_the_original(trigger):
    table, function, tgtype = pc.REQUIRED_TRIGGERS[PF2][trigger]
    catalog = full_catalog()
    del catalog["triggers"][(table, trigger)]
    assert [k for k, _ in pc.check_required_protections(set(ALL_APPLIED), catalog)] == ["TRIGGER"]
    catalog = full_catalog()
    catalog["triggers"][(table, trigger)] = ("D", function, tgtype)
    assert [k for k, _ in pc.check_required_protections(set(ALL_APPLIED), catalog)] == [
        "TRIGGER-DISABLED"
    ]
    catalog = full_catalog()
    catalog["triggers"][(table, trigger)] = ("O", "other_function", tgtype)
    assert [k for k, _ in pc.check_required_protections(set(ALL_APPLIED), catalog)] == [
        "TRIGGER-DEFINITION"
    ]


@pytest.mark.parametrize("function", sorted(pc.REQUIRED_FUNCTION_MARKERS[PF2]))
def test_an_old_portfolio_guard_without_the_per_operation_context_is_not_ready(function):
    catalog = full_catalog()
    catalog["function_sources"][function] = "BEGIN RETURN NEW; END"
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    # the marker check (secondary) AND the definition comparison (primary) both report it
    assert {k for k, _ in found} == {"FUNCTION-DEFINITION"} and len(found) == 2
    assert any(
        f"function {function}() is not the version this migration installs" in t for _, t in found
    )
    assert any(f"function {function}() does not match the definition" in t for _, t in found)


def test_a_missing_portfolio_function_is_reported():
    catalog = full_catalog()
    catalog["functions"].discard("portfolio_changes_no_truncate")
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert found == [
        (
            "FUNCTION",
            "portfolio_changes.0002_integrity_triggers: function "
            "portfolio_changes_no_truncate() is missing",
        )
    ]


# --- Portfolio holdings baseline, Phase 2A: the snapshot foundation is REQUIRED -----------------


def test_the_three_phase_2a_migrations_are_required_listed_labelled_and_chained():
    for key in PHOLD3:
        assert key in pc.REQUIRED_MIGRATIONS and key in pc.CHECKED_WHEN_APPLIED, key
        assert key in pc.NEW_MIGRATIONS and pc.ROUND_OF[key] == "Portfolio holdings 2A", key
    assert "portfolio_holdings" in pc.PROJECT_APPS
    loader = MigrationLoader(None, load=False)
    loader.load_disk()
    for key in PHOLD3:
        assert key in loader.disk_migrations, key
    assert PH1 in loader.disk_migrations[PH2].dependencies
    assert PF2 in loader.disk_migrations[PH1].dependencies  # the Product Master
    assert ("clients", "0008_one_terminal_decision_per_review") in loader.disk_migrations[
        PH1
    ].dependencies
    assert PH1 in loader.disk_migrations[PH3].dependencies
    assert ("accounts", "0021_manage_products_permission") in loader.disk_migrations[
        PH3
    ].dependencies


@pytest.mark.parametrize("key", PHOLD3, ids=lambda k: f"{k[0]}.{k[1][:4]}")
def test_a_missing_phase_2a_migration_is_the_only_problem_whatever_the_flags_say(key, settings):
    settings.PORTFOLIO_BASELINE_ENABLED = False  # flags OFF: still NOT READY
    settings.PORTFOLIO_CHANGES_ENABLED = False
    assert problems(applied=ALL_APPLIED - {key}) == [
        ("MIGRATION", f"{key[0]}.{key[1]} is not applied")
    ]


def _ph_models():
    from django.db import models as dj_models

    from apps.portfolio_holdings import models as ph_models

    # the eight models of migrations 0001 / 0002; the three of 0005 have their own list (PH6)
    later = {
        "SnapshotContentEvent",
        "MandateReferenceOwner",
        "SnapshotLegacyProvenance",
        # Package 2 (their own registry entries: PH7 / PH8)
        "HoldingPosition",
        "LedgerEntry",
        "HoldingsPosting",
        "SipMandate",
        "SipMandateMovement",
    }
    return [
        m
        for m in vars(ph_models).values()
        if isinstance(m, type)
        and issubclass(m, dj_models.Model)
        and m.__module__ == ph_models.__name__
        and m.__name__ not in later
    ]


def test_the_0005_tables_are_real_model_metadata_and_registered():
    from apps.portfolio_holdings import models as ph_models

    tables = {
        ph_models.SnapshotContentEvent._meta.db_table,
        ph_models.MandateReferenceOwner._meta.db_table,
        ph_models.SnapshotLegacyProvenance._meta.db_table,
    }
    assert set(pc.REQUIRED_TABLES[PH6]) == tables == set(pc.PH_AUTHORSHIP_TABLES)
    assert tables <= set(pc.NEW_TABLES)
    owner = {c.name for c in ph_models.MandateReferenceOwner._meta.constraints}
    assert ("portfolio_holdings_mandate_owner", "pholdings_mandate_owner_uniq") in (
        pc.REQUIRED_CONSTRAINTS[PH6]
    ) and owner == {"pholdings_mandate_owner_uniq"}
    assert "digest_version" in {f.column for f in ph_models.BaselineSnapshot._meta.concrete_fields}


def test_the_phase_2a_tables_and_permissions_are_real_model_metadata():
    from apps.portfolio_holdings.models import PilotClient

    tables = {m._meta.db_table for m in _ph_models()}
    assert set(pc.REQUIRED_TABLES[PH1]) == tables and len(tables) == 8
    assert set(pc.REQUIRED_TABLES[PH1]) <= set(pc.NEW_TABLES)
    codes = {c for c, _ in PilotClient._meta.permissions}
    assert (
        {code for _, code in pc.REQUIRED_PERMISSIONS[PH3]}
        == codes
        == {
            "approve_pilot_scope",
            "resolve_baseline_escalations",
        }
    )
    assert migration(PH3).ADDED == {
        "Admin": [
            "portfolio_holdings.approve_pilot_scope",
            "portfolio_holdings.resolve_baseline_escalations",
        ]
    }


def test_the_phase_2a_constraints_and_indexes_equal_the_migration_and_the_models():
    sql = migration(PH1).CHECKS
    checks = set(re.findall(r"ADD CONSTRAINT\s+(\w+)", sql))
    uniques = {
        (m._meta.db_table, c.name)
        for m in _ph_models()
        for c in m._meta.constraints
        if c.condition is None
    }
    partial = {
        c.name: c for m in _ph_models() for c in m._meta.constraints if c.condition is not None
    }
    spec = set(pc.REQUIRED_CONSTRAINTS[PH1])
    assert {name for _, name in spec} == checks | {name for _, name in uniques}
    assert uniques <= spec
    assert len(checks) == 29 and len(uniques) == 5
    # the table of each CHECK is the table of its ALTER TABLE statement
    for block in sql.split("ALTER TABLE")[1:]:
        table = block.split()[0]
        for name in re.findall(r"ADD CONSTRAINT\s+(\w+)", block):
            assert (table, name) in spec, (table, name)
    # the one-VERIFIED unique index was replaced by a deferred trigger in 0005 (see PH6)
    assert set(partial) == {"pholdings_snapshot_one_open"}
    for name, constraint in partial.items():
        key, table, columns, statuses = pc.REQUIRED_INDEXES[name]
        assert key == PH1 and table == "portfolio_holdings_snapshot" and columns == "(client_id)"
        value = constraint.condition.children[0][1]
        assert statuses == frozenset(value if isinstance(value, list) else [value])


def test_the_phase_2a_functions_markers_and_triggers_equal_the_migration():
    forward = migration(PH2).FORWARD
    functions = set(re.findall(r"CREATE FUNCTION\s+(\w+)\(", forward))
    assert set(pc.REQUIRED_FUNCTIONS[PH2]) == functions and len(functions) == 14
    for function, markers in pc.REQUIRED_FUNCTION_MARKERS[PH2].items():
        body = forward.split(f"CREATE FUNCTION {function}(")[1].split("END $$")[0]
        for marker in markers:
            assert marker in body, (function, marker)
    names = set(pc.REQUIRED_TRIGGERS[PH2])
    assert names == {
        n
        for n, key in pc.NEW_TRIGGERS.items()
        if n.startswith("portfolio_holdings_") and key == PH2
    }
    assert (
        len(names) == 18 and set(pc.PH_GUARDS) | {f"{t}_no_truncate" for t in pc.PH_TABLES} == names
    )
    spec = pc.REQUIRED_TRIGGERS[PH2]
    assert spec["portfolio_holdings_snapshot_completeness"][2] == 21  # AFTER INSERT OR UPDATE ROW
    assert spec["portfolio_holdings_pilot_guard"][2] == 27  # BEFORE UPDATE OR DELETE ROW
    assert spec["portfolio_holdings_import_batch_no_delete"][2] == 11  # BEFORE DELETE ROW


def test_each_missing_phase_2a_object_kind_is_reported():
    catalog = full_catalog()
    catalog["tables"] -= {"portfolio_holdings_snapshot_evidence"}
    catalog["permissions"].discard(("portfolio_holdings", "approve_pilot_scope"))
    catalog["constraints"].discard(("portfolio_holdings_snapshot", "pholdings_snapshot_state_chk"))
    del catalog["indexes"]["pholdings_snapshot_one_open"]
    catalog["functions"].discard("portfolio_holdings_check_actor")
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert sorted(kind for kind, _ in found) == [
        "CONSTRAINT",
        "FUNCTION",
        "INDEX",
        "PERMISSION",
        "TABLE",
    ]


@pytest.mark.parametrize(
    "bad,reason",
    [
        (ONE_OPEN_DEF.replace("CREATE UNIQUE INDEX", "CREATE INDEX"), "not UNIQUE"),
        (ONE_OPEN_DEF.replace(", 'PENDING'::character varying", ""), "covers ['DRAFT']"),
        (ONE_OPEN_DEF.replace("(client_id)", "(id)"), "key is not (client_id)"),
        (ONE_OPEN_DEF.split(" WHERE ")[0], "covers every row"),
    ],
)
def test_a_wrong_open_snapshot_index_is_reported(bad, reason):
    catalog = full_catalog()
    catalog["indexes"]["pholdings_snapshot_one_open"] = ("portfolio_holdings_snapshot", bad)
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert [k for k, _ in found] == ["INDEX"] and reason in found[0][1]


@pytest.mark.parametrize("trigger", sorted(pc.REQUIRED_TRIGGERS[PH2]))
def test_every_phase_2a_trigger_must_exist_be_enabled_and_be_the_original(trigger):
    table, function, tgtype = pc.REQUIRED_TRIGGERS[PH2][trigger]
    catalog = full_catalog()
    del catalog["triggers"][(table, trigger)]
    assert [k for k, _ in pc.check_required_protections(set(ALL_APPLIED), catalog)] == ["TRIGGER"]
    catalog = full_catalog()
    catalog["triggers"][(table, trigger)] = ("D", function, tgtype)
    assert [k for k, _ in pc.check_required_protections(set(ALL_APPLIED), catalog)] == [
        "TRIGGER-DISABLED"
    ]
    catalog = full_catalog()
    catalog["triggers"][(table, trigger)] = ("O", "other_function", tgtype)
    assert [k for k, _ in pc.check_required_protections(set(ALL_APPLIED), catalog)] == [
        "TRIGGER-DEFINITION"
    ]


@pytest.mark.parametrize("function", sorted(pc.REQUIRED_FUNCTION_MARKERS[PH2]))
def test_an_old_phase_2a_function_without_its_markers_is_not_ready(function):
    catalog = full_catalog()
    catalog["function_sources"][function] = "BEGIN RETURN NEW; END"
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    # the marker check (secondary) AND the definition comparison (primary) both report it
    assert {k for k, _ in found} == {"FUNCTION-DEFINITION"} and len(found) == 2
    assert any(
        f"function {function}() is not the version this migration installs" in t for _, t in found
    )
    assert any(f"function {function}() does not match the definition" in t for _, t in found)


# --- D-13: function-definition integrity (normalized comparison primary, markers secondary)
# -------------

PORTFOLIO_APPS = ("portfolio_changes", "portfolio_holdings", "portfolio_review_kra")


def test_every_history_entry_resolves_to_a_real_function_body_in_its_migration():
    for function, history in pc.FUNCTION_HISTORY.items():
        assert history, function
        for key, attribute in history:
            assert key in pc.REQUIRED_MIGRATIONS, (function, key)
            body = pc.expected_function_body(key, attribute, function)  # raises when absent
            assert body and "$$" not in body, (function, key)


def test_the_history_is_in_migration_order_and_names_the_latest_definition_last():
    order = [k for k in pc.REQUIRED_MIGRATIONS]
    for function, history in pc.FUNCTION_HISTORY.items():
        keys = [key for key, _ in history]
        assert keys == sorted(keys, key=order.index), function
    assert pc.FUNCTION_HISTORY["portfolio_changes_product_guard"][-1][0] == PF5
    assert pc.FUNCTION_HISTORY["portfolio_holdings_snapshot_guard"][-1][0] == PH6
    assert pc.FUNCTION_HISTORY["portfolio_holdings_snapshot_digest"][-1][0] == PH5


def test_every_function_the_portfolio_migrations_create_is_in_the_history():
    """No function can be added by a Portfolio migration without D-13 covering it."""
    created = set()
    loader = MigrationLoader(None, load=False)
    loader.load_disk()
    for app, name in loader.disk_migrations:
        if app not in PORTFOLIO_APPS:
            continue
        module = importlib.import_module(f"apps.{app}.migrations.{name}")
        for attribute in (
            "FORWARD",
            "NEW_FUNCTIONS",
            "NEW_TRIGGERS",
            "DIGEST_V2",
            "DISPATCHER",
            "DIGEST_V1",
            "GUARD_FUNCTION",
            "GUARD_NEW",
            "LINE_NEW",
            "LOT_NEW",
            "MANDATE_NEW",
            "EVIDENCE_NEW",
        ):
            text = getattr(module, attribute, None)
            if isinstance(text, str):
                created |= set(re.findall(r"CREATE (?:OR REPLACE )?FUNCTION\s+(\w+)\s*\(", text))
    # the history backfill of 0008 creates and drops one transient function inside the migration
    created.discard("portfolio_holdings_post_queue_run")
    assert created == set(pc.FUNCTION_HISTORY), created ^ set(pc.FUNCTION_HISTORY)


def test_normalization_ignores_comments_and_whitespace_only():
    base = "BEGIN\n  IF a THEN -- explain\n    RETURN 1;\n  END IF;\nEND"
    assert pc.normalize_function_source(base) == pc.normalize_function_source(
        "BEGIN IF a THEN RETURN 1; END IF; END"
    )
    assert pc.normalize_function_source(base) != pc.normalize_function_source(
        "BEGIN IF b THEN RETURN 1; END IF; END"
    )


def test_the_live_text_of_every_function_is_accepted():
    assert problems() == []


@pytest.mark.parametrize("function", sorted(pc.FUNCTION_HISTORY))
def test_a_function_whose_body_was_changed_is_reported_as_the_one_problem(function):
    catalog = full_catalog()
    catalog["function_sources"][function] += " PERFORM 1;"
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    kinds = [kind for kind, _ in found]
    assert "FUNCTION-DEFINITION" in kinds
    assert any(function in text and "does not match" in text for _, text in found)


def test_a_weakened_function_that_still_contains_the_marker_text_is_caught():
    """REGRESSION: the marker check alone accepts a function whose guard was removed as long as the
    marker text is still somewhere in its source. The definition comparison does not."""
    function = "portfolio_holdings_snapshot_guard"
    marker = pc.REQUIRED_FUNCTION_MARKERS[PH2][function][0]
    live = pc.expected_function_definition(function, ALL_APPLIED)[1]
    weakened = live.replace(
        "IF portfolio_holdings_in_independence_set(OLD.id, v_actor) THEN", "IF FALSE THEN"
    )
    assert weakened != live and marker in weakened  # it still carries the marker text
    catalog = full_catalog()
    catalog["function_sources"][function] = weakened
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert [kind for kind, _ in found] == ["FUNCTION-DEFINITION"]  # the marker check did NOT fire
    assert "does not match the definition" in found[0][1]


def test_an_older_version_of_a_function_is_reported_after_a_later_migration_is_applied():
    """The 0002 snapshot guard (pilot required, no independence set) is live while 0005 is
    applied."""
    function = "portfolio_holdings_snapshot_guard"
    older = pc.function_body(migration(PH2).FORWARD, function)
    catalog = full_catalog()
    catalog["function_sources"][function] = older
    found = pc.check_required_protections(set(ALL_APPLIED), catalog)
    assert [kind for kind, _ in found] == ["FUNCTION-DEFINITION"]
    assert PH6[1] in found[0][1]  # blamed on the migration that should have last defined it


def test_the_expected_definition_follows_the_latest_applied_migration():
    function = "portfolio_holdings_snapshot_guard"
    for applied_keys, latest in (
        ({PH2}, PH2),
        ({PH2, PH4}, PH4),
        ({PH2, PH4, PH5}, PH5),
        ({PH2, PH4, PH5, PH6}, PH6),
    ):
        assert pc.expected_function_definition(function, applied_keys)[0] == latest
    assert pc.expected_function_definition(function, set()) is None


# --- Package 2 (Nov 2026): the registry equals the models and the migrations
# ---------------------------


def test_the_package_2_tables_constraints_and_indexes_are_registered_from_the_models():
    from apps.portfolio_holdings import models as ph_models

    ledger = {
        m._meta.db_table
        for m in (ph_models.HoldingPosition, ph_models.LedgerEntry, ph_models.HoldingsPosting)
    }
    sip = {m._meta.db_table for m in (ph_models.SipMandate, ph_models.SipMandateMovement)}
    assert set(pc.REQUIRED_TABLES[PH7]) == ledger and set(pc.REQUIRED_TABLES[PH8]) == sip
    # the holding-lot table of the first design does not exist: the model is product-level
    assert not hasattr(ph_models, "HoldingLot")
    named = {
        name
        for cons in (pc.REQUIRED_CONSTRAINTS[PH7], pc.REQUIRED_CONSTRAINTS[PH8])
        for _, name in cons
    }
    for model in (ph_models.HoldingPosition, ph_models.SipMandateMovement):
        for constraint in model._meta.constraints:
            assert constraint.name in named or constraint.name in pc.REQUIRED_INDEXES, (
                constraint.name
            )
    opening = [c for c in ph_models.LedgerEntry._meta.constraints][0]
    assert opening.name in pc.REQUIRED_INDEXES and opening.name in pc.REQUIRED_INDEX_WHERE
    checks = set(
        re.findall(r"ADD CONSTRAINT\s+(\w+)", migration(PH7).FORWARD + migration(PH8).FORWARD)
    )
    assert checks - {"pholdings_line_missing_amount_chk"} <= named | {
        "pholdings_posting_provenance_chk"
    }
    assert (
        "portfolio_holdings_snapshot_line",
        "pholdings_line_missing_amount_chk",
    ) in pc.REQUIRED_CONSTRAINTS[PH7]


def test_the_package_2_functions_are_in_the_definition_history():
    for key in (PH7, PH8, PH9):
        for function in pc.REQUIRED_FUNCTIONS[key]:
            assert function in pc.FUNCTION_HISTORY, function
