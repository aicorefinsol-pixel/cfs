"""Who may approve the pilot scope and who may acknowledge / manually resolve a baseline
escalation. Decided on the server for every request, never from a frontend permission list.

Both are Admin-only AND never a Boss: a Boss always also holds Admin, so inheriting the permission
is not enough. Making or verifying a baseline is NOT decided here: it belongs to the Operations
department rule (apps.verification), exactly like KYC; no role permission authorizes it."""

from . import perms


def _non_boss_holder(user, permission: str) -> bool:
    from apps.accounts.services import is_boss  # lazy: accounts.services imports a lot

    return bool(
        user is not None
        and getattr(user, "is_authenticated", False)
        and user.is_active
        and not is_boss(user)
        and user.has_perm(permission)
    )


def can_view_holdings(user) -> bool:
    """Package 2: who may READ a client's verified holdings (the client must also be visible to the
    user - the view applies clients.selectors.visible_clients, so an RM sees assigned clients only).

      RM            yes (assigned clients)
      Admin / Boss  yes (their existing visibility)
      MIS           NO: MIS reads clients but holdings need an explicit authorization, and none
      exists
      HR / DME / Operations-for-KYC / any department-only reader / anyone else   NO

    No new permission is introduced; this reuses the existing role framework."""
    if user is None or not getattr(user, "is_authenticated", False) or not user.is_active:
        return False
    from apps.accounts import roles
    from apps.clients import perms as client_perms

    names = set(user.groups.values_list("name", flat=True))
    if names & {roles.ADMIN, roles.BOSS}:
        return True
    if roles.MIS_EXECUTIVE in names:
        return False
    return user.has_perm(client_perms.WORK_OWN_CLIENTS)


def can_approve_pilot_scope(user) -> bool:
    return _non_boss_holder(user, perms.APPROVE_PILOT_SCOPE)


def can_resolve_baseline_escalations(user) -> bool:
    """Authorizes both acknowledgement and manual resolution; no other permission is involved."""
    return _non_boss_holder(user, perms.RESOLVE_BASELINE_ESCALATIONS)
