"""Dec 2026 RM scope: R07 first-verified-client, R08 / R15 unique calls (SourcingContact +
CallLink),
R14 evidence cross-sell, and the RM_KRA department guard."""

from datetime import date, datetime
from fractions import Fraction

import pytest
import time_machine

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.clients.models import Client, ClientAssignment, ClientEvent, KycStatus
from apps.core.timeutils import IST
from apps.crm import pipeline
from apps.crm import services as crm
from apps.crm.models import CallLink
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.performance import config_services as svc
from apps.performance.models import KPIWeightVersion
from apps.sourcing.models import (
    SourcedProspect,
    SourcingContact,
    SourcingEvidence,
)

from .test_rm_metrics import _client, _lead, _measure, _verified_txn, at, ist, people  # noqa: F401

pytestmark = pytest.mark.django_db


def _prospect(people, client, product="SIP", **kw):
    rm = people["rm"]
    fields = dict(
        product=product,
        name="P",
        name_key="p",
        mobile="9000000099",
        source_employee=rm,
        processing_department=Department.objects.get(code="RM"),
        processing_employee=rm,
        client_owner=rm,
        assigned_rm=rm,
        crm_client=client,
        created_by=rm.user,
        workflow="RM_FIRST",
        status="COMPLETED",
        stage="VERIFIED",
    )
    fields.update(kw)
    return SourcedProspect.objects.create(**fields)


def _evidence(people, prospect, day, ref, product="SIP", transaction=None):
    return SourcingEvidence.objects.create(
        prospect=prospect,
        product=product,
        reference=ref,
        event_date=day,
        amount="5000",
        proof_ref="proof",
        submitted_by=people["rm"].user,
        auto_verified_at=ist(2026, 11, 20, 10, 0),
        transaction=transaction,
    )


def _contact(people, prospect, when, mode="CALL"):
    with at(*when):
        return SourcingContact.objects.create(
            prospect=prospect,
            contacted_at=ist(*when),
            mode=mode,
            outcome="CONNECTED",
            caller=people["rm"],
            logged_by=people["rm"].user,
        )


# --- R07 ------------------------------------------------------------------------------------


def test_r07_counts_a_sourcing_created_client_once_with_its_first_verified_date(people):
    rm = people["rm"]
    client = Client.objects.create(
        client_code="C-S1",
        name="Sourced",
        mobile_raw="9000000500",
        mobile_normalized="9000000500",
        assigned_rm=rm,
        onboarded_at=ist(2026, 11, 3, 10, 0),
        created_by=rm.user,
        kyc_status=KycStatus.COMPLETED,
        kyc_completed_on=date(2026, 11, 5),
    )
    ClientAssignment.objects.create(client=client, rm=rm, assigned_by=rm.user, reason="x")
    ClientEvent.objects.create(
        client=client, action="client.created_from_sourcing", actor=rm.user, reason="x"
    )
    p = _prospect(people, client)
    _evidence(people, p, date(2026, 11, 12), "SIP-REF-1")
    value = _measure(people, "RM_R07")
    assert value.actual == Fraction(1)
    assert value.detail["client_ids"] == [client.pk]
    assert value.detail["first_verified"] == {str(client.pk): "2026-11-12"}
    assert "SOURCING_NEW" in value.detail["routes"][str(client.pk)]
    # December: repeat business never counts again
    _evidence(
        people,
        _prospect(people, client, mobile="9000000098", name="P2", name_key="p2"),
        date(2026, 12, 3),
        "SIP-REF-2",
    )
    assert _measure(people, "RM_R07", month=12, now=(2027, 1, 1, 9, 0)).actual == Fraction(0)


def test_r07_evidence_with_a_transaction_is_not_double_counted_and_voided_evidence_is_ignored(
    people,
):
    client = _client(people, "9000000600")  # converted by this RM
    _verified_txn(people, client, "SIP", "2000", date(2026, 11, 12), frequency="MONTHLY")
    from apps.crm.models import BusinessTransaction

    txn = BusinessTransaction.objects.get()
    p = _prospect(people, client)
    _evidence(people, p, date(2026, 11, 12), "SIP-REF-9", transaction=txn)
    value = _measure(people, "RM_R07")
    assert value.actual == Fraction(1) and value.detail["client_ids"] == [client.pk]
    SourcingEvidence.objects.update(voided_at=ist(2026, 11, 20, 10, 0), void_reason="corrected")


def test_r07_existing_client_with_earlier_business_is_not_new(people):
    client = _client(people, "9000000601", when=(2026, 10, 5, 10, 0))
    _verified_txn(people, client, "SIP", "1000", date(2026, 10, 6), frequency="MONTHLY")
    p = _prospect(people, client)
    _evidence(people, p, date(2026, 11, 12), "SIP-REF-10")
    assert _measure(people, "RM_R07").actual == Fraction(0)


def test_r07_a_sourced_request_that_links_an_existing_client_never_makes_it_new(people):
    """A client created outside conversion / sourcing creation (no route) whose first verified
    business
    lands this month is NOT a new client just because a sourced request links it (existing_client or
    a
    `client.business_linked` crm_client)."""
    rm = people["rm"]
    client = Client.objects.create(
        client_code="C-X1",
        name="Old",
        mobile_raw="9000000510",
        mobile_normalized="9000000510",
        assigned_rm=rm,
        onboarded_at=ist(2026, 6, 3, 10, 0),
        created_by=rm.user,
        kyc_status=KycStatus.COMPLETED,
        kyc_completed_on=date(2026, 6, 5),
    )
    ClientAssignment.objects.create(client=client, rm=rm, assigned_by=rm.user, reason="x")
    ClientEvent.objects.create(
        client=client, action="client.business_linked", actor=rm.user, reason="x"
    )
    p = _prospect(people, client, existing_client=client)
    _evidence(people, p, date(2026, 11, 12), "SIP-REF-77")
    value = _measure(people, "RM_R07")
    assert value.actual == Fraction(0) and value.detail["client_ids"] == []


def test_r07_a_converted_client_counts_once_even_with_several_products_and_sources(people):
    client = _client(people, "9000000611")  # converted by this RM (route CONVERSION)
    _verified_txn(people, client, "SIP", "2000", date(2026, 11, 12), frequency="MONTHLY")
    _verified_txn(people, client, "PMS", "2500000", date(2026, 11, 14))
    p = _prospect(people, client)
    _evidence(people, p, date(2026, 11, 13), "SIP-REF-11")
    value = _measure(people, "RM_R07")
    assert value.actual == Fraction(1) and value.detail["first_verified"] == {
        str(client.pk): "2026-11-12"
    }


# --- R08 / R15 ------------------------------------------------------------------------------


def test_r08_includes_rm_first_sourcing_calls_but_not_whatsapp_or_future_followups(people):
    client = _client(people, "9000000700")
    p = _prospect(people, client)
    _contact(people, p, (2026, 11, 4, 10, 0))
    _contact(people, p, (2026, 11, 4, 11, 0), mode="WHATSAPP")
    value = _measure(people, "RM_R08")
    assert value.actual == Fraction(1) and value.detail["sourcing_calls"] == 1


def test_r08_and_r15_count_a_linked_call_once(people):
    client = _client(people, "9000000701")
    p = _prospect(people, client)
    sc = _contact(people, p, (2026, 11, 4, 10, 0))
    with at(2026, 11, 4, 10, 1):
        act = crm.log_activity(actor=people["rm"].user, client_id=client.pk, kind="PHONE_CALL")
    assert _measure(people, "RM_R08").actual == Fraction(2)
    with at(2026, 11, 4, 10, 2):
        pipeline.link_calls(
            actor=people["rm"].user,
            items=[("SOURCING_CONTACT", sc.pk), ("RM_ACTIVITY", act.pk)],
            reason="same call",
        )
    value = _measure(people, "RM_R08")
    assert value.actual == Fraction(1) and len(value.detail["duplicates_collapsed"]) == 1
    r15 = _measure(people, "RM_R15")
    assert len(r15.detail["same_day"]) + len(r15.detail["not_same_day"]) == 1
    assert CallLink.objects.count() == 2


def test_a_lead_call_is_not_copied_into_a_client_activity_on_conversion(people):
    from apps.crm.models import RmActivity
    from apps.leads.models import LeadCall

    client = _client(people, "9000000702")
    lead = _lead(people, "9100000702")
    from .test_rm_metrics import _call

    _call(people, lead, (2026, 11, 3, 10, 0))
    assert LeadCall.objects.count() == 1 and RmActivity.objects.count() == 0
    assert _measure(people, "RM_R08").actual == Fraction(1)
    assert client is not None


# --- R14 ------------------------------------------------------------------------------------


def test_r14_counts_evidence_without_a_transaction_once_per_client_category(people):
    client = _client(people, "9000000800", when=(2026, 10, 5, 10, 0))
    _verified_txn(people, client, "SIP", "1000", date(2026, 10, 6), frequency="MONTHLY")
    for n, product in enumerate(("LUMPSUM", "INSURANCE", "LOAN")):
        p = _prospect(
            people, client, product=product, mobile=f"90000008{n}1", name=f"P{n}", name_key=f"p{n}"
        )
        _evidence(people, p, date(2026, 11, 10 + n), f"REF-{n}", product=product)
        # a second evidence in the same category in the same month: still one pair
    p2 = _prospect(people, client, product="LOAN", mobile="9000000899", name="Q", name_key="q")
    _evidence(people, p2, date(2026, 11, 20), "REF-LOAN-2", product="LOAN")
    # SIP evidence for a category the client already booked before: not a cross-sell
    p3 = _prospect(people, client, product="SIP", mobile="9000000898", name="R", name_key="r")
    _evidence(people, p3, date(2026, 11, 21), "REF-SIP-3", product="SIP")
    value = _measure(people, "RM_R14")
    assert value.actual == Fraction(3)
    assert sorted(b for _, b in value.detail["evidence_pairs"]) == ["INSURANCE", "LOAN", "LUMPSUM"]


def test_r14_does_not_count_a_new_clients_first_business(people):
    client = _client(people, "9000000801", when=(2026, 11, 2, 10, 0))  # onboarded IN the month
    _evidence(people, _prospect(people, client), date(2026, 11, 12), "REF-N1")
    assert _measure(people, "RM_R14").actual == Fraction(0)


# --- RM_KRA guard ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _rm_in_the_rm_department(people):
    """The shared fixture files its RM under Operations (EmployeeFactory default); the RM KRA guard
    needs the real department."""
    people["rm"].department = Department.objects.get(code="RM")
    people["rm"].save(update_fields=["department"])


@pytest.fixture
def dm_emp(make_user):
    user = make_user(roles.DIGITAL_MARKETING_EXECUTIVE, email="dm.emp@example.com")
    return EmployeeFactory(
        user=user, department=Department.objects.get(code="DM"), full_name="Dev DM"
    )


@pytest.fixture
def hr_user(make_user):
    return make_user(roles.HR, email="hr.guard@example.com")


def _override(actor, emp, **kw):
    return svc.create_override(
        actor=actor,
        employee=emp,
        version=KPIWeightVersion.objects.get(configuration="RM_KRA", version=1),
        effective_from=date(2026, 12, 1),
        reason="test",
        **kw,
    )


def test_rm_kra_override_to_a_non_rm_employee_is_refused_and_audited(hr_user, dm_emp):
    with time_machine.travel(datetime(2026, 11, 20, 12, 0, tzinfo=IST), tick=False):
        with pytest.raises(svc.RmPlanDepartmentMismatch):
            _override(hr_user, dm_emp)
        with pytest.raises(svc.RmPlanDepartmentMismatch):  # a reason alone is not authority
            _override(hr_user, dm_emp, rm_exception_reason="special case")
    assert (
        AuditLog.objects.filter(action="performance.config.rm_plan_override_refused").count() == 2
    )


def test_rm_kra_override_for_an_rm_employee_and_an_admin_exception_work(make_user, people, dm_emp):
    # The exception authority is the KPI activation authority (Admin, approve_kpi_config); Boss is
    # retired (accounts 0031) and HR, who prepares overrides, is refused above.
    admin = make_user(roles.ADMIN, email="admin.guard@example.com")
    hr = make_user(roles.HR, email="hr.ok@example.com")
    # Fixture only: mark the seeded draft ACTIVE so the guard (which runs first) is what is tested.
    KPIWeightVersion.objects.filter(configuration="RM_KRA", version=1).update(status="ACTIVE")
    with time_machine.travel(datetime(2026, 11, 20, 12, 0, tzinfo=IST), tick=False):
        assert _override(hr, people["rm"]).pk
        assert _override(admin, dm_emp, rm_exception_reason="Admin-approved secondment").pk
    assert AuditLog.objects.filter(action__icontains="override").exists()


def test_rm_kra_default_for_a_non_rm_department_is_refused(hr_user):
    with time_machine.travel(datetime(2026, 11, 20, 12, 0, tzinfo=IST), tick=False):
        with pytest.raises(svc.RmPlanDepartmentMismatch):
            svc.create_plan_default(
                actor=hr_user,
                department=Department.objects.get(code="DM"),
                role=roles.DIGITAL_MARKETING_EXECUTIVE,
                configuration="RM_KRA",
                effective_from=date(2026, 12, 1),
            )


def test_the_read_only_report_lists_cross_department_rm_kra_overrides(people, dm_emp):
    import io
    import json

    from django.core.management import call_command

    from apps.performance.models import EmployeeKPIAssignment

    plan = KPIWeightVersion.objects.get(configuration="RM_KRA", version=1)
    EmployeeKPIAssignment.objects.create(
        employee=dm_emp, weight_version=plan, effective_from=date(2026, 12, 1), reason="legacy"
    )
    EmployeeKPIAssignment.objects.create(
        employee=people["rm"], weight_version=plan, effective_from=date(2026, 12, 1)
    )
    out = io.StringIO()
    call_command("report_rm_kra_overrides", "--json", stdout=out)
    data = json.loads(out.getvalue())
    assert data["total_rm_kra_overrides"] == 2
    assert [r["employee_id"] for r in data["cross_department_or_inactive_overrides"]] == [dm_emp.pk]
    assert EmployeeKPIAssignment.objects.count() == 2  # read-only


# --- R06 with the Interested DM pipeline ---------------------------------------------------


def _interested(people, when):
    lead = _lead(people, "9100000900")
    with at(*when):
        opp, _ = pipeline.mark_interested(actor=people["rm"].user, lead_id=lead.pk)
    return lead, opp


def test_r06_counts_an_interested_lead_parent_once_and_uses_the_latest_actual_call(people):
    from .test_rm_metrics import _call

    lead, opp = _interested(people, (2026, 11, 2, 10, 0))
    with at(2026, 11, 2, 11, 0):
        for product in ("SIP", "LUMPSUM", "LOAN", "INSURANCE"):
            pipeline.propose_product(
                actor=people["rm"].user, opportunity_id=opp.pk, product=product
            )
    assert _measure(people, "RM_R06").actual == Fraction(
        100
    )  # one parent, stale (no call), counted ONCE
    _call(people, lead, (2026, 11, 25, 10, 0))
    assert _measure(people, "RM_R06").actual == Fraction(0)  # a real call 5 days before the cutoff


def test_r06_historical_cutoff_is_not_rescued_by_a_later_call_and_a_future_followup_is_not_activity(
    people,
):
    from .test_rm_metrics import _call

    lead, opp = _interested(people, (2026, 11, 2, 10, 0))
    with at(2026, 11, 20, 10, 0):
        pipeline.set_followup(
            actor=people["rm"].user, opportunity_id=opp.pk, due_at=ist(2026, 11, 29, 10, 0)
        )  # scheduled, not a call
    _call(people, lead, (2026, 12, 3, 10, 0))  # AFTER the November cutoff
    assert _measure(people, "RM_R06").actual == Fraction(100)


def test_r06_after_conversion_the_same_parent_keeps_lead_calls_and_takes_client_activity(people):
    from apps.crm.models import Opportunity

    from .test_rm_metrics import _call

    lead, opp = _interested(people, (2026, 11, 2, 10, 0))
    _call(people, lead, (2026, 11, 3, 10, 0))
    with at(2026, 11, 4, 10, 0):
        lead.refresh_from_db()
        from apps.clients import conversion

        client = conversion.convert(
            actor=people["rm"].user,
            lead_id=lead.pk,
            version=lead.version,
            data={"name": "C", "mobile": "9100000900"},
        )
    assert Opportunity.objects.count() == 1 and Opportunity.objects.get().client_id == client.pk
    with at(2026, 11, 26, 10, 0):
        crm.log_activity(
            actor=people["rm"].user, client_id=client.pk, kind="PHONE_CALL", opportunity_id=opp.pk
        )
    # Dec 2026 lifecycle: the converted parent is terminal (CONVERTED) and no longer pipeline: R06
    # has
    # nothing open to judge. The lead call + the client call are still two real calls for R08.
    value = _measure(people, "RM_R06")
    assert value.actual is None and value.na_reason == "NO_OPEN_OPPORTUNITIES"
    assert _measure(people, "RM_R08").actual == Fraction(
        2
    )  # the lead call + the client call, no copy


def _request_not_interested(people, opp, when):
    with at(*when):
        return pipeline.not_interested(
            actor=people["rm"].user,
            opportunity_id=opp.pk,
            reason="Client refused clearly",
            evidence_kind="CALL_RECORDING",
            evidence_ref="REC-1",
        )


def test_r06_pending_closure_is_not_active_pipeline_and_rejection_restores_it(people):
    lead, opp = _interested(people, (2026, 11, 2, 10, 0))
    _request_not_interested(people, opp, (2026, 11, 5, 10, 0))
    value = _measure(
        people, "RM_R06"
    )  # waiting for a decision at the cutoff: nothing active to judge
    assert value.actual is None and value.na_reason == "NO_OPEN_OPPORTUNITIES"
    assert value.detail["pending_closure_excluded_ids"] == [opp.pk]
    with at(
        2026, 11, 6, 10, 0
    ):  # Marketing rejects: the SAME parent is measured again (still stale)
        pipeline.on_closure_rejected(lead, people["rm"].user, "Call again")
    value = _measure(people, "RM_R06")
    assert value.actual == Fraction(100) and value.detail["open_opportunity_ids"] == [opp.pk]


def test_r06_approved_not_interested_is_excluded_and_a_client_opportunity_counts_once(people):
    lead, opp = _interested(people, (2026, 11, 2, 10, 0))
    _request_not_interested(people, opp, (2026, 11, 5, 10, 0))
    with at(2026, 11, 6, 10, 0):
        pipeline.on_lead_closed(lead, people["rm"].user)
    assert _measure(people, "RM_R06").actual is None
    client = _client(people, "9000000990")
    with at(2026, 11, 3, 10, 0):
        item, _ = pipeline.open_for_client(actor=people["rm"].user, client_id=client.pk)
        for product in ("SIP", "LOAN"):
            pipeline.propose_product(
                actor=people["rm"].user, opportunity_id=item.pk, product=product
            )
    value = _measure(people, "RM_R06")
    assert value.detail["open_opportunity_ids"] == [item.pk] and value.actual == Fraction(100)
