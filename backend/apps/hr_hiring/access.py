"""Who may do what in HR Hiring. Decided on the server for every request, from group membership.

- Admin (an Admin who is NOT a Boss holder): creates and assigns requirements, edits the H10 matrix,
  decides holds, cancels, reviews overdue reasons.
- HR (never a Boss, linked to an active employee): works ONLY the requirements assigned to them.
- Boss: read-only (requirements, matrix, review centre). A Boss always also holds Admin, so every
  write below uses `is_admin_writer` (Admin and not Boss); the legacy lead review is untouched.
No new role and no new Django permission row is introduced."""

from rest_framework.permissions import BasePermission

from apps.hr_performance import access as hr_access


def is_hr(user) -> bool:
    return hr_access.can_submit(user)


def is_admin_writer(user) -> bool:
    return hr_access.can_verify(user)


def is_boss(user) -> bool:
    return hr_access.is_boss(user)


def can_read_all(user) -> bool:
    return is_admin_writer(user) or is_boss(user)


def employee_of(user):
    return hr_access.employee_of(user)


class IsHr(BasePermission):
    def has_permission(self, request, view):
        return is_hr(request.user)


class IsAdminWriter(BasePermission):
    def has_permission(self, request, view):
        return is_admin_writer(request.user)


class IsReader(BasePermission):
    """HR (own), Admin and Boss (all). Record scope is enforced again in the selectors."""

    def has_permission(self, request, view):
        return is_hr(request.user) or can_read_all(request.user)


class IsAdminOrBoss(BasePermission):
    def has_permission(self, request, view):
        return can_read_all(request.user)
