"""The app is registered, its tables are the documented ones, and its product list cannot drift
from the Flow Report's investment categories."""

from django.apps import apps as django_apps

from apps.crm.flows import INVESTMENT_CATEGORIES
from apps.redemptions.constants import REDEEMABLE_CATEGORIES
from apps.redemptions.transitions import (
    EXECUTION_TRANSITIONS,
    REQUEST_TRANSITIONS,
    RESERVING_EXECUTION_STATUSES,
)


def test_redeemable_categories_equal_the_flow_report_investment_categories():
    assert set(REDEEMABLE_CATEGORIES) == set(INVESTMENT_CATEGORIES)


def test_the_tables_exist_under_the_documented_names():
    models = {
        m._meta.model_name: m._meta.db_table
        for m in django_apps.get_app_config("redemptions").get_models()
    }
    assert models == {
        "redemptionrequest": "redemptions_request",
        "redemptionexecution": "redemptions_execution",
        "redemptionrequestevent": "redemptions_request_event",
        "redemptionexecutionevent": "redemptions_execution_event",
        # Phase 5, step 1 (migration 0004)
        "portfolioupdateobligation": "redemptions_pu_obligation",
        "portfolioupdateitem": "redemptions_pu_item",
        "portfolioupdateitemdeclaration": "redemptions_pu_declaration",
        "portfolioupdateevent": "redemptions_pu_event",
    }


def test_the_transition_tables_have_no_way_out_of_terminal_states():
    for terminal in ("REJECTED", "CANCELLED", "CLOSED"):
        assert REQUEST_TRANSITIONS[terminal] == ()
    for terminal in ("REJECTED", "VOIDED"):
        assert EXECUTION_TRANSITIONS[terminal] == ()
    assert "REVERSED" not in str(REQUEST_TRANSITIONS) + str(EXECUTION_TRANSITIONS)
    assert RESERVING_EXECUTION_STATUSES == ("RECORDED", "VERIFIED")
