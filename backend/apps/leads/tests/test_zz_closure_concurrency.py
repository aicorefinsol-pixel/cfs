"""Concurrency of the Not Interested decision. Kept in its own module that sorts AFTER
test_leads_api.py: transaction=True tests flush the database, and the existing duplicate-phone
concurrency test there relies on the migration-seeded roles still being present when it runs.
The users below therefore get their permissions directly instead of through seeded groups
(permissions are re-created by the flush itself)."""

import threading

import pytest
from django.db import connection

from apps.leads import services
from apps.leads.models import ClosureStatus, Lead, LeadClosureRequest, LeadEvent


@pytest.mark.django_db(transaction=True)
def _user(email, *codenames):
    from django.contrib.auth.models import Permission

    from apps.accounts.tests.factories import UserFactory

    user = UserFactory(email=email)
    user.user_permissions.set(
        Permission.objects.filter(content_type__app_label="leads", codename__in=codenames)
    )
    return user


@pytest.mark.django_db(transaction=True)
def test_concurrent_approve_and_reject_exactly_one_wins(payload):
    from apps.org.tests.factories import EmployeeFactory

    dm = _user(
        "zz-dm@example.com", "create_lead", "assign_lead", "decide_closure", "view_all_leads"
    )
    from apps.org.models import Department

    Department.objects.get_or_create(
        code="OPS", defaults={"name": "Operations"}
    )  # seeded rows may be flushed
    rm = EmployeeFactory(user=_user("zz-rm@example.com", "work_own_leads"), full_name="Conc RM")
    lead = services.create_lead(actor=dm, data=payload())
    services.assign_lead(actor=dm, lead_id=lead.pk, rm_id=rm.pk, version=1)
    services.request_closure(
        actor=rm.user,
        lead_id=lead.pk,
        reason="not interested at all",
        evidence_kind="CALL_RECORDING",
        evidence_ref="REC-1",
    )
    version = Lead.objects.get(pk=lead.pk).version
    results = []

    def go(decision):
        try:
            services.decide_closure(
                actor=dm,
                lead_id=lead.pk,
                decision=decision,
                version=version,
                note="note for rejection",
            )
            results.append("ok")
        except Exception as exc:  # noqa: BLE001
            results.append(type(exc).__name__)
        finally:
            connection.close()

    threads = [
        threading.Thread(target=go, args=(d,)) for d in ("APPROVE", "REJECT", "APPROVE", "REJECT")
    ]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results.count("ok") == 1 and len(results) == 4, results
    assert LeadClosureRequest.objects.exclude(status=ClosureStatus.PENDING).count() == 1
    assert (
        LeadEvent.objects.filter(action__in=["CLOSURE_APPROVED", "CLOSURE_REJECTED"]).count() == 1
    )
