"""Who may do what in HR IAP. Decided on the server for every request.

- HR operator: an active HR user (not Boss) linked to an active employee
(apps.hr_performance.access).
- DM operator: holds leads.import_leads (the Digital Marketing Executive role grants it).
- Admin / Boss: read everything; Admin and Boss configure the DM coordinator.
- RMs get nothing here: their assigned leads appear in the existing RM Leads workspace."""

from rest_framework.permissions import BasePermission

from apps.hr_performance import access as hr_access
from apps.leads import perms as lead_perms


def is_hr(user) -> bool:
    return hr_access.can_submit(user)


def is_dm(user) -> bool:
    return bool(
        user and user.is_authenticated and user.is_active and user.has_perm(lead_perms.IMPORT_LEADS)
    )


def can_read_all(user) -> bool:
    return hr_access.can_read_all(user)


def can_configure(user) -> bool:
    return hr_access.can_verify(user) or hr_access.is_boss(user)


def employee_of(user):
    return hr_access.employee_of(user)


class IsHr(BasePermission):
    def has_permission(self, request, view):
        return is_hr(request.user)


class IsDm(BasePermission):
    def has_permission(self, request, view):
        return is_dm(request.user)


class IsConfigurer(BasePermission):
    def has_permission(self, request, view):
        return can_configure(request.user)


class IsAnyParticipant(BasePermission):
    def has_permission(self, request, view):
        u = request.user
        return is_hr(u) or is_dm(u) or can_read_all(u)
