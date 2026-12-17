"""All writes to users go through here. Each one is audited in the same transaction."""

from django.contrib.auth import authenticate, password_validation, update_session_auth_hash
from django.contrib.auth import login as django_login
from django.contrib.auth import logout as django_logout
from django.contrib.auth.models import Group
from django.contrib.sessions.models import Session
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.audit import actions
from apps.audit.services import record
from apps.core.errors import AppError, ConflictError, FieldValidationError

from . import roles as role_defs
from .managers import normalize_email
from .models import User

PASSWORD_MARKER = {"password": "changed"}


class InvalidCredentials(AppError):
    code = "invalid_credentials"
    message = "Email or password is incorrect."


class BossAuthorityRequired(AppError):
    """D-01: only a Boss grants or removes Boss, or manages a Boss account."""

    status_code = 403
    code = "boss_authority_required"
    message = (
        "The Boss role is retired. Only a holder of accounts.manage_boss_role can change a legacy "
        "Boss account, and the role cannot be granted."
    )


class LastBossProtected(ConflictError):
    code = "last_boss"
    message = "The last active Boss cannot lose the Boss role or be deactivated."


class LastAdminProtected(ConflictError):
    """A-4 (18 Oct): user management must never lock every administrator out."""

    code = "last_admin"
    message = "The last active Admin cannot lose the Admin role or be deactivated."


def is_boss(user) -> bool:
    return user is not None and user.groups.filter(name=role_defs.BOSS).exists()


def _boss_authority(actor) -> bool:
    return actor is not None and actor.has_perm(role_defs.PERM_MANAGE_BOSS_ROLE)


def _require_boss_authority(actor, *, target=None, attempted: str) -> None:
    """Refuse (403, audited) unless the actor holds Boss authority. Used for every Boss grant
    or removal and for any change to a Boss account (email, password, roles, activation), so
    an Admin cannot take over the Boss identity through user management (privilege escalation
    guard)."""
    if _boss_authority(actor):
        return
    record(
        action="user.boss_authority_refused",
        entity_type="user",
        entity_id=target.pk if target is not None else "new",
        actor=actor,
        new={"attempted": attempted, "refused": True},
    )
    raise BossAuthorityRequired()


def _refuse_own_insurance_role_change(*, actor, user, roles) -> None:
    """Nobody grants or removes the Insurance or Insurance Manager role on their OWN account
    (apps/insurance/guards.py). Audited; raised before the update transaction so the refusal row
    is kept. The guard module is imported here, not at module level (no import cycle)."""
    from apps.insurance.errors import SelfInsuranceChangeRefused
    from apps.insurance.guards import check_role_change

    try:
        check_role_change(actor=actor, user=user, new_roles=list(roles))
    except SelfInsuranceChangeRefused as exc:
        details = exc.audit_details
        record(
            action=details["action"],
            entity_type=details["entity_type"],
            entity_id=details["entity_id"],
            actor=details["actor"],
            new=details["new"],
        )
        raise


INSURANCE_MANAGER_REQUIRES_APPROVAL = "insurance_manager_requires_approval"
_INSURANCE_MANAGER_MESSAGE = (
    "The Insurance Manager role cannot be given here. Submit a role-grant request "
    "(POST /api/v1/users/role-grant-requests/); a different Admin must approve it."
)


def _insurance_manager_grant_error() -> FieldValidationError:
    return FieldValidationError(
        _INSURANCE_MANAGER_MESSAGE,
        code=INSURANCE_MANAGER_REQUIRES_APPROVAL,
        fields={"roles": [_INSURANCE_MANAGER_MESSAGE]},
    )


def _refuse_direct_insurance_manager_grant(*, actor, user, roles) -> None:
    """The Insurance Manager role is granted ONLY by an executed role-grant request
    (apps.accounts.role_grants). Naming it in a create or in a role change that newly adds it is
    refused (400) and audited; keeping a role the user already holds is not a grant, and removing
    it stays a single-actor change. Raised before the transaction so the audit row is kept."""
    if role_defs.INSURANCE_MANAGER not in set(roles or ()):
        return
    if user is not None and user.groups.filter(name=role_defs.INSURANCE_MANAGER).exists():
        return
    record(
        action="user.insurance_manager_direct_grant_refused",
        entity_type="user",
        entity_id=user.pk if user is not None else "new",
        actor=actor,
        new={"attempted": "direct_insurance_manager_grant", "refused": True},
    )
    raise _insurance_manager_grant_error()


class IndependentAdminRequired(AppError):
    """M-1: the action would let an Admin who has Digital Marketing access lift, or work round,
    that restriction. A DIFFERENT Admin without Digital Marketing access must do it."""

    status_code = 403
    code = "independent_admin_required"
    message = (
        "An Admin who also has Digital Marketing access cannot do this. Another Admin without "
        "Digital Marketing access must."
    )


def _guard_restricted_admin(
    actor,
    *,
    attempted: str,
    target=None,
    roles=None,
    email_changes: bool = False,
    reactivates: bool = False,
    sets_password: bool = False,
) -> None:
    """Only limits an actor who is an Admin AND holds Digital Marketing access. Refused:
    removing their own Digital Marketing role; creating, or turning another account into, an
    Admin without Digital Marketing access; and taking over such an Admin (login email,
    password or reactivation). Everything else is unchanged. Grants nothing and creates nothing.
    Audited; raised before the action's transaction so the refusal row is kept."""
    from apps.leads.internal import (  # local: leads depends on accounts
        holds_marketing_access,
        holds_marketing_access_directly,
    )

    if actor is None or not actor.groups.filter(name=role_defs.ADMIN).exists():
        return
    if not holds_marketing_access(actor):
        return
    marketing = role_defs.DIGITAL_MARKETING_EXECUTIVE
    current = set(target.role_names) if target is not None else set()
    new = current if roles is None else set(roles)
    # EFFECTIVE access: from a role, a custom group, a direct grant or superuser
    restricted_now = target is not None and holds_marketing_access(target)
    if target is not None and new == current:
        restricted_after = restricted_now  # the groups are not rewritten
    else:
        # saving roles REPLACES every group (custom ones too): only the new roles and what the
        # account holds directly remain
        restricted_after = marketing in new or (
            target is not None and holds_marketing_access_directly(target)
        )
    open_admin_now = role_defs.ADMIN in current and not restricted_now
    open_admin_after = role_defs.ADMIN in new and not restricted_after
    if target is not None and target.pk == actor.pk:
        refused = restricted_now and not restricted_after
    else:
        refused = (open_admin_after and not open_admin_now) or (
            open_admin_now and (email_changes or reactivates or sets_password)
        )
    if not refused:
        return
    record(
        action="user.independent_admin_required",
        entity_type="user",
        entity_id=target.pk if target is not None else "new",
        actor=actor,
        new={"attempted": attempted, "refused": True},
    )
    raise IndependentAdminRequired()


def _active_boss_count(exclude_pk=None) -> int:
    qs = User.objects.filter(is_active=True, groups__name=role_defs.BOSS)
    if exclude_pk is not None:
        qs = qs.exclude(pk=exclude_pk)
    return qs.distinct().count()


def _active_admin_count(exclude_pk=None) -> int:
    qs = User.objects.filter(is_active=True, groups__name=role_defs.ADMIN)
    if exclude_pk is not None:
        qs = qs.exclude(pk=exclude_pk)
    return qs.distinct().count()


def _email_taken() -> ConflictError:
    return ConflictError("A user with this email already exists.", code="email_taken")


def _validate_roles(roles, current=()) -> list[str]:
    roles = list(roles or [])
    unknown = sorted(set(roles) - set(role_defs.ROLE_NAMES))
    if unknown:
        raise FieldValidationError(fields={"roles": [f"Unknown role: {name}" for name in unknown]})
    chosen = set(roles)
    current = set(current)
    conflicts = [
        f"{a} and {b} cannot be held by the same user."
        for a, b in role_defs.EXCLUSIVE_ROLE_PAIRS
        if a in chosen and b in chosen and not (a in current and b in current)
    ]
    if conflicts:
        raise FieldValidationError(
            "These roles cannot be combined.",
            code="role_conflict",
            fields={"roles": conflicts},
        )
    return sorted(chosen)


def _validate_password(password: str, user: User, field: str) -> None:
    try:
        password_validation.validate_password(password, user)
    except DjangoValidationError as exc:
        raise FieldValidationError(fields={field: list(exc.messages)}) from exc


def _set_roles(user: User, role_names: list[str]) -> None:
    user.groups.set(Group.objects.filter(name__in=role_names))


def _user_snapshot(user: User, role_names: list[str]) -> dict:
    return {
        "email": user.email,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "roles": role_names,
        "is_active": user.is_active,
    }


def _end_sessions(user: User) -> None:
    for session in Session.objects.filter(expire_date__gt=timezone.now()).iterator():
        if session.get_decoded().get("_auth_user_id") == str(user.pk):
            session.delete()


# --- Authentication -------------------------------------------------------------------------


def login_user(request, *, email: str, password: str) -> User:
    email = normalize_email(email)
    user = authenticate(request, username=email, password=password)
    if user is None:
        matched = User.objects.filter(email=email).first()
        record(
            action=actions.AUTH_LOGIN_FAILED,
            entity_type="user",
            entity_id=matched.pk if matched else "unknown",
            actor=matched,
            use_request_user=False,
            extra={"attempted_email": email},
        )
        raise InvalidCredentials()
    with transaction.atomic():
        django_login(request, user)
        record(action=actions.AUTH_LOGIN, entity_type="user", entity_id=user.pk, actor=user)
    return user


def logout_user(request) -> None:
    user = request.user
    with transaction.atomic():
        record(action=actions.AUTH_LOGOUT, entity_type="user", entity_id=user.pk, actor=user)
        django_logout(request)


def change_own_password(request, *, current_password: str, new_password: str) -> None:
    user = request.user
    if not user.check_password(current_password):
        raise FieldValidationError(fields={"current_password": ["Current password is incorrect."]})
    _validate_password(new_password, user, "new_password")
    with transaction.atomic():
        user.set_password(new_password)
        user.save(update_fields=["password", "updated_at"])
        record(
            action=actions.USER_PASSWORD_CHANGED,
            entity_type="user",
            entity_id=user.pk,
            actor=user,
            new=PASSWORD_MARKER,
        )
    update_session_auth_hash(request, user)  # keep this session signed in


# --- User management (Admin) ----------------------------------------------------------------


def _create(*, email, first_name, last_name, roles, password) -> tuple[User, list[str]]:
    email = normalize_email(email)
    if not email:
        raise FieldValidationError(fields={"email": ["This field is required."]})
    if User.objects.filter(email=email).exists():
        raise _email_taken()
    role_names = _validate_roles(roles)
    user = User(email=email, first_name=first_name or "", last_name=last_name or "")
    _validate_password(password, user, "password")
    user.set_password(password)
    try:
        with transaction.atomic():
            user.save()
    except IntegrityError as exc:  # two requests racing on the same email
        raise _email_taken() from exc
    _set_roles(user, role_names)
    return user, role_names


def create_user(
    *,
    actor: User,
    email: str,
    first_name: str = "",
    last_name: str = "",
    roles=(),
    password: str,
    department=None,
) -> User:
    if role_defs.BOSS in set(roles or ()):
        _require_boss_authority(actor, attempted="create_boss_user")
    _refuse_direct_insurance_manager_grant(actor=actor, user=None, roles=roles)
    _guard_restricted_admin(actor, attempted="create_user", roles=roles)
    with transaction.atomic():
        user, role_names = _create(
            email=email,
            first_name=first_name,
            last_name=last_name,
            roles=roles,
            password=password,
        )
        record(
            action=actions.USER_CREATED,
            entity_type="user",
            entity_id=user.pk,
            actor=actor,
            new=_user_snapshot(user, role_names),
        )
        if department is not None:  # 27 Oct 2026: with its employee record (all or nothing)
            from .departments import create_linked_employee

            create_linked_employee(actor=actor, user=user, department_id=department)
    return user


def create_initial_admin(
    *, email: str, password: str, first_name: str = "", last_name: str = ""
) -> User:
    """Used once by the create_initial_admin command. Audited as a system action."""
    with transaction.atomic():
        user, role_names = _create(
            email=email,
            first_name=first_name,
            last_name=last_name,
            roles=[role_defs.ADMIN],
            password=password,
        )
        record(
            action=actions.SYSTEM_INITIAL_ADMIN_CREATED,
            entity_type="user",
            entity_id=user.pk,
            actor=None,
            use_request_user=False,
            new=_user_snapshot(user, role_names),
        )
    return user


_UNSET = object()


def _protected_email() -> str:
    # The scheduler's system account is looked up by its email (task generation); never rename it.
    from apps.recurring.generator import SCHEDULER_EMAIL  # local import: no app import cycle

    return SCHEDULER_EMAIL


def _change_email(*, actor: User, user: User, email: str, old: dict, new: dict) -> None:
    """Admin email change (the login identifier). Normalised like every other email; refused for
    the protected system account and for an address another user already uses (any letter
    case). When the user has a linked Employee, its email changes in the same transaction (so the
    rule that a linked employee's email equals its login's email, Q3, always holds) and the
    address must not belong to another employee either. A user without an employee record may
    take the address of an unlinked employee: that is how the two are linked later (Q3)."""
    from apps.org.models import Employee  # local import: org already depends on accounts

    email = normalize_email(email)
    if not email:
        raise FieldValidationError(fields={"email": ["This field is required."]})
    if email == user.email:
        return
    if user.email == _protected_email():
        raise FieldValidationError(
            "The system account's email cannot be changed.",
            code="protected_account",
            fields={"email": ["The system account's email cannot be changed."]},
        )
    if User.objects.filter(email__iexact=email).exclude(pk=user.pk).exists():
        raise _email_taken_field()
    employee = Employee.objects.select_for_update().filter(user=user).first()
    if employee is not None:
        if Employee.objects.filter(email__iexact=email).exclude(pk=employee.pk).exists():
            raise ConflictError(
                "An employee with this email already exists.",
                code="email_taken",
                fields={"email": ["An employee with this email already exists."]},
            )
    old["email"], new["email"] = user.email, email
    user.email = email
    if employee is not None and employee.email != email:
        old_employee_email = employee.email
        employee.email = email
        employee.version += 1
        try:
            with transaction.atomic():
                employee.save()
        except IntegrityError as exc:  # two requests racing on the same employee email
            raise ConflictError(
                "An employee with this email already exists.",
                code="email_taken",
                fields={"email": ["An employee with this email already exists."]},
            ) from exc
        record(
            action="employee.updated",
            entity_type="employee",
            entity_id=employee.pk,
            actor=actor,
            old={"email": old_employee_email},
            new={"email": email},
            extra={"department_id": employee.department_id, "source": "user_email_change"},
        )


def _email_taken_field() -> ConflictError:
    return ConflictError(
        "A user with this email already exists.",
        code="email_taken",
        fields={"email": ["A user with this email already exists."]},
    )


def update_user(
    *,
    actor: User,
    user: User,
    email=_UNSET,
    first_name=_UNSET,
    last_name=_UNSET,
    roles=None,
    is_active=None,
    department=None,
) -> User:
    target_is_boss = is_boss(user)
    boss_change = roles is not None and ((role_defs.BOSS in set(roles)) != target_is_boss)
    if target_is_boss or boss_change:
        _require_boss_authority(actor, target=user, attempted="update_user")
    if roles is not None and actor is not None and actor.pk == user.pk:
        _refuse_own_insurance_role_change(actor=actor, user=user, roles=roles)
    if roles is not None:
        _refuse_direct_insurance_manager_grant(actor=actor, user=user, roles=roles)
    _guard_restricted_admin(
        actor,
        attempted="update_user",
        target=user,
        roles=roles,
        email_changes=email is not _UNSET and normalize_email(email) != user.email,
        reactivates=is_active is True and not user.is_active,
    )
    with transaction.atomic():
        # P2 (27 Oct 2026): a role, status or department change must not leave a category
        # limited to assigned verifiers with nobody (checked again at the end).
        from apps.verification.services import PersonChange

        guard = PersonChange()
        user = User.objects.select_for_update().get(pk=user.pk)
        if target_is_boss and _active_boss_count(exclude_pk=user.pk) == 0:
            removing = roles is not None and role_defs.BOSS not in set(roles)
            if removing or is_active is False:
                raise LastBossProtected()
        if (
            user.is_active
            and user.groups.filter(name=role_defs.ADMIN).exists()
            and _active_admin_count(exclude_pk=user.pk) == 0
        ):
            removing = roles is not None and role_defs.ADMIN not in set(roles)
            if removing or is_active is False:
                raise LastAdminProtected()

        old, new = {}, {}
        if email is not _UNSET:
            _change_email(actor=actor, user=user, email=email, old=old, new=new)
        for field, value in (("first_name", first_name), ("last_name", last_name)):
            if value is not _UNSET and value != getattr(user, field):
                old[field], new[field] = getattr(user, field), value
                setattr(user, field, value)
        if new:
            try:
                with transaction.atomic():
                    user.save(update_fields=[*new.keys(), "updated_at"])
            except IntegrityError as exc:  # two requests racing on the same email
                raise _email_taken_field() from exc
            record(
                action=actions.USER_UPDATED,
                entity_type="user",
                entity_id=user.pk,
                actor=actor,
                old=old,
                new=new,
            )

        if roles is not None:
            old_roles = user.role_names
            new_roles = _validate_roles(roles, current=old_roles)
            if (
                role_defs.INSURANCE_MANAGER in new_roles
                and role_defs.INSURANCE_MANAGER not in old_roles
            ):
                raise _insurance_manager_grant_error()  # a race past the check above (no audit)
            if new_roles != old_roles:
                _set_roles(user, new_roles)
                record(
                    action=actions.USER_ROLE_CHANGED,
                    entity_type="user",
                    entity_id=user.pk,
                    actor=actor,
                    old={"roles": old_roles},
                    new={"roles": new_roles},
                )
                if (role_defs.BOSS in new_roles) != (role_defs.BOSS in old_roles):
                    record(
                        action=(
                            "user.boss_granted"
                            if role_defs.BOSS in new_roles
                            else "user.boss_removed"
                        ),
                        entity_type="user",
                        entity_id=user.pk,
                        actor=actor,
                        old={"boss": role_defs.BOSS in old_roles},
                        new={"boss": role_defs.BOSS in new_roles},
                    )

        if is_active is not None and is_active != user.is_active:
            user.is_active = is_active
            user.save(update_fields=["is_active", "updated_at"])
            if not is_active:  # A-5: open websockets must not survive a deactivation
                from apps.realtime.events import revoke_user

                transaction.on_commit(lambda uid=user.pk: revoke_user(uid))
            record(
                action=actions.USER_ACTIVATED if is_active else actions.USER_DEACTIVATED,
                entity_type="user",
                entity_id=user.pk,
                actor=actor,
                old={"is_active": not is_active},
                new={"is_active": is_active},
            )
            if not is_active:
                _end_sessions(user)
                # R3: release the Insurance records they owned (no-op when they own none).
                from apps.insurance.deactivation import release_on_deactivation

                release_on_deactivation(actor=actor, user=user, trigger="user_deactivated")
        if department is not None:  # 27 Oct 2026: the linked employee's department
            from .departments import change_department

            change_department(actor=actor, user=user, department_id=department)
        guard.finish(actor)
    return user


def set_password_by_admin(*, actor: User, user: User, password: str) -> None:
    if is_boss(user):
        _require_boss_authority(actor, target=user, attempted="set_password")
    _guard_restricted_admin(actor, attempted="set_password", target=user, sets_password=True)
    _validate_password(password, user, "password")
    with transaction.atomic():
        user.set_password(password)
        user.save(update_fields=["password", "updated_at"])
        record(
            action=actions.USER_PASSWORD_SET_BY_ADMIN,
            entity_type="user",
            entity_id=user.pk,
            actor=actor,
            new=PASSWORD_MARKER,
        )


BOSS_RETIRED_MESSAGE = (
    "The Boss role is retired and can no longer be assigned or recreated. Its duties belong to HR "
    "(HR KPI configuration and review), Admin (incentive configuration, Portfolio Review "
    "decisions). Nothing was changed."
)


def assign_initial_boss(*, email: str, apply: bool = False) -> dict:
    """RETIRED (Nov 2026 owner decision; was the D-01 bootstrap). It never assigns the Boss role
    and never writes anything, with or without apply. It still reports the read-only facts so an
    operator can see the state, and always refuses with the explicit retired-role message."""
    email = normalize_email(email)
    matches = list(User.objects.filter(email__iexact=email))
    group = Group.objects.filter(name=role_defs.BOSS).first()
    return {
        "email": email,
        "accounts_found": len(matches),
        "account_active": bool(len(matches) == 1 and matches[0].is_active),
        "holds_admin": bool(
            len(matches) == 1 and matches[0].groups.filter(name=role_defs.ADMIN).exists()
        ),
        "boss_role_exists": group is not None,
        "existing_boss_holders": (
            User.objects.filter(groups__name=role_defs.BOSS).distinct().count()
            if group is not None
            else 0
        ),
        "problems": [BOSS_RETIRED_MESSAGE],
        "applied": False,
    }
