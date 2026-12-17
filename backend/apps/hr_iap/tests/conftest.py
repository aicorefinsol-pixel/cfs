from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from apps.accounts import roles
from apps.core.timeutils import to_ist
from apps.hr_iap import services
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.tasks.tests.conftest import private_media  # noqa: F401  (private MEDIA_ROOT per test)

PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n"
HEADER = "Name,Phone,Email,Designation,Attended,ICP Fit,Consent\n"


def now():
    return timezone.now()


def today():
    return to_ist(timezone.now()).date()


def _dept(code, name, live=True):
    dept, _ = Department.objects.get_or_create(code=code, defaults={"name": name})
    if dept.is_live != live:
        dept.is_live = live
        dept.save()
    return dept


@pytest.fixture
def hr(make_user):
    user = make_user(roles.HR, email="hriap-hr@example.com")
    EmployeeFactory(
        user=user, email=user.email, department=_dept("HR", "Human Resources"), full_name="Hema HR"
    )
    return user


@pytest.fixture
def hr_two(make_user):
    user = make_user(roles.HR, email="hriap-hr2@example.com")
    EmployeeFactory(
        user=user, email=user.email, department=_dept("HR", "Human Resources"), full_name="Hari HR"
    )
    return user


@pytest.fixture
def admin(make_user):
    return make_user(roles.ADMIN, email="hriap-admin@example.com")


@pytest.fixture
def boss(make_user):
    return make_user(roles.ADMIN, roles.BOSS, email="hriap-boss@example.com")


@pytest.fixture
def dm_dept():
    return _dept("DM", "Digital Marketing", live=True)


@pytest.fixture
def dme(make_user, dm_dept):
    user = make_user(roles.DIGITAL_MARKETING_EXECUTIVE, email="hriap-dme@example.com")
    EmployeeFactory(user=user, email=user.email, department=dm_dept, full_name="Disha DME")
    return user


@pytest.fixture
def coordinator(make_user, dm_dept, admin):
    user = make_user(roles.DIGITAL_MARKETING_EXECUTIVE, email="hriap-coord@example.com")
    emp = EmployeeFactory(
        user=user, email=user.email, department=dm_dept, full_name="Chitra Coordinator"
    )
    services.set_dm_coordinator(actor=admin, employee_id=emp.pk)
    return emp


def _rm(make_user, email, name):
    user = make_user(roles.RELATIONSHIP_MANAGER, email=email)
    return EmployeeFactory(user=user, email=email, full_name=name)


@pytest.fixture
def rms(make_user):
    return [_rm(make_user, f"hriap-rm{i}@example.com", f"RM {i}") for i in range(3)]


@pytest.fixture
def prospect_data():
    return {
        "org_name": "Sharma Industries",
        "org_type": "Manufacturer",
        "city": "Jaipur",
        "contact_person": "Mr Sharma",
        "designation": "HR Head",
        "mobile": "98290 11111",
        "email": "hr@sharma.example",
        "staff_strength": 120,
        "initial_remarks": "Referred",
    }


@pytest.fixture
def prospect(hr, prospect_data):
    return services.create_prospect(actor=hr, data=prospect_data)


@pytest.fixture
def event(hr, prospect):
    _, ev = services.log_call(
        actor=hr,
        prospect_id=prospect.pk,
        called_at=now() - timedelta(minutes=1),
        outcome="INTERESTED",
    )
    return ev


@pytest.fixture
def confirmed(hr, event, coordinator):
    ev, _ = services.confirm_date(
        actor=hr,
        event_id=event.pk,
        event_date=today() + timedelta(days=10),
        start_time="15:00",
        end_time="16:30",
        venue="Sharma Hall",
        title="Retirement planning",
    )
    return ev


def csv_bytes(rows):
    return (HEADER + "\n".join(rows) + "\n").encode()


GOOD_ROWS = [
    "Asha Verma,9876500001,asha@x.example,Manager,Yes,Yes,Yes",
    "Bimal Rao,9876500002,,Clerk,Yes,Yes,No",
    "Chetan Das,9876500003,,Engineer,Yes,No,Yes",
    "Divya Nair,9876500004,,Officer,Yes,Yes,Yes",
    "Esha Gupta,9876500005,,Officer,Yes,Yes,Yes",
]


@pytest.fixture
def held(hr, confirmed):
    """A held event (yesterday, 15:00-16:30, 30 attendees), not yet submitted."""
    from apps.hr_iap.models import HrIapEvent

    HrIapEvent.objects.filter(pk=confirmed.pk).update(event_date=today() - timedelta(days=1))
    return services.record_session(
        actor=hr,
        event_id=confirmed.pk,
        held=True,
        actual_date=today() - timedelta(days=1),
        actual_start="15:00",
        actual_end="16:30",
        attendees=30,
    )


@pytest.fixture
def submitted(hr, held, private_media):  # noqa: F811
    services.upload_evidence(
        actor=hr,
        event_id=held.pk,
        kind="ATTENDANCE_SHEET",
        upload=SimpleUploadedFile("sheet.pdf", PDF),
    )
    services.upload_evidence(
        actor=hr,
        event_id=held.pk,
        kind="LEAD_LIST",
        upload=SimpleUploadedFile("leads.csv", csv_bytes(GOOD_ROWS)),
    )
    return services.submit_to_dm(actor=hr, event_id=held.pk)


@pytest.fixture
def plan_with_h05(db):
    """An ACTIVE HR KRA plan whose H05 line carries the given parameters."""
    from apps.performance import metric_params
    from apps.performance.models import (
        KPI,
        CalculationModel,
        KPIComponent,
        KPIWeight,
        KPIWeightVersion,
        WeightVersionStatus,
    )

    def _make(min_attendees=25, monthly_target=4, effective_from=None, version=None, draft=False):
        kpi, _ = KPI.objects.get_or_create(
            code="HR_H05",
            defaults={
                "name": "IAPs led by HR",
                "score_source": "SYSTEM",
                "metric_code": "HR_H05",
                "kra_only": True,
            },
        )
        from django.db.models import Max

        version = (
            version
            or (
                KPIWeightVersion.objects.filter(configuration="HR_KRA").aggregate(m=Max("version"))[
                    "m"
                ]
                or 0
            )
            + 1
        )
        plan = KPIWeightVersion.objects.create(
            configuration="HR_KRA",
            version=version,
            name=f"HR KRA v{version}",
            effective_from=effective_from or (today() - timedelta(days=400)),
            calculation_model=CalculationModel.KRA_POINTS,
        )
        line = KPIWeight.objects.create(
            weight_version=plan,
            kpi=kpi,
            weight=Decimal("2.25"),
            metric_params={
                "definition_version": 1,
                "min_attendees": min_attendees,
                "monthly_target": monthly_target,
            },
        )
        KPIComponent.objects.create(
            plan_line=line, position=0, source_type="METRIC", metric_code="HR_H05"
        )
        if draft:
            return plan
        per_line, manifest, digest = metric_params.compute_digests([line])
        KPIWeight.objects.filter(pk=line.pk).update(params_digest=per_line[line.pk])
        KPIWeightVersion.objects.filter(pk=plan.pk).update(
            status=WeightVersionStatus.ACTIVE, params_digest=digest, params_manifest=manifest
        )
        return plan

    return _make
