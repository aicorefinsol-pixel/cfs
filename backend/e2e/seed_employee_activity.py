"""Seed one synthetic employee per department, with a week of real work, for the all-department
Employee Activity browser test (frontend/e2e/employee-activity-departments.spec.ts) and its review
screenshots. Run after `seed_redemption.py`, against the same throw-away database:

    DJANGO_SETTINGS_MODULE=config.settings.e2e DATABASE_URL=postgres://.../cfs_ops_e2e \
        python e2e/seed_employee_activity.py

The work goes through the application's own services and API, the way the backend tests do it. Every
name, number and document is invented. It refuses any database whose name lacks "e2e"."""

import os
import sys

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.e2e")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402

DATABASE = settings.DATABASES["default"]["NAME"]
if "e2e" not in str(DATABASE):
    sys.exit(f"Refusing to seed database {DATABASE!r}: its name must contain 'e2e'.")

from datetime import datetime, time, timedelta  # noqa: E402
from decimal import Decimal  # noqa: E402

import time_machine  # noqa: E402
from django.contrib.auth.models import Group  # noqa: E402
from django.core.files.uploadedfile import SimpleUploadedFile  # noqa: E402
from django.db import transaction  # noqa: E402
from django.db.models import Max  # noqa: E402
from django.utils import timezone  # noqa: E402
from rest_framework.test import APIClient  # noqa: E402

from apps.accounts import roles  # noqa: E402
from apps.accounts.models import User  # noqa: E402
from apps.accounts.tests.factories import UserFactory  # noqa: E402
from apps.clients.models import Client  # noqa: E402
from apps.core.timeutils import IST, to_ist  # noqa: E402
from apps.crm import services as crm  # noqa: E402
from apps.hr_hiring import services as hiring  # noqa: E402
from apps.hr_iap import services as iap  # noqa: E402
from apps.insurance.models import InsuranceOption, OptionKind  # noqa: E402
from apps.leads import services as leads  # noqa: E402
from apps.leave import services as leave  # noqa: E402
from apps.org.models import Department, EmployeeDailyLogin  # noqa: E402
from apps.org.tests.factories import EmployeeFactory  # noqa: E402
from apps.performance import metric_params  # noqa: E402
from apps.performance.models import (  # noqa: E402
    KPI,
    CalculationModel,
    KPIComponent,
    KPIPlanDefault,
    KPIWeight,
    KPIWeightVersion,
    ScoringRule,
    WeightVersionStatus,
)
from apps.recurring import generator  # noqa: E402
from apps.recurring.models import (  # noqa: E402
    RecurringSchedule,
    Responsibility,
    ResponsibilityOwner,
)
from apps.sourcing.tests.test_loan_p4 import claim, lm  # noqa: E402
from apps.sourcing.tests.test_workflow import SUBMIT, rm_first_request, ws  # noqa: E402
from apps.tasks import services as tasks  # noqa: E402
from apps.tasks.models import Task, TaskCategory  # noqa: E402
from apps.verification.tests.support import complete_kyc  # noqa: E402

PASSWORD = os.environ.get("E2E_PASSWORD", "Ledger-E2E-Redemption-2026")
PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n"
LM = "/api/v1/lead-management/"
PEOPLE = {
    "rm": (
        "Arjun Kapoor",
        "RM",
        [roles.EMPLOYEE, roles.RELATIONSHIP_MANAGER],
        "Relationship Manager",
    ),
    "hr": ("Kavya Menon", "HR", [roles.EMPLOYEE, roles.HR], "HR Executive"),
    "loan": ("Rohit Deshmukh", "LOAN", [roles.EMPLOYEE], "Loan Executive"),
    "ins": ("Farah Qureshi", "INS", [roles.EMPLOYEE, roles.INSURANCE], "Insurance Executive"),
    "insm": (
        "Dev Malhotra",
        "INS",
        [roles.EMPLOYEE, roles.INSURANCE, roles.INSURANCE_MANAGER],
        "Insurance Manager",
    ),
    "dm": (
        "Tara Iyer",
        "DM",
        [roles.EMPLOYEE, roles.DIGITAL_MARKETING_EXECUTIVE],
        "Digital Marketing Executive",
    ),
    "ops": ("Nikhil Rao", "OPS", [roles.EMPLOYEE], "Operations Executive"),
    "source": ("Sana Verma", "RM", [roles.EMPLOYEE], "Client Coordinator"),
}
DUTIES = {
    "rm": ["Client follow-up list", "Daily activity note"],
    "hr": ["Attendance check", "Candidate follow-up"],
    "loan": ["Lender status check", "Document checklist review"],
    "ins": ["Renewal list check", "Insurer portal update"],
    "dm": ["Publish the daily post", "Reply to campaign comments"],
    "ops": ["Feed upload", "Mail checking"],
}
KRA = {
    "rm": (
        "RM_KRA",
        roles.RELATIONSHIP_MANAGER,
        [("RM_R08", "Outbound calls made", "0.60", 4), ("RM_R11", "Meetings held", "0.50", 1)],
    ),
    "hr": (
        "HR_KRA",
        roles.HR,
        [("HR_H10", "Hiring and recruitment", "3.00", 90), ("HR_H05", "IAPs led by HR", "2.25", 4)],
    ),
    "loan": (
        "LOAN_KRA",
        roles.EMPLOYEE,
        [
            ("LOAN_L09", "Case steps within standard", "3.00", 95),
            ("LOAN_L13", "Pipeline reviews with RMs", "1.00", 4),
        ],
    ),
    "ins": (
        "INS_KRA",
        roles.INSURANCE,
        [
            ("INS_I01", "Renewals closed before due date", "3.00", 95),
            ("INS_I04", "First contact within 2 hours", "2.00", 90),
        ],
    ),
}


def working_days(count: int) -> list:
    """The last `count` working days, today included when it is one, oldest first."""
    calendar = leave.load_calendar_facts("COMPANY")
    day, out = to_ist(timezone.now()).date(), []
    while len(out) < count:
        if calendar.is_working_day(day):
            out.append(day)
        day -= timedelta(days=1)
    return out[::-1]


def at(day, hour, minute=0):
    """Work happens at this IST time, never later than now."""
    moment = datetime.combine(day, time(hour, minute), tzinfo=IST)
    return time_machine.travel(min(moment, NOW - timedelta(minutes=5)), tick=True)


NOW = timezone.now()


def api_for(user) -> APIClient:
    client = APIClient(HTTP_HOST="localhost")
    client.force_authenticate(user)
    return client


def pdf(name):
    return SimpleUploadedFile(name, PDF + name.encode(), content_type="application/pdf")


def ok(response):
    assert response.status_code in (200, 201), response.content[:400]
    return response.json()


def make_people() -> dict:
    out = {}
    for key, (full_name, dept, held, title) in PEOPLE.items():
        first, _, last = full_name.partition(" ")
        email = f"activity.{key}@example.com"
        user = UserFactory(email=email, first_name=first, last_name=last, password=PASSWORD)
        user.groups.set(Group.objects.filter(name__in=held))
        EmployeeFactory(
            user=user,
            email=email,
            full_name=full_name,
            designation=title,
            department=Department.objects.get(code=dept),
            date_of_joining=to_ist(NOW).date() - timedelta(days=400),
        )
        out[key] = user
    return out


def make_duties(people, admin, days):
    """Two daily duties each. Everything is reported on time except one duty left overdue."""
    category = TaskCategory.objects.filter(is_active=True).first()
    for key, names in DUTIES.items():
        for number, name in enumerate(names):
            responsibility = Responsibility.objects.create(
                code=f"ACTIVITY_{key.upper()}_{number}",
                name=name,
                department=people[key].employee.department,
                category=category,
            )
            ResponsibilityOwner.objects.create(
                responsibility=responsibility,
                employee=people[key].employee,
                effective_from=days[0],
                assigned_by=admin,
            )
            RecurringSchedule.objects.create(
                responsibility=responsibility,
                title=name,
                frequency="DAILY",
                run_time=time(9, 30),
                non_working_day_policy="SKIP",
                effective_from=days[0],
            )
    for index, day in enumerate(days):
        with at(day, 9, 31):
            generator.generate_due_occurrences()
        for order, key in enumerate(DUTIES):
            with at(day, 9, 20 + order * 3):
                EmployeeDailyLogin.objects.get_or_create(
                    employee=people[key].employee,
                    work_date=day,
                    defaults={"first_login_at": timezone.now(), "is_valid": True},
                )
            mine = Task.objects.filter(
                assigned_to=people[key].employee,
                occurrence_date=day,
                responsibility__code__startswith="ACTIVITY_",
            ).order_by("responsibility__code")
            for number, task in enumerate(mine):
                late_one = number == 1 and index == len(days) - 2 and order % 2 == 0
                still_open = number == 1 and day == days[-1]
                if not (late_one or still_open):
                    with at(day, 11 + number, order * 5):
                        report(people[key], task, "Completed as scheduled.")


def report(user, task, done, outcome="No open points.", remarks="None.", file=None):
    task = tasks.start_task(actor=user, task=task, version=task.version)
    if file:
        tasks.add_attachment(actor=user, task=task, upload=pdf(file))
        task.refresh_from_db()
    tasks.complete_task(
        actor=user,
        task=task,
        version=task.version,
        work_completed=done,
        outcome=outcome,
        remarks=remarks,
    )


def assign(admin, user, title):
    return tasks.create_task(
        actor=admin,
        title=title,
        assigned_to=user.employee,
        department=user.employee.department,
        category=TaskCategory.objects.filter(is_active=True).first(),
    )


def make_plans(people, first):
    """An active plan whose lines the system can measure, for the departments that have such
    metrics. The targets are invented for this data set; they are not business values."""
    rule = ScoringRule.objects.get(code="RM_BENCHMARK")
    for key, (configuration, role, lines) in KRA.items():
        family = KPIWeightVersion.objects.filter(configuration=configuration)
        latest = family.aggregate(latest=Max("version"))["latest"]
        plan = KPIWeightVersion.objects.create(
            configuration=configuration,
            version=1 + (latest or 0),
            name=f"{people[key].employee.department.name} KRA (sample)",
            effective_from=first,
            calculation_model=CalculationModel.KRA_POINTS,
        )
        rows = []
        for position, (code, name, weight, target) in enumerate(lines):
            kpi, _ = KPI.objects.get_or_create(
                code=code,
                defaults={
                    "name": name,
                    "score_source": "SYSTEM",
                    "metric_code": code,
                    "kra_only": True,
                },
            )
            values = {"target_value": Decimal(target)}
            if key == "rm":
                values["target_basis"] = "PER_WORKING_DAY"
            if code == "HR_H05":
                values = {
                    "metric_params": {
                        "definition_version": 1,
                        "min_attendees": 25,
                        "monthly_target": target,
                    }
                }
            line = KPIWeight.objects.create(
                weight_version=plan,
                kpi=kpi,
                weight=Decimal(weight),
                position=position,
                scoring_rule=rule,
                **values,
            )
            KPIComponent.objects.create(
                plan_line=line, position=0, source_type="METRIC", metric_code=code
            )
            rows.append(line)
        per_line, manifest, digest = metric_params.compute_digests(rows)
        for line in rows:
            if line.pk in per_line:
                KPIWeight.objects.filter(pk=line.pk).update(params_digest=per_line[line.pk])
        KPIWeightVersion.objects.filter(pk=plan.pk).update(
            status=WeightVersionStatus.ACTIVE, params_digest=digest, params_manifest=manifest
        )
        KPIPlanDefault.objects.create(
            department=people[key].employee.department,
            role=Group.objects.get(name=role),
            configuration=configuration,
            effective_from=first,
            created_by=people["insm"],
        )


def hr_work(people, admin, days):
    hr = people["hr"]
    with at(days[0], 10):
        first = hiring.create_requirement(
            actor=admin,
            title="Relationship Manager, Jaipur",
            department_id=Department.objects.get(code="RM").pk,
            vacancies=2,
            jd_details="Two years in mutual fund sales.",
            hr_owner_id=hr.employee.pk,
        )
    with at(days[1], 12):
        hiring.upload_evidence(actor=hr, req_id=first.pk, upload=pdf("job-description.pdf"))
        hiring.complete_stage(actor=hr, req_id=first.pk, stage="JD")
    with at(days[-1], 10):
        hiring.create_requirement(
            actor=admin,
            title="Operations Executive",
            department_id=Department.objects.get(code="OPS").pk,
            vacancies=1,
            jd_details="Back office, first shift.",
            hr_owner_id=hr.employee.pk,
        )
        hiring.upload_evidence(actor=hr, req_id=first.pk, upload=pdf("interview-sheet.pdf"))
        hiring.complete_stage(actor=hr, req_id=first.pk, stage="INTERVIEW")
    coordinator = people["dm"].employee
    Department.objects.filter(code="DM").update(is_live=True)
    iap.set_dm_coordinator(actor=admin, employee_id=coordinator.pk)
    for number, (name, contact) in enumerate(
        (("Northwind Textiles", "Mr Sethi"), ("Bluepeak Components", "Ms Dutta"))
    ):
        with at(days[number], 14):
            prospect = iap.create_prospect(
                actor=hr,
                data={
                    "org_name": name,
                    "org_type": "Manufacturer",
                    "city": "Jaipur",
                    "contact_person": contact,
                    "designation": "HR Head",
                    "mobile": f"98000 2000{number}",
                    "email": f"hr{number}@example.com",
                    "staff_strength": 120,
                    "initial_remarks": "Referred by a client",
                },
            )
            _, event = iap.log_call(
                actor=hr,
                prospect_id=prospect.pk,
                called_at=timezone.now() - timedelta(minutes=1),
                outcome="INTERESTED",
                notes="Agreed to a one-hour session for their staff.",
            )
        with at(days[number], 15):
            planned = days[-2] if number == 0 else days[-1] + timedelta(days=6)
            iap.confirm_date(
                actor=hr,
                event_id=event.pk,
                event_date=planned if planned > days[number] else days[-1],
                start_time="15:00",
                end_time="16:00",
                venue=f"{name} training room",
                title="Planning for retirement",
            )
        if number == 0:
            with at(days[-2], 16, 30):
                iap.record_session(
                    actor=hr,
                    event_id=event.pk,
                    held=True,
                    actual_date=days[-2],
                    actual_start="15:00",
                    actual_end="16:00",
                    attendees=32,
                )


def loan_work(people, days):
    loan, rm = api_for(people["loan"]), api_for(people["rm"])
    for number, (name, value) in enumerate(
        (("Ishaan Trading Co", 2500000), ("Lakeview Interiors", 1800000), ("Mira Joshi", 4200000))
    ):
        with at(days[number], 10, 15):
            row = ok(
                rm.post(
                    SUBMIT,
                    {
                        "product": "LOAN",
                        "name": name,
                        "organization_name": name,
                        "mobile": f"98290 1110{number}",
                        "estimated_value": value,
                        "loan_need": "Business loan" if number < 2 else "Home loan",
                        "documents_held": ["PAN"],
                    },
                    format="json",
                )
            )
        with at(days[number], 10, 40):
            claim(loan, row)
            if number == 2:
                continue
            items = ["PAN", "Bank statements", "GST returns"]
            lm(loan, row["id"], "checklist", {"checklist": items, "channel": "WHATSAPP"})
        if number == 0:
            with at(days[1], 11):
                lm(
                    loan,
                    row["id"],
                    "chase",
                    {"channel": "CALL", "client_responded": True, "received": items},
                )
            with at(days[1], 15):
                lm(loan, row["id"], "complete", {"channel": "CALL"})


def insurance_work(people, days):
    ins, manager, source = (api_for(people[k]) for k in ("ins", "insm", "source"))
    kind, _ = InsuranceOption.objects.get_or_create(
        kind=OptionKind.INSURANCE_TYPE,
        code="GENERAL",
        defaults={"label": "General", "sort_order": 30},
    )
    for number, name in enumerate(("Ritika Bansal", "Oakline Logistics")):
        with at(days[number], 10):
            row = ok(
                source.post(
                    SUBMIT,
                    {
                        "product": "INSURANCE",
                        "name": name,
                        "organization_name": name,
                        "mobile": f"98290 2220{number}",
                        "estimated_value": 42000 + number * 9000,
                        "insurance_type": kind.pk,
                    },
                    format="json",
                )
            )
            ok(
                manager.post(
                    f"{SUBMIT}{row['id']}/assign/",
                    {
                        "version": row["version"],
                        "employee": people["ins"].employee.pk,
                        "reason": "Next in turn",
                    },
                    format="json",
                )
            )
        with at(days[number], 11):
            ok(
                ins.post(
                    f"{SUBMIT}{row['id']}/contacts/",
                    {
                        "contacted_at": (timezone.now() - timedelta(minutes=2)).isoformat(),
                        "outcome": "INTERESTED",
                        "notes": "Asked for two options with different deductibles.",
                        # one follow-up still ahead, one missed
                        "next_followup_at": (
                            NOW + timedelta(days=3)
                            if number == 0
                            else timezone.now() + timedelta(days=1)
                        ).isoformat(),
                    },
                    format="json",
                )
            )
        if number == 0:
            with at(days[1], 12):
                ok(
                    ins.post(
                        f"{LM}{row['id']}/quotations/",
                        {
                            "version": ws(ins, row["id"])["version"],
                            "insurer": "Sample General Insurance",
                            "premium": "42000",
                            "file": pdf("quotation-v1.pdf"),
                        },
                        format="multipart",
                    )
                )
    policies(people, kind, days)


def policies(people, kind, days):
    """Policies through the Insurance API, then the real renewal run that opens the cases."""
    from apps.insurance import renewal_services

    manager = api_for(people["insm"])
    company = ok(
        manager.post(
            "/api/v1/insurance/companies/",
            {
                "name": "Sample General Insurance",
                "portal_name": "Sample portal",
                "portal_url": "https://partners.example.com/login",
            },
            format="json",
        )
    )
    today = days[-1]
    with at(days[-1], 10):
        for number, due in enumerate((-3, 9, 21)):
            client = ok(
                manager.post(
                    "/api/v1/insurance/clients/",
                    {
                        "name": f"Private Insurance Client {number}",
                        "mobile": f"98765 4000{number}",
                        "email": f"client{number}@example.com",
                        "address": "12 Sample Road, Jaipur",
                        "remarks": "Synthetic",
                    },
                    format="json",
                )
            )
            expiry = today + timedelta(days=due)
            ok(
                manager.post(
                    "/api/v1/insurance/policies/",
                    {
                        "client": client["id"],
                        "company": company["id"],
                        "insurance_type": kind.pk,
                        "policy_number": f"SECRET-POLICY-{number}",
                        "premium_amount": "24,000",
                        "premium_frequency": "ANNUAL",
                        "sum_insured": "5,00,000",
                        "start_date": (expiry - timedelta(days=364)).isoformat(),
                        "expiry_date": expiry.isoformat(),
                        "renewal_date": expiry.isoformat(),
                        "responsible_employee": people["ins"].employee.pk,
                    },
                    format="json",
                )
            )
        renewal_services.run_renewal_schedule(timezone.now())


def marketing_work(people, admin, days):
    dm, rm = people["dm"], people["rm"].employee
    found = []
    for number, name in enumerate(("Aditi Rane", "Vikram Sood", "Leena Paul", "Omar Sheikh")):
        with at(days[min(number, 3)], 12, number * 4):
            lead = leads.create_lead(
                actor=dm,
                data={
                    "name": name,
                    "organization_name": f"{name} Associates",
                    "phone": f"987650010{number}",
                    "source": "META_ADS",
                    "campaign": "Retirement webinar",
                    "product_interest": "SIP",
                },
            )
            found.append(lead)
            if number < 3:
                leads.assign_lead(
                    actor=dm, lead_id=lead.pk, rm_id=rm.pk, version=lead.version, reason="Next RM"
                )
    for number, title in enumerate(("Edit the retirement reel", "SIP carousel, 6 slides")):
        with at(days[number + 1], 10):
            task = assign(admin, dm, title)
        with at(days[number + 1], 16):
            report(
                dm,
                task,
                f"{title}: finished and shared for posting.",
                "Approved by the marketing lead.",
                "Schedule for Friday.",
                file=f"content-{number + 1}.pdf",
            )
    with at(days[-1], 10):
        assign(admin, dm, "Draft captions for next week")
    return found


def operations_work(people, admin, days):
    ops, rm = people["ops"], people["rm"]
    api = api_for(ops)
    for number, name in enumerate(("Harish Gowda", "Pooja Nanda")):
        with at(days[number + 1], 10):
            _, request = rm_first_request(
                api_for,
                people,
                "SIP" if number == 0 else "LUMPSUM",
                name=name,
                organization_name=f"{name} Family",
                mobile=f"98290 3330{number}",
            )
        with at(days[number + 1], 11):
            ok(
                api.post(
                    f"{SUBMIT}{request}/assign/",
                    {"version": ws(api, request)["version"], "claim": True},
                    format="json",
                )
            )
            ok(
                api.post(
                    f"{LM}{request}/ops/kyc/",
                    {"version": ws(api, request)["version"], "status": "NO"},
                    format="json",
                )
            )
            ok(
                api.post(
                    f"{SUBMIT}{request}/documents/",
                    {"title": "PAN card", "reference": f"pan-{number}.pdf"},
                    format="json",
                )
            )
        if number == 1:
            with at(days[-1], 11):
                ok(
                    api.post(
                        f"{LM}{request}/ops/collect-from-rm/",
                        {
                            "version": ws(api, request)["version"],
                            "required_documents": "Cancelled cheque",
                        },
                        format="json",
                    )
                )
    client = Client.objects.create(
        client_code="CFS-90001",
        name="Sample Client Household",
        mobile_raw="9800000001",
        mobile_normalized="+919800000001",
        assigned_rm=rm.employee,
        onboarded_at=NOW - timedelta(days=200),
        created_by=rm,
    )
    complete_kyc(client)
    ops.user_permissions.add(*verifier_permissions())
    ops = User.objects.get(pk=ops.pk)
    for number, amount in enumerate(("25000", "150000", "40000")):
        with at(days[-1] if number else days[-2], 12, number * 5):
            txn = crm.submit_transaction(
                actor=rm,
                client_id=client.pk,
                product_category="LUMPSUM_MF",
                transaction_date=to_ist(timezone.now()).date(),
                amount=amount,
                external_ref=f"FOLIO-900{number}",
            )
            if number < 2:
                crm.decide_transaction(
                    actor=ops,
                    txn_id=txn.pk,
                    version=txn.version,
                    decision="VERIFIED",
                    evidence_ref=f"RTA-900{number}",
                )
    for number, outcome in enumerate(("Will start a SIP in January", "Asked for the statement")):
        with at(days[-1], 10, 20 + number * 10):
            crm.log_activity(
                actor=rm,
                client_id=client.pk,
                kind="PHONE_CALL",
                outcome=outcome,
                notes="Discussed the annual review.",
                next_followup_at=timezone.now() + timedelta(days=2),
            )


def verifier_permissions():
    from django.contrib.auth.models import Permission

    from apps.crm import perms

    app, codename = perms.VERIFY_TRANSACTION.split(".")
    return Permission.objects.filter(content_type__app_label=app, codename=codename)


def rm_calls(people, found, days):
    """The RM calls two of the three leads handed over by Digital Marketing."""
    for number, lead in enumerate(found[:2]):
        with at(days[-1], 11, 30 + number * 10):
            leads.log_call(
                actor=people["rm"],
                lead_id=lead.pk,
                outcome="CONNECTED_INTERESTED" if number == 0 else "NO_ANSWER",
                notes="Wants a comparison of two options." if number == 0 else "Rang twice.",
                next_followup_at=timezone.now() + timedelta(hours=20 if number else 44),
            )


def main():
    if User.objects.filter(email="activity.hr@example.com").exists():
        print("Employee activity data already seeded; nothing to do.")
        return
    admin = User.objects.get(email="e2e.admin@example.com")
    days = working_days(5)
    people = make_people()
    make_duties(people, admin, days)
    make_plans(people, days[0].replace(day=1))
    hr_work(people, admin, days)
    loan_work(people, days)
    insurance_work(people, days)
    found = marketing_work(people, admin, days)
    operations_work(people, admin, days)
    rm_calls(people, found, days)
    print(f"Seeded {len(PEOPLE)} synthetic employees with work from {days[0]} in {DATABASE}.")


if __name__ == "__main__":
    with transaction.atomic():  # all of it or nothing
        main()
