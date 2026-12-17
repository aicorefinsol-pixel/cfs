"""Product Master services (Phase 1). Admin only - never a Boss holder - always with a reason.

The audit EVENT of a creation or change is not written here: the database trigger of the product
table writes it, in the same statement (migration 0002). Every operation first hands the database
its OWN actor and reason through two transaction-local settings (_set_context), on the same
connection and inside the same transaction.atomic() as the INSERT / UPDATE that follows; the
trigger reads and clears them, validates them and overwrites updated_by / last_reason from them.
The services also set version + 1 and write the application audit row (apps.audit) inside the same
transaction. A service must never insert, update or delete an event.

The settings do not prove who the human is: a caller with direct SQL access can name any active
non-Boss user. They guarantee that no change inherits an earlier actor or reason.

There is deliberately no deactivation-blocker hook here: no product can be referenced yet. The
guard against deactivating a product used by an open instruction belongs to the later instruction
phase and is a prerequisite before switching can be activated."""

from django.db import IntegrityError, connection, transaction

from apps.audit import services as audit
from apps.core.errors import FieldValidationError
from apps.crm.models import ProductCategory

from . import access, flags, validation
from .errors import (
    ChangesNotFound,
    DuplicateProductCode,
    ProductIntegrityError,
    ProductNotAllowed,
    ProductNotFound,
    ProductStateError,
    ProductVersionConflict,
)
from .models import InvestmentProduct, InvestmentProductEvent

_UNSET = object()
IDENTITY_FIELDS = ("code", "product_type", "category", "provider", "plan", "option")
ENTITY = "portfolio_product"


def _require_manager(actor) -> None:
    """The entry gate of every Product Master service (reads and writes). The baseline flag comes
    FIRST, before any data is read or changed, and exactly as the API does: with it off the
    Product Master does not exist (404), so a disabled feature leaks nothing, not even who may use
    it. Then the Admin-only permission."""
    if not flags.baseline_enabled():
        raise ChangesNotFound()
    if not access.can_manage_products(actor):
        raise ProductNotAllowed()


def _snapshot(product) -> dict:
    return {
        "name": product.name,
        "exit_load_disclosure": product.exit_load_disclosure,
        "is_active": product.is_active,
    }


def _map_integrity(error: IntegrityError):
    cause = getattr(error, "__cause__", None)
    if getattr(cause, "sqlstate", None) == "23505":  # unique violation: the product code
        raise DuplicateProductCode() from error
    raise ProductIntegrityError() from error


def _locked(product_id: int, version: int) -> InvestmentProduct:
    product = InvestmentProduct.objects.select_for_update().filter(pk=product_id).first()
    if product is None:
        raise ProductNotFound()
    if product.version != version:
        raise ProductVersionConflict()
    return product


def _set_context(actor, reason: str) -> None:
    """Give the database this operation's actor and reason (transaction-local, parameterized). It
    must run in the transaction of the write that follows, on the connection that writes: the
    callers are atomic, and anything else is refused here instead of silently losing the values
    (a set_config outside a transaction would not survive to the next statement)."""
    if not connection.in_atomic_block:
        raise RuntimeError("The product actor and reason must be set inside transaction.atomic().")
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT set_config('portfolio_changes.actor_id', %s, true), "
            "set_config('portfolio_changes.reason', %s, true)",
            [str(actor.pk), reason],
        )


def _change(product, actor, reason: str, fields: list[str]) -> None:
    """Save a change: actor, reason and version + 1 are what the database trigger turns into the
    event (and checks). The context is set straight before the one UPDATE that consumes it."""
    _set_context(actor, reason)
    product.version += 1
    product.updated_by = actor
    product.last_reason = reason
    try:
        product.save(update_fields=[*fields, "version", "updated_by", "last_reason", "updated_at"])
    except IntegrityError as error:
        _map_integrity(error)


@transaction.atomic
def create_product(
    *,
    actor,
    code,
    name,
    product_type,
    category_id,
    provider,
    plan="",
    option="",
    exit_load_disclosure="",
    reason,
) -> InvestmentProduct:
    _require_manager(actor)
    values = {
        "code": validation.code(code),
        "name": validation.text(name, "name", validation.NAME_MAX, "name"),
        "product_type": validation.product_type(product_type),
        "provider": validation.text(provider, "provider", validation.PROVIDER_MAX, "provider"),
        "plan": validation.optional_short_code(plan, "plan"),
        "option": validation.optional_short_code(option, "option"),
        "exit_load_disclosure": validation.disclosure(exit_load_disclosure),
    }
    reason = validation.reason(reason)
    category = ProductCategory.objects.filter(pk=category_id).first()
    if category is None:
        raise FieldValidationError(fields={"category": ["Choose an existing product category."]})
    if not category.is_active:
        # D-09: a NEW product needs an active category. An existing product keeps its category
        # when the category is later deactivated (identity columns never change).
        raise FieldValidationError(fields={"category": ["Choose an active product category."]})
    if InvestmentProduct.objects.filter(code=values["code"]).exists():
        raise DuplicateProductCode()
    _set_context(actor, reason)
    try:
        product = InvestmentProduct.objects.create(
            category=category,
            created_by=actor,
            updated_by=actor,
            last_reason=reason,
            version=1,
            is_active=True,
            **values,
        )
    except IntegrityError as error:
        _map_integrity(error)
    audit.record(
        action="portfolio_product.created",
        entity_type=ENTITY,
        entity_id=product.pk,
        actor=actor,
        new={**values, "category": category.pk, "version": 1},
        extra={"reason": reason},
    )
    return product


@transaction.atomic
def update_product(
    *, actor, product_id, version, reason, name=_UNSET, exit_load_disclosure=_UNSET
) -> InvestmentProduct:
    """Change the name and / or the exit-load disclosure. Identity fields and is_active are not
    accepted here."""
    _require_manager(actor)
    reason = validation.reason(reason)
    product = _locked(product_id, version)
    changes = {}
    if name is not _UNSET:
        new = validation.text(name, "name", validation.NAME_MAX, "name")
        if new != product.name:
            changes["name"] = new
    if exit_load_disclosure is not _UNSET:
        new = validation.disclosure(exit_load_disclosure)
        if new != product.exit_load_disclosure:
            changes["exit_load_disclosure"] = new
    if not changes:
        raise FieldValidationError(
            fields={"name": ["Change the name or the exit-load disclosure."]}
        )
    old = _snapshot(product)
    for field, value in changes.items():
        setattr(product, field, value)
    _change(product, actor, reason, list(changes))
    audit.record(
        action="portfolio_product.updated",
        entity_type=ENTITY,
        entity_id=product.pk,
        actor=actor,
        old=old,
        new=_snapshot(product),
        extra={"reason": reason, "version": product.version},
    )
    return product


def _set_active(*, actor, product_id, version, reason, active: bool) -> InvestmentProduct:
    _require_manager(actor)
    reason = validation.reason(reason)
    product = _locked(product_id, version)
    if product.is_active == active:
        raise ProductStateError(
            "The product is already active." if active else "The product is already inactive."
        )
    old = _snapshot(product)
    product.is_active = active
    _change(product, actor, reason, ["is_active"])
    audit.record(
        action="portfolio_product.reactivated" if active else "portfolio_product.deactivated",
        entity_type=ENTITY,
        entity_id=product.pk,
        actor=actor,
        old=old,
        new=_snapshot(product),
        extra={"reason": reason, "version": product.version},
    )
    return product


@transaction.atomic
def deactivate_product(*, actor, product_id, version, reason) -> InvestmentProduct:
    return _set_active(
        actor=actor, product_id=product_id, version=version, reason=reason, active=False
    )


@transaction.atomic
def reactivate_product(*, actor, product_id, version, reason) -> InvestmentProduct:
    return _set_active(
        actor=actor, product_id=product_id, version=version, reason=reason, active=True
    )


def get_product(actor, product_id) -> InvestmentProduct:
    _require_manager(actor)
    product = InvestmentProduct.objects.select_related("category").filter(pk=product_id).first()
    if product is None:
        raise ProductNotFound()
    return product


def product_history(actor, product_id):
    """The events of one product, oldest first (written by the database trigger)."""
    product = get_product(actor, product_id)
    return InvestmentProductEvent.objects.filter(product=product).select_related("actor")
