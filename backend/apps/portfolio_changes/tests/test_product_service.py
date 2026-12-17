"""Product Master services: who may act, field rules, versions, and the audit events that the
DATABASE writes (the service never inserts one)."""

from types import SimpleNamespace

import pytest
from django.db import connection

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.core.errors import FieldValidationError
from apps.portfolio_changes import access, services
from apps.portfolio_changes.errors import (
    ChangesNotFound,
    DuplicateProductCode,
    ProductNotAllowed,
    ProductNotFound,
    ProductStateError,
    ProductVersionConflict,
)
from apps.portfolio_changes.models import InvestmentProduct, InvestmentProductEvent
from apps.portfolio_changes.tests.conftest import EXAMPLE

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _baseline_open(baseline_on):
    """These tests exercise the service rules, so the baseline flag is on. The flag tests at the end
    of this module switch it off (or break it) themselves."""


def _events(product):
    return list(InvestmentProductEvent.objects.filter(product=product).order_by("version"))


# --- who may manage -----------------------------------------------------------------------------


def test_an_admin_who_is_not_a_boss_may_manage_products(manager):
    assert access.can_manage_products(manager) is True


def test_a_boss_holder_may_not_although_it_inherits_the_permission(boss_admin, fresh):
    user = fresh(boss_admin)
    assert user.has_perm("portfolio_changes.manage_products")  # inherited through Admin
    assert access.can_manage_products(user) is False


@pytest.mark.parametrize(
    "role", [roles.EMPLOYEE, roles.HR, roles.OPERATIONS_MANAGER, roles.MIS_EXECUTIVE]
)
def test_other_roles_may_not(make_user, role):
    assert access.can_manage_products(make_user(role, email=f"{role[:3]}@example.com")) is False


def test_an_inactive_admin_and_an_anonymous_user_may_not(manager):
    manager.is_active = False
    manager.save(update_fields=["is_active"])
    assert access.can_manage_products(manager) is False
    assert access.can_manage_products(None) is False


def test_every_service_refuses_a_boss_holder_and_changes_nothing(boss_admin, new_product, category):
    product = new_product()
    before = (InvestmentProduct.objects.count(), InvestmentProductEvent.objects.count())
    calls = [
        lambda: services.create_product(
            actor=boss_admin, **{**EXAMPLE, "code": "OTHER_CODE", "category_id": category.pk}
        ),
        lambda: services.update_product(
            actor=boss_admin, product_id=product.pk, version=1, reason="x", name="New name"
        ),
        lambda: services.deactivate_product(
            actor=boss_admin, product_id=product.pk, version=1, reason="x"
        ),
        lambda: services.reactivate_product(
            actor=boss_admin, product_id=product.pk, version=1, reason="x"
        ),
        lambda: services.get_product(boss_admin, product.pk),
        lambda: services.product_history(boss_admin, product.pk),
    ]
    for call in calls:
        with pytest.raises(ProductNotAllowed):
            call()
    assert (InvestmentProduct.objects.count(), InvestmentProductEvent.objects.count()) == before


# --- D-16: the Product Master is Admin-managed -------------------------------------------------
# Active + authenticated + Admin group + not Boss + manage_products, ALL together. Not executed
# when written; they need the disposable test database.

REFUSED = ["boss_admin", "permission_holder", "superuser_without_admin", "roleless_user"]


def test_an_authorized_admin_is_the_only_kind_who_may_manage(manager, request):
    assert access.can_manage_products(manager) is True
    for name in REFUSED:
        assert access.can_manage_products(request.getfixturevalue(name)) is False, name


def test_the_permission_alone_does_not_authorize_a_non_admin(permission_holder, fresh):
    user = fresh(permission_holder)
    assert user.has_perm("portfolio_changes.manage_products")  # held through its own group
    assert not user.groups.filter(name=roles.ADMIN).exists()
    assert access.can_manage_products(user) is False


def test_the_superuser_flag_without_admin_membership_does_not_authorize(
    superuser_without_admin, fresh
):
    user = fresh(superuser_without_admin)
    assert user.is_superuser and user.has_perm("portfolio_changes.manage_products")
    assert access.can_manage_products(user) is False


def test_a_roleless_login_does_not_authorize(roleless_user):
    assert access.can_manage_products(roleless_user) is False


def test_an_admin_without_the_permission_is_refused(manager, fresh):
    from django.contrib.auth.models import Group, Permission

    permission = Permission.objects.get(
        content_type__app_label="portfolio_changes", codename="manage_products"
    )
    Group.objects.get(name=roles.ADMIN).permissions.remove(permission)  # rolled back with the test
    assert access.can_manage_products(fresh(manager)) is False


@pytest.mark.parametrize("who", REFUSED)
def test_every_service_refuses_a_login_that_is_not_an_authorized_admin(
    who, request, new_product, category
):
    actor = request.getfixturevalue(who)
    product = new_product()
    before = (InvestmentProduct.objects.count(), InvestmentProductEvent.objects.count())
    calls = [
        lambda: services.create_product(
            actor=actor, **{**EXAMPLE, "code": "OTHER_CODE", "category_id": category.pk}
        ),
        lambda: services.update_product(
            actor=actor, product_id=product.pk, version=1, reason="x", name="New name"
        ),
        lambda: services.deactivate_product(
            actor=actor, product_id=product.pk, version=1, reason="x"
        ),
        lambda: services.reactivate_product(
            actor=actor, product_id=product.pk, version=1, reason="x"
        ),
        lambda: services.get_product(actor, product.pk),
        lambda: services.product_history(actor, product.pk),
    ]
    for call in calls:
        with pytest.raises(ProductNotAllowed):
            call()
    assert (InvestmentProduct.objects.count(), InvestmentProductEvent.objects.count()) == before


# --- creation ----------------------------------------------------------------------------------


def test_creation_writes_the_product_and_the_database_writes_the_created_event(
    new_product, manager
):
    product = new_product()
    assert product.version == 1 and product.is_active
    assert product.created_by == manager and product.updated_by == manager
    (event,) = _events(product)
    assert (event.action, event.version, event.actor_id) == ("CREATED", 1, manager.pk)
    assert event.reason == EXAMPLE["reason"]
    assert event.snapshot_old is None
    assert event.snapshot_new == {
        "name": EXAMPLE["name"],
        "exit_load_disclosure": EXAMPLE["exit_load_disclosure"],
        "is_active": True,
    }
    row = AuditLog.objects.get(action="portfolio_product.created")  # the application audit row
    assert row.entity_id == str(product.pk)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("code", ""),
        ("code", "ab"),
        ("code", "lower_case"),
        ("code", "HAS SPACE"),
        ("code", "X" * 31),
        ("name", "   "),
        ("name", "N" * 201),
        ("product_type", ""),
        ("product_type", "lower"),
        ("provider", ""),
        ("plan", "lower"),
        ("option", "has space"),
        ("exit_load_disclosure", "D" * 4001),
        ("reason", ""),
        ("reason", "   "),
        ("reason", "R" * 1001),
    ],
)
def test_invalid_fields_are_refused_and_nothing_is_saved(new_product, field, value):
    with pytest.raises(FieldValidationError) as caught:
        new_product(**{field: value})
    assert field in caught.value.fields
    assert not InvestmentProduct.objects.exists() and not InvestmentProductEvent.objects.exists()


def test_an_unknown_category_is_refused(manager):
    with pytest.raises(FieldValidationError) as caught:
        services.create_product(actor=manager, **{**EXAMPLE, "category_id": 999999})
    assert "category" in caught.value.fields


def test_an_inactive_category_is_refused_for_a_new_product_and_nothing_is_saved(manager, category):
    """D-09: a new product needs an ACTIVE category."""
    category.is_active = False
    category.save(update_fields=["is_active"])
    with pytest.raises(FieldValidationError) as caught:
        services.create_product(actor=manager, **{**EXAMPLE, "category_id": category.pk})
    assert "category" in caught.value.fields
    assert not InvestmentProduct.objects.exists() and not InvestmentProductEvent.objects.exists()


def test_an_existing_product_keeps_working_when_its_category_is_deactivated(
    new_product, manager, category
):
    product = new_product()
    category.is_active = False
    category.save(update_fields=["is_active"])
    renamed = services.update_product(
        actor=manager, product_id=product.pk, version=1, reason="Rename", name="Renamed"
    )
    assert renamed.version == 2 and renamed.category_id == category.pk
    off = services.deactivate_product(
        actor=manager, product_id=product.pk, version=2, reason="Close"
    )
    assert off.is_active is False


def test_a_duplicate_code_is_refused(new_product):
    new_product()
    with pytest.raises(DuplicateProductCode):
        new_product(name="Another name")
    assert InvestmentProduct.objects.count() == 1


def test_plan_and_option_may_be_blank_because_their_value_sets_are_still_open(new_product):
    product = new_product(plan="", option="")
    assert product.plan == "" and product.option == ""


def test_a_failure_after_the_save_rolls_back_the_product_and_its_event(
    manager, category, monkeypatch
):
    from apps.audit import services as audit

    def boom(**kwargs):
        raise RuntimeError("audit failed")

    monkeypatch.setattr(audit, "record", boom)
    with pytest.raises(RuntimeError):
        services.create_product(actor=manager, **{**EXAMPLE, "category_id": category.pk})
    assert not InvestmentProduct.objects.exists() and not InvestmentProductEvent.objects.exists()


# --- changes -----------------------------------------------------------------------------------


def test_an_update_changes_name_and_disclosure_and_the_database_writes_the_event(
    new_product, manager
):
    product = new_product()
    changed = services.update_product(
        actor=manager,
        product_id=product.pk,
        version=1,
        reason="Name corrected after the factsheet",
        name="Example Fund A (renamed)",
        exit_load_disclosure="New disclosure text.",
    )
    assert changed.version == 2
    created, updated = _events(product)
    assert (updated.action, updated.version, updated.actor_id) == ("UPDATED", 2, manager.pk)
    assert updated.reason == "Name corrected after the factsheet"
    assert updated.snapshot_old["name"] == EXAMPLE["name"]
    assert updated.snapshot_new == {
        "name": "Example Fund A (renamed)",
        "exit_load_disclosure": "New disclosure text.",
        "is_active": True,
    }
    assert created.action == "CREATED"


def test_an_update_of_one_field_leaves_the_other_alone(new_product, manager):
    product = new_product()
    services.update_product(
        actor=manager,
        product_id=product.pk,
        version=1,
        reason="Disclosure refreshed",
        exit_load_disclosure="Refreshed text.",
    )
    product.refresh_from_db()
    assert product.name == EXAMPLE["name"] and product.exit_load_disclosure == "Refreshed text."


def test_an_update_that_changes_nothing_is_refused(new_product, manager):
    product = new_product()
    with pytest.raises(FieldValidationError):
        services.update_product(
            actor=manager, product_id=product.pk, version=1, reason="Nothing", name=EXAMPLE["name"]
        )
    with pytest.raises(FieldValidationError):
        services.update_product(actor=manager, product_id=product.pk, version=1, reason="Nothing")
    product.refresh_from_db()
    assert product.version == 1 and len(_events(product)) == 1


def test_an_update_needs_a_reason_and_a_current_version(new_product, manager):
    product = new_product()
    with pytest.raises(FieldValidationError):
        services.update_product(
            actor=manager, product_id=product.pk, version=1, reason=" ", name="Other"
        )
    with pytest.raises(ProductVersionConflict):
        services.update_product(
            actor=manager, product_id=product.pk, version=7, reason="Stale", name="Other"
        )
    with pytest.raises(ProductNotFound):
        services.update_product(
            actor=manager, product_id=999999, version=1, reason="Missing", name="Other"
        )
    product.refresh_from_db()
    assert product.version == 1 and product.name == EXAMPLE["name"]


def test_deactivate_and_reactivate_are_separate_operations_each_with_an_event(new_product, manager):
    product = new_product()
    off = services.deactivate_product(
        actor=manager, product_id=product.pk, version=1, reason="Closed to new business"
    )
    assert off.is_active is False and off.version == 2
    on = services.reactivate_product(
        actor=manager, product_id=product.pk, version=2, reason="Reopened"
    )
    assert on.is_active is True and on.version == 3
    assert [(e.action, e.version) for e in _events(product)] == [
        ("CREATED", 1),
        ("DEACTIVATED", 2),
        ("REACTIVATED", 3),
    ]
    assert _events(product)[1].snapshot_old["is_active"] is True
    assert _events(product)[1].snapshot_new["is_active"] is False


def test_deactivating_an_inactive_product_and_reactivating_an_active_one_are_refused(
    new_product, manager
):
    product = new_product()
    with pytest.raises(ProductStateError):
        services.reactivate_product(actor=manager, product_id=product.pk, version=1, reason="x")
    services.deactivate_product(actor=manager, product_id=product.pk, version=1, reason="Closed")
    with pytest.raises(ProductStateError):
        services.deactivate_product(actor=manager, product_id=product.pk, version=2, reason="Again")


def test_an_inactive_product_can_still_be_renamed_with_a_reason(new_product, manager):
    product = new_product()
    services.deactivate_product(actor=manager, product_id=product.pk, version=1, reason="Closed")
    renamed = services.update_product(
        actor=manager, product_id=product.pk, version=2, reason="Provider renamed", name="Renamed"
    )
    assert renamed.is_active is False and renamed.name == "Renamed"


def test_history_lists_the_events_oldest_first(new_product, manager):
    product = new_product()
    services.update_product(
        actor=manager, product_id=product.pk, version=1, reason="Rename", name="Renamed"
    )
    assert [e.version for e in services.product_history(manager, product.pk)] == [1, 2]
    with pytest.raises(ProductNotFound):
        services.product_history(manager, 999999)


def test_identity_fields_are_not_parameters_of_any_update_service():
    import inspect

    for function in (
        services.update_product,
        services.deactivate_product,
        services.reactivate_product,
    ):
        names = set(inspect.signature(function).parameters)
        assert not names & set(services.IDENTITY_FIELDS), function


def test_a_service_never_writes_an_event_itself():
    import inspect

    source = inspect.getsource(services)
    assert "InvestmentProductEvent.objects.create" not in source
    assert "InvestmentProductEvent(" not in source


# --- the per-operation actor and reason (transaction-local settings; migration 0002) ------


def _context():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT current_setting('portfolio_changes.actor_id', true), "
            "current_setting('portfolio_changes.reason', true)"
        )
        return cursor.fetchone()


def test_no_operation_leaves_its_actor_or_reason_behind(new_product, manager):
    product = new_product()
    assert _context() in (("", ""), (None, None))  # the trigger consumed the creation's values
    services.update_product(
        actor=manager, product_id=product.pk, version=1, reason="Rename", name="Renamed"
    )
    assert _context() in (("", ""), (None, None))
    services.deactivate_product(actor=manager, product_id=product.pk, version=2, reason="Closed")
    assert _context() in (("", ""), (None, None))


def test_each_operation_in_one_transaction_records_its_own_actor_and_reason(
    new_product, manager, make_user
):
    second = make_user(roles.ADMIN, email="second-admin@example.com")
    product = new_product()
    services.update_product(
        actor=second, product_id=product.pk, version=1, reason="Second admin's reason", name="B"
    )
    services.deactivate_product(
        actor=manager, product_id=product.pk, version=2, reason="First admin's reason"
    )
    created, updated, deactivated = _events(product)
    assert (created.actor_id, created.reason) == (manager.pk, EXAMPLE["reason"])
    assert (updated.actor_id, updated.reason) == (second.pk, "Second admin's reason")
    assert (deactivated.actor_id, deactivated.reason) == (manager.pk, "First admin's reason")
    product.refresh_from_db()
    assert (product.updated_by_id, product.last_reason) == (manager.pk, "First admin's reason")


def test_the_event_matches_what_the_service_was_given(new_product, manager):
    product = new_product(reason="  Spaces around the reason  ")
    (event,) = _events(product)
    assert event.actor_id == manager.pk == product.created_by_id == product.updated_by_id
    assert event.reason == product.last_reason == "Spaces around the reason"


def test_the_service_refuses_to_set_the_context_outside_a_transaction(manager, monkeypatch):
    monkeypatch.setattr(services, "connection", SimpleNamespace(in_atomic_block=False))
    with pytest.raises(RuntimeError, match="transaction.atomic"):
        services._set_context(manager, "No transaction")


def test_a_failure_after_an_update_rolls_back_the_change_and_its_event(
    new_product, manager, monkeypatch
):
    from apps.audit import services as audit

    product = new_product()

    def boom(**kwargs):
        raise RuntimeError("audit failed")

    monkeypatch.setattr(audit, "record", boom)
    with pytest.raises(RuntimeError):
        services.update_product(
            actor=manager, product_id=product.pk, version=1, reason="Rolled back", name="Never"
        )
    product.refresh_from_db()
    assert product.name == EXAMPLE["name"] and product.version == 1
    assert len(_events(product)) == 1


# --- the baseline flag is enforced INSIDE every Product Master service ---------------------------
# The API already answers 404 while PORTFOLIO_BASELINE_ENABLED is not exactly True; a direct service
# call (a shell, a script, a future job) must be refused the same way, before any data is read or
# changed, and before the authorization check (a disabled feature leaks nothing).

NOT_TRUE = [False, None, "", "true", "True", "1", 1, "yes", [], {}, object()]


def _calls(actor, product, category):
    """The six Product Master service entry points, each as a no-argument call."""
    return {
        "create": lambda: services.create_product(
            actor=actor, **{**EXAMPLE, "code": "FLAG_GUARD_NEW", "category_id": category.pk}
        ),
        "update": lambda: services.update_product(
            actor=actor, product_id=product.pk, version=product.version, reason="x", name="Renamed"
        ),
        "deactivate": lambda: services.deactivate_product(
            actor=actor, product_id=product.pk, version=product.version, reason="x"
        ),
        "reactivate": lambda: services.reactivate_product(
            actor=actor, product_id=product.pk, version=product.version, reason="x"
        ),
        "get": lambda: services.get_product(actor, product.pk),
        "history": lambda: list(services.product_history(actor, product.pk)),
    }


def _state(product):
    product.refresh_from_db()
    return (
        InvestmentProduct.objects.count(),
        InvestmentProductEvent.objects.count(),
        AuditLog.objects.count(),
        (product.version, product.name, product.is_active, product.exit_load_disclosure),
    )


@pytest.mark.parametrize("call", ["create", "update", "deactivate", "reactivate", "get", "history"])
def test_every_service_refuses_while_the_baseline_flag_is_off_or_not_exactly_true(
    call, settings, manager, new_product, category
):
    product = new_product()
    run = _calls(manager, product, category)[call]
    for value in NOT_TRUE:
        settings.PORTFOLIO_BASELINE_ENABLED = value
        before = _state(product)
        with pytest.raises(ChangesNotFound) as refused:
            run()
        assert refused.value.status_code == 404 and refused.value.code == "not_found"
        assert _state(product) == before, repr(value)  # nothing was read into a change
    del settings.PORTFOLIO_BASELINE_ENABLED  # the setting is unavailable: still closed
    before = _state(product)
    with pytest.raises(ChangesNotFound):
        run()
    assert _state(product) == before


@pytest.mark.parametrize("call", ["create", "update", "deactivate", "reactivate", "get", "history"])
def test_the_flag_is_checked_before_the_authorization(
    call, settings, manager, ops_member, new_product, category
):
    """With the flag off even a caller who may never manage products is told 'not found', so the
    disabled feature does not reveal who may use it. With it on, only an Admin may."""
    product = new_product()
    settings.PORTFOLIO_BASELINE_ENABLED = False
    with pytest.raises(ChangesNotFound):
        _calls(ops_member, product, category)[call]()
    settings.PORTFOLIO_BASELINE_ENABLED = True
    with pytest.raises(ProductNotAllowed):
        _calls(ops_member, product, category)[call]()


def test_the_changes_flag_alone_does_not_open_the_product_master_services(
    settings, manager, new_product, category
):
    product = new_product()
    settings.PORTFOLIO_BASELINE_ENABLED = False
    settings.PORTFOLIO_CHANGES_ENABLED = True
    before = _state(product)
    for run in _calls(manager, product, category).values():
        with pytest.raises(ChangesNotFound):
            run()
    assert _state(product) == before


def test_with_the_baseline_flag_exactly_on_an_admin_may_use_every_service(
    settings, manager, category
):
    settings.PORTFOLIO_BASELINE_ENABLED = True
    created = services.create_product(
        actor=manager, **{**EXAMPLE, "code": "FLAG_GUARD_ON", "category_id": category.pk}
    )
    assert services.get_product(manager, created.pk).pk == created.pk
    renamed = services.update_product(
        actor=manager, product_id=created.pk, version=created.version, reason="x", name="Renamed"
    )
    off = services.deactivate_product(
        actor=manager, product_id=created.pk, version=renamed.version, reason="x"
    )
    assert off.is_active is False
    on = services.reactivate_product(
        actor=manager, product_id=created.pk, version=off.version, reason="x"
    )
    assert on.is_active is True
    events = list(services.product_history(manager, created.pk))
    assert [e.version for e in events] == [1, 2, 3, 4]


def test_the_service_refusal_matches_the_api_answer_while_the_flag_is_off(
    settings, client_for, manager, new_product, category
):
    product = new_product()
    settings.PORTFOLIO_BASELINE_ENABLED = False
    api = client_for(manager).get(f"/api/v1/portfolio-products/{product.pk}/")
    with pytest.raises(ChangesNotFound) as refused:
        services.get_product(manager, product.pk)
    assert api.status_code == refused.value.status_code == 404
    assert api.json()["code"] == refused.value.code == "not_found"
