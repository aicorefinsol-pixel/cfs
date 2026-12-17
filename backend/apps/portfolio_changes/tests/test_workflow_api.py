"""Package 3: the workflow API - the flags, the access matrix, client visibility and the response
contract the frontend codes against."""

from decimal import Decimal

import pytest

from apps.accounts import roles
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.portfolio_changes.models import MandateTask, ProductChangeTask
from apps.portfolio_changes.tests.p3_fixtures import *  # noqa: F401,F403
from apps.portfolio_changes.tests.p3_fixtures import approved_review, section

pytestmark = pytest.mark.django_db
API = "/api/v1"


def spec(holdings_client, category, **over):
    client, positions = holdings_client
    return section(
        "LUMP_SUM",
        existing_position_id=positions["F-1001"].pk,
        manual_product_name="XYZ Fund",
        category_id=category.pk,
        amount="40000.00",
        **over,
    )


@pytest.mark.parametrize(
    "path",
    [
        "/portfolio-reviews/access/",
        "/portfolio-reviews/products/",
        "/portfolio-reviews/categories/",
        "/portfolio-reviews/1/changes/",
        "/portfolio-tasks/",
        "/portfolio-tasks/1/",
        "/portfolio-execution-reviews/",
        "/portfolio-escalations/",
    ],
)
def test_every_endpoint_is_a_404_while_the_flags_are_off(client_for, admin1, ops1, path, settings):
    settings.PORTFOLIO_BASELINE_ENABLED = True  # the changes flag alone is off
    settings.PORTFOLIO_CHANGES_ENABLED = False
    assert client_for(admin1).get(API + path).status_code == 404
    assert client_for(ops1).get(API + path).status_code == 404


def test_the_access_answer_per_role(changes_on, client_for, admin1, boss_admin, ops1, rm_user):
    def access(user):
        return client_for(user).get(f"{API}/portfolio-reviews/access/").json()

    assert [a["label"] for a in access(rm_user)["areas"]] == [
        "Lump Sum",
        "SIP (Monthly)",
        "Insurance Premium / Cover",
        "Loan Sanctioned",
        "Loan Outstanding",
    ]
    assert access(ops1)["can_execute"] and access(ops1)["can_independent_review"]
    assert not access(ops1)["can_handle_escalations"]
    assert access(admin1)["can_handle_escalations"] and not access(admin1)["can_execute"]
    boss = access(boss_admin)
    assert (
        not boss["can_execute"]
        and not boss["can_independent_review"]
        and not boss["can_handle_escalations"]
    )
    assert not access(rm_user)["can_execute"]


def test_review_visibility_and_the_full_api_flow(
    changes_on, client_for, rm_user, admin1, ops1, ops2, holdings_client, category, make_user
):
    client, positions = holdings_client
    other_rm = make_user(roles.RELATIONSHIP_MANAGER, email="p3-rm-other@example.com")
    EmployeeFactory(
        user=other_rm, email=other_rm.email, department=Department.objects.get(code="RM")
    )
    from apps.clients import portfolio as cp

    review = cp.create_review(actor=rm_user, client_id=client.pk, review_date=cp.date.today())
    url = f"{API}/portfolio-reviews/{review.pk}/changes/"
    assert client_for(other_rm).get(url).status_code == 404  # another RM's client is invisible
    assert client_for(ops1).get(url).status_code in (
        403,
        404,
    )  # a department-only reader never reads it
    rm = client_for(rm_user)
    body = rm.get(url).json()
    assert (
        body["status"] == "DRAFT"
        and body["capabilities"]["can_edit"]
        and body["current_revision"]["sections"] == []
    )
    put = rm.put(
        url + "draft/",
        {
            "revision_version": body["current_revision"]["version"],
            "notes": "",
            "confirms_no_change": False,
            "sections": [spec(holdings_client, category)],
        },
        format="json",
    )
    assert put.status_code == 200, put.content
    sections = put.json()["current_revision"]["sections"]
    assert sections[0]["area_label"] == "Lump Sum" and sections[0]["amount"] == "40000.00"
    assert (
        sections[0]["existing"]["position_id"] == positions["F-1001"].pk
        and sections[0]["product_display"] == "XYZ Fund"
    )
    sub = rm.post(url + "submit/", {"review_version": put.json()["review_version"]}, format="json")
    assert sub.status_code == 200 and sub.json()["status"] == "SUBMITTED"
    assert not sub.json()["capabilities"]["can_edit"]
    admin = client_for(admin1)
    assert admin.get(url).json()["capabilities"]["can_accept_all"] is True
    assert (
        rm.post(
            f"{API}/portfolio-reviews/{review.pk}/accept-all/",
            {"review_version": sub.json()["review_version"], "remarks": "x"},
            format="json",
        ).status_code
        == 403
    )
    bad = admin.post(
        f"{API}/portfolio-reviews/{review.pk}/reject-all/",
        {"review_version": sub.json()["review_version"], "reason": ""},
        format="json",
    )
    assert bad.status_code == 400
    done = admin.post(
        f"{API}/portfolio-reviews/{review.pk}/accept-all/",
        {"review_version": sub.json()["review_version"], "remarks": "Fine"},
        format="json",
    )
    assert done.status_code == 200 and done.json()["status"] == "APPROVED"
    (task_summary,) = done.json()["tasks"]
    assert task_summary["status"] == "PENDING" and task_summary["review_status"] is None
    # Operations
    assert admin.get(f"{API}/portfolio-tasks/").status_code == 403  # Admin has no Operations queue
    ops = client_for(ops1)
    listing = ops.get(f"{API}/portfolio-tasks/?status=PENDING").json()["results"]
    assert [t["id"] for t in listing] == [task_summary["id"]] and listing[0]["can_execute"] is True
    ex = ops.post(
        f"{API}/portfolio-tasks/{task_summary['id']}/execute/",
        {
            "version": listing[0]["version"],
            "execution_date": cp.date.today().isoformat(),
            "closure": "PARTIAL",
            "executed_amount": "40000.00",
            "identifier_kind": "FOLIO",
            "identifier_value": "F-API-1",
            "evidence_reference": "Contract note 1",
            "remarks": "",
        },
        format="json",
    )
    assert ex.status_code == 200, ex.content
    detail = ex.json()
    assert (
        detail["status"] == "EXECUTED"
        and detail["review"]["status"] == "PENDING"
        and detail["review"]["can_review"] is False
    )
    assert detail["execution"]["executed_amount"] == "40000.00" and detail["escalation"] is None
    holdings_rows = client_for(rm_user).get(f"{API}/clients/{client.pk}/holdings/").json()["rows"]
    assert {r["identifier_value"]: r["value"] for r in holdings_rows}["F-API-1"] == "40000.00"
    pending = (
        client_for(ops2).get(f"{API}/portfolio-execution-reviews/?status=PENDING").json()["results"]
    )
    assert pending[0]["can_review"] is True
    same = (
        client_for(ops1).get(f"{API}/portfolio-execution-reviews/?status=PENDING").json()["results"]
    )
    assert same[0]["can_review"] is False  # the executor sees it but may not decide it
    decided = client_for(ops2).post(
        f"{API}/portfolio-execution-reviews/{pending[0]['id']}/decide/",
        {"version": pending[0]["version"], "outcome": "SATISFACTORY", "remarks": "Checked"},
        format="json",
    )
    assert decided.status_code == 200 and decided.json()["status"] == "SATISFACTORY"
    assert client_for(ops1).post(
        f"{API}/portfolio-execution-reviews/{pending[0]['id']}/decide/",
        {"version": 2, "outcome": "SATISFACTORY", "remarks": "me"},
        format="json",
    ).status_code in (403, 409)


def test_reject_all_over_the_api_returns_the_review_for_correction(
    changes_on, client_for, rm_user, admin1, holdings_client, category
):
    client, _ = holdings_client
    from apps.portfolio_changes.tests.p3_fixtures import draft_and_submit, open_review

    review = draft_and_submit(
        rm_user, open_review(rm_user, client), [spec(holdings_client, category)]
    )
    res = client_for(admin1).post(
        f"{API}/portfolio-reviews/{review.pk}/reject-all/",
        {"review_version": review.version, "reason": "Not enough evidence"},
        format="json",
    )
    body = res.json()
    assert (
        res.status_code == 200
        and body["status"] == "RETURNED"
        and body["capabilities"]["can_accept_all"] is False
    )
    rm = client_for(rm_user)
    assert (
        rm.get(f"{API}/portfolio-reviews/{review.pk}/changes/").json()["capabilities"]["can_revise"]
        is True
    )
    revised = rm.post(
        f"{API}/portfolio-reviews/{review.pk}/changes/revise/",
        {"review_version": body["review_version"]},
        format="json",
    )
    assert revised.status_code == 200
    payload = revised.json()
    assert (
        payload["current_revision"]["number"] == 2
        and len(payload["current_revision"]["sections"]) == 1
    )
    assert payload["history"][0]["decision"]["comment"] == "Not enough evidence"
    assert not ProductChangeTask.objects.exists()


def test_the_escalation_list_is_for_authorized_admins_only(
    changes_on, client_for, rm_user, admin1, admin2, boss_admin, ops1, holdings_client, category
):
    from apps.org.models import Employee

    Employee.objects.filter(department__code="OPS").exclude(user=ops1).update(is_active=False)
    review = approved_review(rm_user, admin1, holdings_client[0], [spec(holdings_client, category)])
    task = ProductChangeTask.objects.get(portfolio_review=review)
    from apps.portfolio_changes.tests.p3_fixtures import execute

    execute(ops1, task, closure="PARTIAL", executed_amount="1.00", identifier_value="F-E-1")
    for user in (rm_user, ops1, boss_admin):
        assert client_for(user).get(f"{API}/portfolio-escalations/").status_code == 403
    items = client_for(admin2).get(f"{API}/portfolio-escalations/?status=OPEN").json()["results"]
    assert (
        len(items) == 1
        and items[0]["can_resolve"] is True
        and items[0]["eligible_admin_exists"] is True
    )
    involved = client_for(admin1).get(f"{API}/portfolio-escalations/").json()["results"][0]
    assert involved["can_resolve"] is False  # the Admin who approved the review is involved
    ok = client_for(admin2).post(
        f"{API}/portfolio-escalations/{items[0]['id']}/resolve/",
        {"version": items[0]["version"], "note": "Raised with HR"},
        format="json",
    )
    assert ok.status_code == 200 and ok.json()["status"] == "RESOLVED"
    assert Decimal(holdings_rows_total(client_for, rm_user, holdings_client[0])) >= 0


def holdings_rows_total(client_for, rm_user, client):
    return (
        client_for(rm_user)
        .get(f"{API}/clients/{client.pk}/holdings/")
        .json()["totals"]["investments"]
    )


# --- the product and category lookups used by the RM's proposal screen ----------------------------


def test_the_product_and_category_lookups_serve_readers_only(
    changes_on,
    client_for,
    api_client,
    rm_user,
    admin1,
    boss_admin,
    ops1,
    product,
    product_b,
    category,
):
    products, categories = (
        f"{API}/portfolio-reviews/products/",
        f"{API}/portfolio-reviews/categories/",
    )
    rm = client_for(rm_user)
    listing = rm.get(products)
    assert listing.status_code == 200
    by_code = {row["code"]: row for row in listing.json()}
    assert {product.code, product_b.code} <= set(by_code)
    assert by_code[product.code] == {
        "id": product.pk,
        "code": product.code,
        "name": product.name,
        "provider": product.provider,
        "category": {"id": category.pk, "code": category.code, "name": category.name},
    }

    def found(term):
        return [row["code"] for row in rm.get(products, {"q": term}).json()]

    assert product_b.code in found("  fund b  ") and product.code not in found("fund b")  # by name
    assert product.code in found(product.code.lower())  # by code, case-insensitively
    assert product_b.code not in found(product.code.lower())
    assert found("no-such-product-zzz") == []

    choices = rm.get(categories)
    assert choices.status_code == 200
    assert {"id": category.pk, "code": category.code, "name": category.name} in choices.json()
    assert all(set(row) == {"id", "code", "name"} for row in choices.json())

    for reader in (admin1, boss_admin):  # the all-client readers see the same lookups
        assert client_for(reader).get(products).status_code == 200
        assert client_for(reader).get(categories).status_code == 200
    for denied in (ops1,):  # Operations is not a reader of the review screens
        assert client_for(denied).get(products).status_code == 403
        assert client_for(denied).get(categories).status_code == 403
    assert api_client.get(products).status_code in (401, 403)


# --- an unknown id is a 404 on every workflow endpoint ----------------------------------------

UNKNOWN_ID = 999999
EXECUTE_BODY = {
    "version": 1,
    "execution_date": "2026-01-01",
    "identifier_kind": "FOLIO",
    "identifier_value": "F-1",
    "evidence_reference": "Contract note",
}


@pytest.mark.parametrize(
    ("who", "method", "path", "body"),
    [
        ("ops1", "get", "/portfolio-tasks/{}/", None),
        ("ops1", "post", "/portfolio-tasks/{}/execute/", EXECUTE_BODY),
        ("ops1", "post", "/portfolio-tasks/{}/cancellation-requests/", {"reason": "x"}),
        ("ops1", "post", "/portfolio-tasks/{}/mandate-tasks/", {"requirement_note": "x"}),
        ("ops1", "post", "/portfolio-mandate-tasks/{}/send/", {"version": 1, "reference": "r"}),
        ("ops1", "post", "/portfolio-mandate-tasks/{}/register/", {"version": 1, "reference": "r"}),
        ("ops1", "post", "/portfolio-mandate-tasks/{}/activate/", {"version": 1, "reference": "r"}),
        (
            "ops1",
            "post",
            "/portfolio-execution-reviews/{}/decide/",
            {"version": 1, "outcome": "SATISFACTORY", "remarks": "x"},
        ),
        (
            "admin1",
            "post",
            "/portfolio-cancellations/{}/decide/",
            {"version": 1, "approve": True, "note": "x"},
        ),
        ("admin1", "post", "/portfolio-escalations/{}/resolve/", {"version": 1, "note": "x"}),
        ("rm_user", "get", "/portfolio-reviews/{}/changes/", None),
        ("rm_user", "post", "/portfolio-reviews/{}/changes/submit/", {"review_version": 1}),
        ("rm_user", "post", "/portfolio-reviews/{}/changes/retry/", {"task_id": 1}),
        ("rm_user", "post", "/portfolio-tasks/{}/retry/", None),
    ],
)
def test_an_unknown_id_is_a_404_on_every_workflow_endpoint(
    changes_on, client_for, request, who, method, path, body
):
    caller = client_for(request.getfixturevalue(who))
    url = API + path.format(UNKNOWN_ID)
    response = caller.get(url) if method == "get" else caller.post(url, body, format="json")
    assert response.status_code == 404, response.content
    assert response.json()["code"] == "not_found"
    assert not ProductChangeTask.objects.exists() and not MandateTask.objects.exists()


# --- the mandate API: explicit creation, three ordered stages, never the execution status ---------


def test_the_mandate_api_stages_and_denials(
    changes_on, client_for, rm_user, admin1, ops1, ops2, holdings_client, category
):
    review = approved_review(rm_user, admin1, holdings_client[0], [spec(holdings_client, category)])
    task = ProductChangeTask.objects.get(portfolio_review=review)
    create_url = f"{API}/portfolio-tasks/{task.pk}/mandate-tasks/"
    for outsider in (rm_user, admin1):  # only an eligible Operations employee
        denied = client_for(outsider).post(
            create_url, {"requirement_note": "needs one"}, format="json"
        )
        assert denied.status_code == 403
    ops = client_for(ops1)
    assert ops.post(create_url, {"requirement_note": " "}, format="json").status_code == 400
    assert not MandateTask.objects.exists()  # never created automatically or by a refused call

    created = ops.post(create_url, {"requirement_note": "New SIP needs a mandate"}, format="json")
    assert created.status_code == 201, created.content
    mandate = created.json()
    assert (
        mandate["task_id"] == task.pk and mandate["requirement_note"] == "New SIP needs a mandate"
    )
    assert mandate["submission"]["status"] == "NOT_SENT" and mandate["can_act"] is True
    mid, version = mandate["id"], mandate["version"]

    def act(user, stage, mandate_version, reference="Ref-1", mandate_id=mid):
        body = {"version": mandate_version, "reference": reference}
        url = f"{API}/portfolio-mandate-tasks/{mandate_id}/{stage}/"
        return client_for(user).post(url, body, format="json")

    assert act(ops1, "activate", version).status_code == 409  # not registered yet
    assert act(ops2, "register", version).status_code == 409  # not sent yet
    assert act(rm_user, "send", version).status_code == 403  # the RM never works the mandate
    assert act(admin1, "send", version).status_code == 403  # nor an Admin
    whole = client_for(ops1).post(
        f"{API}/portfolio-mandate-tasks/{mid}/send/",
        {"version": "1", "reference": "r"},
        format="json",
    )
    assert whole.status_code == 400  # the version is a whole number
    assert act(ops1, "send", version, reference=" ").status_code == 400  # a reference is mandatory

    sent = act(ops1, "send", version, "Sent 11/11")
    assert sent.status_code == 200, sent.content
    assert sent.json()["submission"]["status"] == "SENT" and sent.json()["version"] == version + 1
    assert act(ops1, "register", version + 1).status_code == 403  # a different person registers
    assert act(ops2, "register", version).status_code == 409  # a stale version
    registered = act(ops2, "register", version + 1, "UMRN-9")
    assert registered.status_code == 200
    assert registered.json()["registration"]["status"] == "REGISTERED"
    assert act(ops2, "register", version + 2).status_code == 409  # a stage is recorded once
    activated = act(ops1, "activate", version + 2, "Live")
    assert activated.status_code == 200
    assert activated.json()["activation"]["status"] == "ACTIVATED"

    detail = ops.get(f"{API}/portfolio-tasks/{task.pk}/").json()
    assert detail["status"] == "PENDING"  # the product-change status is independent of the mandate
    assert [m["activation"]["status"] for m in detail["mandate_tasks"]] == ["ACTIVATED"]
    assert [m["submission"]["reference"] for m in detail["mandate_tasks"]] == ["Sent 11/11"]
