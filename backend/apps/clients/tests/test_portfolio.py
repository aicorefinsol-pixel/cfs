"""Portfolio values, change log, reviews and immutable snapshots (D-21..D-24).

Release B (30 Oct 2026): every rule of the former direct edit is unchanged, but it is now
applied to the PROPOSED values of a review (draft save) and the official value changes only at
the non-Boss Admin's final approval. These tests keep the original intent of each rule and
exercise it through that path."""

from datetime import date

import pytest
from django.db import DatabaseError, transaction
from django.utils import timezone

from apps.clients import portfolio
from apps.clients.models import (
    Client,
    PortfolioChange,
    PortfolioSnapshotValue,
    PortfolioValue,
    annualize,
)

pytestmark = pytest.mark.django_db
TODAY = timezone.localdate()


@pytest.fixture
def client_obj(assigned_lead, convert):
    assert convert(assigned_lead()).status_code == 201
    return Client.objects.get()


def _line(metric, **kw):
    return {"metric": metric, "as_of_date": TODAY.isoformat(), "reason": "Statement received", **kw}


def _open(c, client):
    r = c.post(
        f"/api/v1/clients/{client.pk}/reviews/", {"review_date": TODAY.isoformat()}, format="json"
    )
    assert r.status_code == 201, r.content
    return c.get(f"/api/v1/clients/reviews/{r.json()['id']}/").json()


def _draft(c, review, *lines, **extra):
    draft = [x for x in review["revisions"] if x["status"] == "DRAFT"][0]
    return c.put(
        f"/api/v1/clients/reviews/{review['id']}/draft/",
        {"version": draft["version"], "lines": list(lines), **extra},
        format="json",
    )


def _through_approval(client_for, rm_emp, boss, admin_user, client, *lines):
    """Propose -> submit -> Boss recommends -> non-Boss Admin approves."""
    rm = client_for(rm_emp.user)
    review = _open(rm, client)
    saved = _draft(rm, review, *lines)
    assert saved.status_code == 200, saved.content
    sub = rm.post(
        f"/api/v1/clients/reviews/{review['id']}/submit/",
        {"version": saved.json()["version"]},
        format="json",
    )
    assert sub.status_code == 200, sub.content
    ok = client_for(admin_user).post(
        f"/api/v1/clients/reviews/{review['id']}/decide/",
        {"decision": "APPROVED", "remarks": "Approved", "version": sub.json()["version"]},
        format="json",
    )
    assert ok.status_code == 200, ok.content
    return ok.json()


def test_states_are_never_coerced_and_zero_is_known(
    client_for, rm_emp, client_obj, boss, admin_user
):
    rm = client_for(rm_emp.user)
    review = _open(rm, client_obj)
    bad = _draft(rm, review, _line("LOAN_SANCTIONED", state="NOT_APPLICABLE", amount="5"))
    assert bad.status_code == 400
    missing = _draft(rm, review, _line("LOAN_OUTSTANDING", state="KNOWN"))
    assert missing.status_code == 400
    # Nothing official changes on a refused draft; a valid one is approved below.
    assert not PortfolioValue.objects.filter(client=client_obj).exists()
    saved = _draft(
        rm, review, _line("AUM", state="KNOWN", amount="0"), _line("SIP", state="UNKNOWN")
    )
    assert saved.status_code == 200, saved.content
    sub = rm.post(
        f"/api/v1/clients/reviews/{review['id']}/submit/",
        {"version": saved.json()["version"]},
        format="json",
    ).json()
    client_for(admin_user).post(
        f"/api/v1/clients/reviews/{review['id']}/decide/",
        {"decision": "APPROVED", "remarks": "ok", "version": sub["version"]},
        format="json",
    )
    rows = {r["metric"]: r for r in rm.get(f"/api/v1/clients/{client_obj.pk}/portfolio/").json()}
    assert rows["AUM"]["state"] == "KNOWN" and rows["AUM"]["amount"] == "0.00"
    assert rows["SIP"]["amount"] is None and rows["SIP"]["state"] == "UNKNOWN"
    assert rows["LOAN_SANCTIONED"]["recorded"] is False


def test_reason_is_required_and_every_change_is_logged(
    client_for, rm_emp, client_obj, boss, admin_user
):
    rm = client_for(rm_emp.user)
    review = _open(rm, client_obj)
    no_reason = _draft(rm, review, _line("AUM", state="KNOWN", amount="100", reason=" "))
    assert no_reason.status_code == 400 and "lines.AUM.reason" in no_reason.json()["fields"]
    saved = _draft(rm, review, _line("AUM", state="KNOWN", amount="100"))
    sub = rm.post(
        f"/api/v1/clients/reviews/{review['id']}/submit/",
        {"version": saved.json()["version"]},
        format="json",
    ).json()
    client_for(admin_user).post(
        f"/api/v1/clients/reviews/{review['id']}/decide/",
        {"decision": "APPROVED", "remarks": "ok", "version": sub["version"]},
        format="json",
    )
    _through_approval(
        client_for, rm_emp, boss, admin_user, client_obj, _line("AUM", state="KNOWN", amount="150")
    )
    changes = list(PortfolioChange.objects.filter(client=client_obj).order_by("id"))
    assert [(str(c.old_amount), str(c.new_amount)) for c in changes] == [
        ("None", "100.00"),
        ("100.00", "150.00"),
    ]
    with pytest.raises(DatabaseError), transaction.atomic():
        PortfolioChange.objects.filter(pk=changes[0].pk).update(reason="x")


@pytest.mark.parametrize(
    "frequency, multiplier", [("MONTHLY", 12), ("QUARTERLY", 4), ("HALF_YEARLY", 2), ("ANNUAL", 1)]
)
def test_insurance_premium_is_annualised(
    client_for, rm_emp, client_obj, boss, admin_user, frequency, multiplier
):
    _through_approval(
        client_for,
        rm_emp,
        boss,
        admin_user,
        client_obj,
        _line("INSURANCE_PREMIUM", state="KNOWN", amount="1000.50", frequency=frequency),
    )
    value = PortfolioValue.objects.get(client=client_obj, metric="INSURANCE_PREMIUM")
    assert value.amount == annualize(value.source_amount, frequency)
    assert str(value.amount) == str((value.source_amount * multiplier).quantize(value.amount))
    assert value.source_frequency == frequency


def test_an_invalid_premium_frequency_is_refused(client_for, rm_emp, client_obj):
    rm = client_for(rm_emp.user)
    review = _open(rm, client_obj)
    r = _draft(
        rm, review, _line("INSURANCE_PREMIUM", state="KNOWN", amount="1000", frequency="WEEKLY")
    )
    assert r.status_code == 400 and "lines.INSURANCE_PREMIUM.frequency" in r.json()["fields"]
    future = _draft(
        rm, review, _line("AUM", state="KNOWN", amount="1", as_of_date=date(2099, 1, 1).isoformat())
    )
    assert future.status_code == 400 and "lines.AUM.as_of_date" in future.json()["fields"]


def test_the_reviewed_snapshot_is_frozen_at_approval(
    client_for, rm_emp, client_obj, boss, admin_user
):
    review = _through_approval(
        client_for, rm_emp, boss, admin_user, client_obj, _line("AUM", state="KNOWN", amount="1000")
    )
    snap = PortfolioSnapshotValue.objects.get(review_id=review["id"], metric="AUM")
    assert str(snap.amount) == "1000.00"
    assert PortfolioSnapshotValue.objects.filter(review_id=review["id"]).count() == 5
    with pytest.raises(DatabaseError), transaction.atomic():
        PortfolioSnapshotValue.objects.filter(pk=snap.pk).update(amount=1)
    # the RM can never decide; a decided review is final
    rm = client_for(rm_emp.user)
    assert (
        rm.post(
            f"/api/v1/clients/reviews/{review['id']}/decide/",
            {"decision": "APPROVED", "remarks": "x"},
            format="json",
        ).status_code
        == 403
    )
    again = client_for(admin_user).post(
        f"/api/v1/clients/reviews/{review['id']}/decide/",
        {"decision": "REJECTED", "remarks": "x", "version": review["version"]},
        format="json",
    )
    assert again.status_code == 409


def test_rejection_needs_remarks_and_one_open_review(
    client_for, rm_emp, client_obj, boss, admin_user
):
    rm = client_for(rm_emp.user)
    review = _open(rm, client_obj)
    second = rm.post(
        f"/api/v1/clients/{client_obj.pk}/reviews/",
        {"review_date": TODAY.isoformat()},
        format="json",
    )
    assert second.status_code == 409
    sub = rm.post(
        f"/api/v1/clients/reviews/{review['id']}/submit/",
        {"version": 1, "confirms_no_change": True},
        format="json",
    ).json()
    r = client_for(admin_user).post(
        f"/api/v1/clients/reviews/{review['id']}/decide/",
        {"decision": "APPROVED", "version": sub["version"]},
        format="json",
    )
    assert r.status_code == 400 and "remarks" in r.json()["fields"]


def test_review_due_date_cycle(client_obj):
    onboarded = timezone.localdate(client_obj.onboarded_at)
    assert portfolio.review_due_date(client_obj) == portfolio.add_months(onboarded, 3)
    assert portfolio.add_months(date(2026, 11, 30), 3) == date(2027, 2, 28)
    assert portfolio.review_due_date(client_obj, date(2026, 12, 15)) == date(2027, 3, 15)
