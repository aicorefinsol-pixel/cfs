"""Who may do what in HR Performance. Decided on the server for every request, from the user's
group membership read from the database; no frontend role list is consulted.

- HR submitter: an active user in the HR group, never a Boss, linked to an active employee. Sees and
  edits only their OWN submissions.
- Verifier: an active user in the Admin group who is NOT a Boss holder (a Boss always also holds
  Admin; Boss reads but does not verify). Approves or rejects submitted revisions; never edits a
  submitted value, never touches KRA scores.
- Boss reader: an active Boss. Read-only access to every submission, its history and its evidence.

No new Django permission rows are created: access follows the roles, so the existing role seed and
every existing permission matrix stay untouched."""

from rest_framework.permissions import BasePermission

from apps.accounts import roles


def _active(user) -> bool:
    return bool(user is not None and getattr(user, "is_authenticated", False) and user.is_active)


def _in_group(user, name: str) -> bool:
    return user.groups.filter(name=name).exists()


def is_boss(user) -> bool:
    return _active(user) and _in_group(user, roles.BOSS)


def employee_of(user):
    """The active Employee linked to the login, or None."""
    employee = getattr(user, "employee", None)
    return employee if employee is not None and employee.is_active else None


def can_submit(user) -> bool:
    return (
        _active(user)
        and _in_group(user, roles.HR)
        and not _in_group(user, roles.BOSS)
        and employee_of(user) is not None
    )


def can_verify(user) -> bool:
    return _active(user) and _in_group(user, roles.ADMIN) and not _in_group(user, roles.BOSS)


def can_read_all(user) -> bool:
    """Admin (to verify) and Boss (to inspect) may read every submission."""
    return can_verify(user) or is_boss(user)


class IsSubmitter(BasePermission):
    def has_permission(self, request, view):
        return can_submit(request.user)


class IsVerifier(BasePermission):
    def has_permission(self, request, view):
        return can_verify(request.user)


class IsReaderOfAll(BasePermission):
    def has_permission(self, request, view):
        return can_read_all(request.user)


class IsSubmitterOrReader(BasePermission):
    """Record-level scope is enforced again in the services and selectors."""

    def has_permission(self, request, view):
        return can_submit(request.user) or can_read_all(request.user)
