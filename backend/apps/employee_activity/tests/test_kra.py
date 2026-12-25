"""KRA figures are the engine's own, up to the engine's own cut-off, on screen and in Excel."""
# ruff: noqa: F811  (the shared fixtures are imported, then requested by name)

from datetime import date
from decimal import Decimal

import pytest

from apps.accounts import roles
from apps.clients.models import Client
from apps.crm.models import BusinessTransaction, ProductCategory
from apps.crm.tests.test_rm_daily_tracker import active, at, ist, people  # noqa: F401
from apps.performance import kra_preview
from apps.performance.models import CalculationModel, MonthlyPerformance

from .support import facts, get, table, workbook

pytestmark = pytest.mark.django_db
EARLY = {"date_from": "2026-12-01", "date_to": "2026-12-02"}


@pytest.fixture
def sip(active):
    rm = active["rm"]
    client = Client.objects.create(
        client_code="CFS-90001",
        name="Synthetic Client",
        mobile_raw="9800000001",
        mobile_normalized="+919800000001",
        assigned_rm=rm,
        onboarded_at=ist(2026, 11, 1, 10, 0),
        created_by=rm.user,
    )

    def _add(day, amount):
        return BusinessTransaction.objects.create(
            client=client,
            evidence_ref="RTA statement",
            rm=rm,
            submitted_by=rm.user,
            product_category=ProductCategory.objects.filter(kpi_bucket="SIP").first(),
            transaction_date=date(2026, 12, day),
            amount=Decimal(amount),
            annualized_amount=Decimal(amount),
            external_ref=f"FOLIO-{day}",
            status="VERIFIED",
            verified_by=active["boss"],
            verified_at=ist(2026, 12, day, 12, 0),
        )

    return _add


@pytest.fixture
def watcher(client_for, make_user):
    """Sign in inside the frozen time, or the session would already have expired."""
    user = make_user(roles.ADMIN, email="kra-watcher@example.com")
    return lambda: client_for(user)


def line_of(body, code="RM_R01"):
    return next(x for x in body["lines"] if x["code"] == code)


def test_actuals_run_to_the_cut_off_and_not_to_the_to_date(active, sip, admin_api):
    rm, url = active["rm"], f"{active['rm'].pk}/kra/"
    sip(1, "10000")
    sip(15, "20000")
    with at(2026, 12, 20, 20, 0):
        body = get(admin_api, url, **EARLY)
        engine = kra_preview.month_preview(rm, 2026, 12)
        sheet = workbook(admin_api, rm, **EARLY)["KRA Dec 2026"]
    line = line_of(body)
    # the sale of the 15th is after the To date (the 2nd) and is included: the screen must say so
    assert line["actual"] == 30000 and body["provisional"] is True
    assert body["cutoff_date"] == "2026-12-20"
    # target, target so far and achievement are the engine's numbers, untouched
    own = next(x for x in engine["lines"] if x["kpi"] == "RM_R01")
    assert line["achievement_pct"] == float(own["achievement_pct"])
    assert line["target_to_date"] == float(own["target"]["effective"])
    assert line["achievement_pct"] == pytest.approx(100 * 30000 / line["target_to_date"], abs=0.01)

    head = facts(sheet)
    assert head["Selected dates"] == "01 Dec 2026 to 02 Dec 2026"
    assert head["Actuals calculated through"] == "20 Dec 2026"
    assert head["KRA plan"] == body["plan"] and "provisional" in head["KRA status"]
    assert "do not stop at the selected To date" in head["Note"]
    assert head["Official total"] == "-"
    exported = next(r for r in table(sheet) if r["KPI"] == "RM_R01")
    assert float(exported["Actual"]) == 30000


def test_a_past_month_is_cut_off_at_its_last_day(active, sip, watcher):
    sip(31, "5000")
    with at(2027, 1, 10, 12, 0):
        body = get(watcher(), f"{active['rm'].pk}/kra/", **EARLY)
    assert (body["cutoff_date"], body["provisional"]) == ("2026-12-31", False)
    assert line_of(body)["actual"] == 5000


def test_the_first_minute_of_a_day_already_belongs_to_that_day(active, admin_api):
    with at(2026, 12, 20, 0, 1):
        body = get(admin_api, f"{active['rm'].pk}/kra/", **EARLY)
    assert body["cutoff_date"] == "2026-12-20"


def test_the_official_total_is_read_and_exported(active, watcher):
    rm = active["rm"]
    MonthlyPerformance.objects.create(
        employee=rm,
        year=2026,
        month=12,
        calculation_model=CalculationModel.KRA_POINTS,
        final_total=Decimal("7.50"),
        max_points_applicable=Decimal("10.00"),
        band_name="Good",
        period_start=date(2026, 12, 1),
        period_end=date(2026, 12, 31),
        cutoff_at=ist(2027, 1, 1, 0, 0),
    )
    with at(2027, 1, 10, 12, 0):
        api = watcher()
        body = get(api, f"{rm.pk}/kra/", **EARLY)
        head = facts(workbook(api, rm, **EARLY)["KRA Dec 2026"])
    assert body["official"]["final_total"] == 7.5
    assert head["KRA status"] == f"Official: {body['official']['status']}"
    assert [float(head[k]) for k in ("Official total", "Official maximum")] == [7.5, 10]
    assert head["Official band"] == "Good"
    assert body["official"]["cutoff_date"] == "2026-12-31"
    assert head["Official score covers through"] == "31 Dec 2026"
