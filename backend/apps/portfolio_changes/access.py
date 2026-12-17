"""Who may manage the Product Master. Decided on the server for every request; no frontend
permission list is consulted.

The central Product Master is Admin-managed. Management needs ALL of: an active, authenticated
login; membership of the Admin group; no membership of the Boss group; and the
portfolio_changes.manage_products permission. The permission alone never authorizes anybody: a
non-Admin who holds it (through any other group, a direct grant or the superuser flag) is refused,
and so is a Boss, which always also holds Admin and therefore inherits the permission."""

from apps.accounts import roles

from . import perms


def can_manage_products(user) -> bool:
    """True only for an active, authenticated Admin-group member who is NOT a Boss holder and who
    holds manage_products. Group membership is read from the database on every call (never from
    a cached role list); has_perm is only the last of the four tests."""
    from apps.accounts.services import is_boss  # lazy: accounts.services imports a lot

    if user is None or not getattr(user, "is_authenticated", False) or not user.is_active:
        return False
    if not user.groups.filter(name=roles.ADMIN).exists():
        return False
    if is_boss(user):
        return False
    return bool(user.has_perm(perms.MANAGE_PRODUCTS))
