"""CRM insurance business -> Insurance work (owner-approved workflow, Dec 2026).

The RM submits once. When the CRM transaction is verified (ordinary verification or accepted
deferred-check intake) the system stores one InsuranceWorkItem for it (unique per transaction,
so retries add nothing) and then either
A. applies an identity decision already made for the same CRM client (no second verification;
   see try_reuse), or
B. assigns ONE eligible independent Insurance verifier: fewest open items, then lowest
   employee id. Nobody chooses the reviewer and no identity is ever auto-approved.
Neither step can stop the CRM verification: each runs in its own savepoint, and sweep() creates
anything missing, replaces unavailable reviewers and escalates old work.

ELIGIBLE REVIEWER (all of): may verify Insurance business under the existing verification rules
(Insurance department, assignment when the rule says "assigned only", never a business
originator, KRA reviewer or lead creator / assigner); has ordinary Insurance access (active
login and employee, Insurance role: the existing condition for opening any Insurance record);
has NO Digital Marketing access. The Insurance Manager role is NOT required.
NOT ASSIGNED while on approved full-day leave today, or after their date of leaving.

INDEPENDENT: never the CRM submitter or the credited RM. For a decision about a SPECIFIC
existing record (linking it, or reviewing its earlier link), never that record's creator.
Records that are merely suggested disqualify nobody.

NOT THE SERVICING OWNER (owner decision): whoever is currently responsible for a record that
the decision is about (the record itself, one of its live policies or one of its open renewal
cases) may not verify it. There is no exception.

RESOLVING ACCESS: any Insurance Manager can give one OTHER eligible independent verifier
access to a blocking record for that ONE work item (grant_access). Nobody's responsibility
changes. The access ends when the item is verified or cancelled, a link on it is revoked, or
that verifier returns it. A manager sees only the number and responsible employee of a record
outside their own reach, and cannot give themselves access. With nobody eligible the item
stays blocked and is counted to management.
OWNERSHIP: verifying is not servicing. A record this workflow creates has NO servicing owner
(no allocation rule exists); a manager assigns it from the existing unassigned queue.

ACCESS (least privilege): nothing of an Insurance record is shown to anyone who could not
already open it (their assigned scope, or the unassigned queue for a manager) or was not
given it for this one work item. A record that
MUST be compared - the one under legacy review, or a suggestion with the same mobile or already
verified for this CRM client - requires a reviewer who can open it; with none, the work is
escalated as ACCESS_REQUIRED without naming the record. A same-name-only suggestion is shown
to a reviewer who can already open it and never affects routing.

The relationship is written only by _write_link() and reject_legacy() and
withdrawn only by revoke_link(). Nothing is deleted or merged. No KRA code reads any of this."""

import logging
from datetime import timedelta

from django.db import OperationalError, connection, transaction
from django.db.models import F, Q
from django.utils import timezone
from rest_framework import status as http

from apps.audit.services import record
from apps.clients import confidentiality
from apps.clients.models import Client
from apps.core.errors import AppError, FieldValidationError
from apps.core.timeutils import to_ist
from apps.leads.phone import PhoneError, normalize_phone
from apps.notifications.models import NotificationKind

from . import business_link, scope
from .access import has_insurance_access, is_insurance_manager
from .errors import InsuranceAccessDenied, InsuranceRecordVersionConflict, InsuranceStateConflict
from .models import (
    InsuranceBusinessReceipt,
    InsuranceClient,
    InsuranceClientEvent,
    InsuranceCrmLink,
    InsuranceLinkMethod,
    InsuranceLinkStatus,
    InsuranceOption,
    InsurancePolicy,
    InsuranceWorkAttention,
    InsuranceWorkEvent,
    InsuranceWorkItem,
    InsuranceWorkKind,
    OptionKind,
    RenewalCase,
)
from .models import InsuranceWorkStatus as Status

logger = logging.getLogger(__name__)

OPEN = (
    Status.PENDING,
    Status.ASSIGNED,
    Status.PROCESSING,
    Status.RETURNED,
    Status.CORRECTION_REQUIRED,
)
WITH_REVIEWER = (Status.ASSIGNED, Status.PROCESSING, Status.CORRECTION_REQUIRED)
# Work this old is escalated to verification management (elapsed time).
ESCALATE_AFTER = timedelta(hours=48)
# One run of the 5-minute job looks at no more than this many open items, longest-waiting
# first, and creates no more than this many missing items from each source.
SWEEP_BATCH = 200
# Links that ARE an identity decision (PRIOR_VERIFICATION only applies one of these).
IDENTITY_METHODS = (
    InsuranceLinkMethod.NEW_RECORD,
    InsuranceLinkMethod.EXISTING_RECORD,
    InsuranceLinkMethod.LEGACY_CONFIRMED,
)
CANDIDATE_LIMIT = 10
MAX_REASON = 1000
MAX_EVIDENCE = 300
ENTITY = "insurance_work_item"
MANAGE_RULES = "verification.manage_verification_rules"
NOTICE_PREFIX = "ins-work:"
NOT_YOURS = "This item can no longer be decided by you."
SERVICING = "You currently service an Insurance record this decision is about."
# History that ends a verifier's one-item access (a RETURNED row ends only the returner's own).
_ENDS_ACCESS = ("VERIFIED", "CANCELLED", "LINK_REVOKED")
_ASSIGN_LOCK = 7205
# CRM product category -> Insurance type: only exact equivalents; others stay empty.
CATEGORY_TYPE_CODES = {"LIFE_INS": "LIFE"}


ALREADY = "already verified for this CRM client"
CHANGED = "earlier verification no longer applies"


class WorkBusy(InsuranceStateConflict):
    """A row this decision needs is being changed by another transaction. Nothing is waited
    for and nothing is changed."""

    message = (
        "This business is being changed by someone else right now. Nothing was changed; "
        "reload and try again."
    )


class WorkNotFound(AppError):
    status_code = http.HTTP_404_NOT_FOUND
    code = "not_found"
    message = "Not found."


# --- eligibility and independence -------------------------------------------------------------


def _can_verify_insurance(user) -> bool:
    from apps.verification import rules
    from apps.verification.models import VerificationCategory

    return rules.can_verify(user, VerificationCategory.INSURANCE)


def is_eligible(user) -> bool:
    return (
        not confidentiality.is_restricted_viewer(user)
        and has_insurance_access(user)
        and _can_verify_insurance(user)
    )


def require_reviewer(actor) -> None:
    """Call BEFORE reading anything. A Digital Marketing holder gets the one blocked answer."""
    confidentiality.require_unrestricted(actor)
    if not has_insurance_access(actor):
        raise InsuranceAccessDenied()
    if not _can_verify_insurance(actor):
        raise InsuranceAccessDenied(
            "You are not an Insurance verifier under the verification rules."
        )


def eligible_reviewers() -> list:
    from apps.verification import rules
    from apps.verification.models import VerificationCategory

    found = [
        e for e in rules.current_verifiers(VerificationCategory.INSURANCE) if is_eligible(e.user)
    ]
    return sorted(found, key=lambda e: e.pk)


def _mobile_key(cfs_client) -> str:
    try:
        return normalize_phone((cfs_client.mobile_raw or "").strip())
    except PhoneError:
        key = (cfs_client.mobile_normalized or "").strip()
        return key or "".join(ch for ch in (cfs_client.mobile_raw or "") if ch.isdigit())


def _insurance_name(cfs_client) -> tuple[str, str]:
    from .services import name_key

    name = (cfs_client.name or "").strip()[:150] or f"CFS client {cfs_client.client_code}"
    return name, name_key(name) or f"cfs client {cfs_client.pk}"


def candidate_hints(item) -> list[tuple[InsuranceClient, list[str]]]:
    """Existing records that MIGHT be this person, with why. Hints only, and NOT filtered by who
    is reading: never show one without can_access(). Strong hints come first and are never cut
    off by the limit on name-only ones."""
    cfs = item.cfs_client
    mobile_key = _mobile_key(cfs)
    _, key = _insurance_name(cfs)
    already = set(
        InsuranceCrmLink.objects.filter(
            cfs_client_id=cfs.pk, status=InsuranceLinkStatus.ACTIVE
        ).values_list("insurance_client_id", flat=True)
    )
    changed = {pk for pk in already if _needs_reverification(cfs.pk, pk)}
    strong_q = Q(pk__in=already)
    if mobile_key:
        strong_q |= Q(mobile_key=mobile_key)
    usable = (
        InsuranceClient.objects.filter(is_active=True)
        .exclude(pk__in=business_link.clients_of_other_crm_clients(cfs.pk))
        .order_by("id")
    )
    rows = list(usable.filter(strong_q))
    rows += list(usable.filter(name_key=key).exclude(strong_q)[:CANDIDATE_LIMIT])
    hints = []
    for candidate in rows:
        matched = [
            label
            for label, hit in (
                (ALREADY, candidate.pk in already - changed),
                (CHANGED, candidate.pk in changed),
                ("mobile", bool(mobile_key) and candidate.mobile_key == mobile_key),
                ("name", candidate.name_key == key),
            )
            if hit
        ]
        hints.append((candidate, matched))
    return hints


def is_strong(matched) -> bool:
    return ALREADY in matched or CHANGED in matched or "mobile" in matched


def can_access(user, record_ids) -> set[int]:
    """Which of these records `user` could ALREADY open: their assigned Insurance scope, or the
    unassigned queue for an Insurance Manager. This module widens neither."""
    ids = [i for i in record_ids if i is not None]
    if not ids:
        return set()
    return set(
        InsuranceClient.objects.filter(pk__in=ids)
        .filter(
            Q(pk__in=scope.clients(user).values("pk"))
            | Q(pk__in=scope.unassigned_clients(user).values("pk"))
        )
        .values_list("pk", flat=True)
    )


def _set_aside(cfs_client_id) -> set[int]:
    """Records whose identity link with this CRM client was rejected or revoked and not decided
    again. They need not be compared once more (a reviewer with access may still verify one)."""
    links = InsuranceCrmLink.objects.filter(cfs_client_id=cfs_client_id)
    revoked = set(
        links.filter(status=InsuranceLinkStatus.REVOKED).values_list(
            "insurance_client_id", flat=True
        )
    )
    active = set(
        links.filter(status=InsuranceLinkStatus.ACTIVE).values_list(
            "insurance_client_id", flat=True
        )
    )
    return revoked - active


def required_records(item) -> set[int]:
    """The records a reviewer must be able to open to decide this item."""
    under_review = _under_legacy_review(item)
    if under_review is not None:
        return {under_review.pk}
    strong = {c.pk for c, matched in candidate_hints(item) if is_strong(matched)}
    return strong - _set_aside(item.cfs_client_id)


def granted_records(user, item) -> set[int]:
    """Records an Insurance Manager gave `user` for THIS open item and that is still in force.
    Read from the item's append-only history; ordinary scope is not widened."""
    employee = getattr(user, "employee", None)
    if employee is None or item.status not in OPEN:
        return set()
    ended = (
        item.events.filter(
            Q(event_type__in=_ENDS_ACCESS) | Q(event_type="RETURNED", actor_id=user.pk)
        )
        .order_by("-id")
        .values_list("pk", flat=True)
        .first()
    )
    grants = item.events.filter(event_type="ACCESS_GRANTED", changes__reviewer_employee=employee.pk)
    if ended is not None:
        grants = grants.filter(pk__gt=ended)
    return {
        changes["insurance_client"]
        for changes in grants.values_list("changes", flat=True)
        if changes.get("insurance_client") is not None
    }


def reviewable(user, item, record_ids) -> set[int]:
    """Which of these records `user` may compare for THIS item: what they could already open,
    plus what they were given for it."""
    ids = {i for i in record_ids if i is not None}
    return can_access(user, ids) | (ids & granted_records(user, item))


def serviced_by(user, record_ids) -> set[int]:
    """Which of these records `user` currently services: responsible for the record, for one of
    its live policies or for one of its open renewal cases. Today's data, never history."""
    from .renewal_services import _LIVE_POLICY
    from .renewal_services import OPEN as OPEN_CASE

    ids = [i for i in record_ids if i is not None]
    if not ids:
        return set()
    found = set(
        InsuranceClient.objects.filter(
            pk__in=ids, responsible_employee__user_id=user.pk
        ).values_list("pk", flat=True)
    )
    found |= set(
        InsurancePolicy.objects.filter(
            client_id__in=ids,
            status__in=_LIVE_POLICY,
            responsible_employee__user_id=user.pk,
        ).values_list("client_id", flat=True)
    )
    found |= set(
        RenewalCase.objects.filter(
            policy__client_id__in=ids,
            status__in=OPEN_CASE,
            assigned_to__user_id=user.pk,
        ).values_list("policy__client_id", flat=True)
    )
    return found


def has_required_access(user, item) -> bool:
    needed = required_records(item)
    return needed <= reviewable(user, item, needed)


def _under_legacy_review(item):
    if item.kind != InsuranceWorkKind.LEGACY_REVIEW or item.links.exists():
        return None
    return item.source_receipt.client


def independence_problem(user, item, *, chosen=None) -> str | None:
    """Why `user` may not make this decision (None = independent). Having created a record
    matters only for the SPECIFIC one decided about (chosen, or under legacy review).
    Currently servicing one matters for the chosen record and every record to be compared."""
    employee = getattr(user, "employee", None)
    if item.submitted_by_id == user.pk:
        return "You submitted this business."
    if item.rm.user_id == user.pk or (employee is not None and item.rm_id == employee.pk):
        return "This business is credited to you."
    for specific in (chosen, _under_legacy_review(item)):
        if specific is not None and specific.created_by_id == user.pk:
            return "You created the Insurance record this decision is about."
    about = required_records(item) | ({chosen.pk} if chosen is not None else set())
    if serviced_by(user, about):
        return SERVICING
    return None


def decision_block(user, item) -> str | None:
    """Why the assigned reviewer cannot decide now. Missing access gets one neutral sentence:
    it must not say that some other record exists."""
    problem = independence_problem(user, item)
    if problem:
        return problem
    return None if has_required_access(user, item) else NOT_YOURS


def on_leave(employee, day) -> bool:
    """Approved FULL-day leave on `day` (existing leave records, read only), or gone."""
    from apps.performance.daily_progress import approved_leave_reductions

    if employee.date_of_leaving is not None and employee.date_of_leaving < day:
        return True
    reductions, _ = approved_leave_reductions(employee, day, day)
    return reductions.get(day, 0) >= 1


# --- history, notices -------------------------------------------------------------------------


def _event(item, event_type, actor=None, **changes):
    return InsuranceWorkEvent.objects.create(
        work_item=item, event_type=event_type, actor=actor, changes=changes
    )


def _audit_work(action, item, actor=None, **new) -> None:
    record(
        action=action,
        entity_type=ENTITY,
        entity_id=item.pk,
        actor=actor,
        use_request_user=False,
        new={"status": item.status, **new},
    )


def verification_managers() -> list:
    """Who manages the verification rules (existing permission), without Digital Marketing
    access."""
    from apps.accounts.models import User

    app_label, codename = MANAGE_RULES.split(".")
    users = User.objects.filter(
        Q(
            groups__permissions__codename=codename,
            groups__permissions__content_type__app_label=app_label,
        )
        | Q(
            user_permissions__codename=codename,
            user_permissions__content_type__app_label=app_label,
        ),
        is_active=True,
    ).distinct()
    return [
        u for u in users if u.has_perm(MANAGE_RULES) and not confidentiality.is_restricted_viewer(u)
    ]


def _tell(recipient, kind, title, body, key) -> None:
    from .renewal_services import _notify

    _notify(recipient, kind, title, body, f"{NOTICE_PREFIX}{key}:{recipient.pk}")


def _already_told(user, subject, day) -> bool:
    from apps.notifications.models import Notification

    return Notification.objects.filter(
        dedup_key=f"{NOTICE_PREFIX}{subject}:{day}:{user.pk}"
    ).exists()


def _summary(user, subject, day, kind, title, body) -> None:
    """At most one notice per person, subject and day. The counts are those at the time it is
    created; the queue is always the current list. No client information."""
    _tell(user, kind, title, body, f"{subject}:{day}")


def remind_reviewer(user, now=None) -> None:
    """The reviewer's daily summary of their own queue. INS_WORK opens Insurance work."""
    day = to_ist(now or timezone.now()).date().isoformat()
    if user is None or _already_told(user, "reviewer", day):
        return
    mine = InsuranceWorkItem.objects.filter(assignee__user=user, status__in=WITH_REVIEWER)
    count = mine.count()
    if not count:
        return
    overdue = mine.filter(attention=InsuranceWorkAttention.OVERDUE).count()
    _summary(
        user,
        "reviewer",
        day,
        NotificationKind.INS_WORK,
        "Insurance verification work is waiting for you",
        f"{count} item(s) in your queue, {overdue} overdue. Open Insurance > Insurance work.",
    )


def insurance_managers() -> list:
    """Insurance Managers (existing role) without Digital Marketing access."""
    from .renewal_services import renewal_managers

    return [
        u
        for u in renewal_managers()
        if is_insurance_manager(u) and not confidentiality.is_restricted_viewer(u)
    ]


def _blocked_items():
    return _with_relations(
        InsuranceWorkItem.objects.filter(
            status__in=OPEN, attention=InsuranceWorkAttention.ACCESS_REQUIRED
        )
    ).order_by("created_at", "id")


def _blocked_needs() -> list[tuple]:
    """(item, ids of the records it needs a reviewer to open), every blocked item."""
    return [(item, required_records(item)) for item in _blocked_items()]


def assignable(manager, record_ids) -> set[int]:
    """The records this manager may already assign: the EXISTING assignment authority (own
    scope and the unassigned queue). Nothing is added to it."""
    ids = [i for i in record_ids if i is not None]
    if not ids:
        return set()
    return set(
        scope.clients_for_assignment(manager).filter(pk__in=ids).values_list("pk", flat=True)
    )


def _awaiting_owner() -> int:
    """Verified records (any active CRM identity link) that nobody is responsible for."""
    return InsuranceClient.objects.filter(
        responsible_employee__isnull=True,
        is_active=True,
        pk__in=InsuranceCrmLink.objects.filter(status=InsuranceLinkStatus.ACTIVE).values(
            "insurance_client_id"
        ),
    ).count()


def send_summaries(now=None) -> None:
    """Daily summaries for reviewers, Insurance Managers and verification management. Computed
    from the current queue, so nothing depends on which run noticed what."""
    now = now or timezone.now()
    day = to_ist(now).date().isoformat()
    waiting = InsuranceWorkItem.objects.filter(status__in=OPEN)
    reviewers = waiting.filter(status__in=WITH_REVIEWER, assignee__isnull=False)
    for item in (
        reviewers.select_related("assignee__user").order_by("assignee_id").distinct("assignee_id")
    ):
        user = item.assignee.user
        if user is not None and not confidentiality.is_restricted_viewer(user):
            remind_reviewer(user, now)

    needs = None
    managers = insurance_managers()
    awaiting = _awaiting_owner()
    if awaiting and not managers:
        # Nobody else is told and nobody is assigned: only an Insurance Manager may do that.
        logger.warning(
            "%s verified Insurance record(s) have no servicing owner and no authorized "
            "Insurance Manager exists; they stay unassigned until manual escalation.",
            awaiting,
        )
    for manager in managers:
        if _already_told(manager, "assignment", day):
            continue
        if needs is None:
            needs = _blocked_needs()
        blocked = sum(1 for _, ids in needs if ids)
        if blocked or awaiting:
            _summary(
                manager,
                "assignment",
                day,
                NotificationKind.INS_WORK,
                "Insurance assignment is needed",
                f"{blocked} item(s) wait for record access you can give; {awaiting} verified "
                "record(s) have no servicing owner. Open Insurance > Insurance work.",
            )

    flagged = waiting.exclude(attention="")
    if not flagged.exists():
        return
    people = verification_managers()
    if not people:
        logger.error("Insurance work needs attention and nobody can be told.")
        return
    pending = [u for u in people if not _already_told(u, "management", day)]
    if not pending:
        return
    counts = {
        value: flagged.filter(attention=value).count() for value in InsuranceWorkAttention.values
    }
    nobody = 0
    if counts[InsuranceWorkAttention.ACCESS_REQUIRED]:
        needs = _blocked_needs() if needs is None else needs
        today, reviewers = to_ist(now).date(), eligible_reviewers()
        nobody = sum(
            1
            for blocked_item, _ in needs
            if access_resolution(blocked_item, managers, today, reviewers) == "NOBODY_CAN_RESOLVE"
        )
        if nobody:
            logger.warning("%s blocked Insurance item(s) have no authorized resolver.", nobody)
    for user in pending:
        _summary(
            user,
            "management",
            day,
            NotificationKind.INS_WORK_FLAG,
            "Insurance verification needs attention",
            f"{counts[InsuranceWorkAttention.NO_REVIEWER]} without a reviewer, "
            f"{counts[InsuranceWorkAttention.ACCESS_REQUIRED]} blocked for record access "
            f"({nobody} that no Insurance Manager can resolve), "
            f"{counts[InsuranceWorkAttention.OVERDUE]} overdue. "
            "Open Verification rules > Insurance work.",
        )


# --- assignment -------------------------------------------------------------------------------


def _save(item) -> None:
    item.version += 1
    item.save()


LOCK_NOT_AVAILABLE = "55P03"


def _without_waiting(query):
    """Evaluate a NOWAIT locking query. A row held elsewhere becomes WorkBusy; the savepoint
    keeps the surrounding transaction usable and every other database error propagates."""
    try:
        with transaction.atomic():
            return list(query)
    except OperationalError as exc:
        if getattr(exc.__cause__, "sqlstate", None) != LOCK_NOT_AVAILABLE:
            raise
        raise WorkBusy() from exc


def _lock_business(transaction_ids) -> dict:
    """{id: status} of these CRM transactions, locked WITHOUT waiting until the transaction
    ends. Taken FIRST, before work items, the CRM client, records and links: a reversal holds
    the transaction row (FOR UPDATE) and then waits for those, so nobody here may wait for
    it. NO KEY UPDATE conflicts with the reversal and still allows rows that refer to it."""
    from apps.crm.models import BusinessTransaction

    ids = sorted({i for i in transaction_ids if i is not None})
    if not ids:
        return {}
    return dict(
        _without_waiting(
            BusinessTransaction.objects.select_for_update(nowait=True, no_key=True, of=("self",))
            .filter(pk__in=ids)
            .order_by("pk")
            .values_list("pk", "status")
        )
    )


def _locked_item(item_id, *, nowait=False):
    """The item, locked, with its related rows. The row is locked FIRST by itself and only then
    read together with its relations: a locked read that joins nullable foreign keys (assignee,
    source receipt) can, after waiting for another transaction's lock, return the new column
    values beside relation rows from the old snapshot (an assigned item whose `assignee` is
    still None). That made a second concurrent sweep assign an item again."""
    query = InsuranceWorkItem.objects.filter(pk=item_id).values_list("pk", flat=True)
    if nowait:
        found = _without_waiting(query.select_for_update(nowait=True))
        locked = found[0] if found else None
    else:
        locked = query.select_for_update().first()
    if locked is None:
        return None
    return (
        InsuranceWorkItem.objects.select_related(
            "business_transaction__product_category",
            "cfs_client",
            "rm",
            "assignee__user",
            "source_receipt__client",
        )
        .filter(pk=locked)
        .first()
    )


def _returners(item) -> set[int]:
    """Users who returned this item since management last asked for a fresh assignment."""
    cleared = item.events.filter(event_type="RETURNS_CLEARED").order_by("-id").first()
    returned = item.events.filter(event_type="RETURNED")
    if cleared is not None:
        returned = returned.filter(pk__gt=cleared.pk)
    return set(returned.values_list("actor_id", flat=True))


def _options(item, exclude, today) -> tuple[list, str]:
    """(choices, why there is none). Choices are (open load, employee id, employee)."""
    barred = _returners(item) | set(exclude)
    independent = [
        e
        for e in eligible_reviewers()
        if e.user_id not in barred and not independence_problem(e.user, item)
    ]
    if not independent:
        return [], "no_independent_reviewer"
    needed = required_records(item)
    with_access = [e for e in independent if needed <= reviewable(e.user, item, needed)]
    if not with_access:
        return [], "no_reviewer_with_access"
    options = []
    for employee in with_access:
        if on_leave(employee, today):
            continue
        load = (
            InsuranceWorkItem.objects.filter(assignee=employee, status__in=WITH_REVIEWER)
            .exclude(pk=item.pk)
            .count()
        )
        options.append((load, employee.pk, employee))
    if not options:
        return [], "reviewers_on_leave"
    return sorted(options, key=lambda o: o[:2]), ""


def assign(item, *, reason: str, actor=None, exclude=(), notify=True, now=None) -> bool:
    """Give a LOCKED open item to one eligible, independent, available reviewer who can already
    open every record that must be compared. With none it stays unassigned. Escalation happens
    when the work is impossible (nobody independent, or nobody with access); reviewers merely
    being on leave is escalated only once the item is old. `notify` sends the reviewer's daily
    summary if today's has not been sent; the job passes False and summarises once at the end."""
    now = now or timezone.now()
    with connection.cursor() as cursor:  # loads are counted by one assigner at a time
        cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", [_ASSIGN_LOCK, 0])
    correcting = item.links.exists()
    options, why = _options(item, exclude, to_ist(now).date())
    if not options:
        if why == "no_reviewer_with_access":
            attention = InsuranceWorkAttention.ACCESS_REQUIRED
        elif why == "reviewers_on_leave" and now - item.created_at < ESCALATE_AFTER:
            attention = ""
        else:
            attention = InsuranceWorkAttention.NO_REVIEWER
        if item.assignee_id is None and item.attention == attention and item.assigned_at is None:
            return False  # nothing changes
        if correcting:
            item.status = Status.CORRECTION_REQUIRED
        elif item.status != Status.RETURNED:
            item.status = Status.PENDING
        item.assignee, item.assigned_at, item.escalated_at = None, None, None
        item.attention = attention
        _save(item)
        _event(item, "UNASSIGNED", actor, reason=reason, why=why)
        _audit_work("insurance.work_unassigned", item, actor, why=why)
        return False
    chosen = options[0][2]
    item.assignee, item.assigned_at, item.escalated_at = chosen, now, None
    item.attention = ""
    item.status = Status.CORRECTION_REQUIRED if correcting else Status.ASSIGNED
    _save(item)
    _event(
        item,
        "ASSIGNED",
        actor,
        reason=reason,
        method="fewest_open_items_then_lowest_employee_id",
        assignee_employee=chosen.pk,
        options=[{"employee": pk, "open": load} for load, pk, _ in options],
    )
    _audit_work("insurance.work_assigned", item, actor, assignee_employee=chosen.pk, reason=reason)
    if notify:
        remind_reviewer(chosen.user, now)
    return True


# --- applying an earlier identity decision ----------------------------------------------------


def _identity_changed_since(record_id, moment) -> bool:
    return (
        InsuranceClientEvent.objects.filter(
            client_id=record_id, event_type="UPDATED", created_at__gt=moment
        )
        .filter(Q(changes__fields__has_key="name") | Q(changes__fields__has_key="mobile"))
        .exists()
    )


def _identity_decisions(cfs_client_id):
    return InsuranceCrmLink.objects.filter(
        cfs_client_id=cfs_client_id,
        status=InsuranceLinkStatus.ACTIVE,
        method__in=IDENTITY_METHODS,
    )


def _needs_reverification(cfs_client_id, record_id) -> bool:
    """True when no current identity decision covers this pair: none is active, or the record's
    name or mobile changed after the latest one."""
    latest = (
        _identity_decisions(cfs_client_id)
        .filter(insurance_client_id=record_id)
        .order_by("-verified_at", "-id")
        .first()
    )
    return latest is None or _identity_changed_since(record_id, latest.verified_at)


def _lock_crm_client(cfs_client_id) -> None:
    """The ONE lock order of verification and revocation: work items -> CRM client -> Insurance
    record -> links. NO KEY UPDATE serialises them (and CRM verification) without blocking the
    key-share locks that rows referring to the client need at commit."""
    Client.objects.select_for_update(no_key=True).get(pk=cfs_client_id)


def _usable_record(record, cfs_client_id) -> bool:
    return (
        record.is_active
        and not InsuranceClient.objects.filter(
            pk=record.pk, pk__in=business_link.clients_of_other_crm_clients(cfs_client_id)
        ).exists()
    )


def _arrived_live(item) -> bool:
    """Created by CRM verification itself, not by the backfill or by recovery."""
    return item.events.filter(event_type="CREATED", changes__origin="live").exists()


def try_reuse(item) -> bool:
    """Complete a LOCKED new item with no human step when the identity is already decided. All:
    new business that was never linked or returned; the CRM transaction is verified; and it is
    either current business that arrived through CRM verification (it may have been waiting for
    this very decision) or was verified after the decision, so migrated or recovered old
    backlog is never completed in bulk; exactly one record is verified for this CRM client; it
    is active, holds nobody else's business and its name and mobile are unchanged since; and the
    original verifier is not this business's submitter or RM."""
    from apps.crm.models import TransactionStatus
    from apps.recurring.generator import scheduler_user

    txn = item.business_transaction
    if (
        item.kind != InsuranceWorkKind.NEW_BUSINESS
        or item.status not in (Status.PENDING, Status.ASSIGNED, Status.PROCESSING)
        or item.events.filter(event_type="RETURNED").exists()  # a person gave it back
        or item.links.exists()
        or txn.status != TransactionStatus.VERIFIED
        or txn.verified_at is None
    ):
        return False
    locked = _lock_business([item.business_transaction_id])
    if locked.get(item.business_transaction_id) != TransactionStatus.VERIFIED:
        return False
    _lock_crm_client(item.cfs_client_id)  # before the record, and before reading decisions
    decisions = list(
        _identity_decisions(item.cfs_client_id)
        .select_related("insurance_client")
        .order_by("verified_at", "id")
    )
    if len({d.insurance_client_id for d in decisions}) != 1:
        return False
    source = decisions[-1]
    if txn.verified_at <= source.verified_at and not _arrived_live(item):
        return False
    record_ = InsuranceClient.objects.select_for_update(of=("self",)).get(
        pk=source.insurance_client_id
    )
    if (
        source.verified_by_id in (item.submitted_by_id, item.rm.user_id)
        or not _usable_record(record_, item.cfs_client_id)
        or _identity_changed_since(record_.pk, decisions[0].verified_at)
    ):
        return False
    # the decision and its time stay the original ones; the system only applies them
    _write_link(
        item,
        record_,
        scheduler_user(),
        method=InsuranceLinkMethod.PRIOR_VERIFICATION,
        verifier=source.verified_by,
        verified_at=source.verified_at,
        confirmed=source.same_person_confirmed,
        evidence_ref="",
        note="",
        source=source,
    )
    return True


def _applied_earlier_decision(item) -> bool:
    try:
        with transaction.atomic():
            return try_reuse(item)
    except WorkBusy:
        raise  # the caller's transaction must not carry on past a locked business
    except Exception:
        logger.exception("An earlier verification could not be applied to work %s.", item.pk)
        item.refresh_from_db()
        return False


def route(item, *, reason: str, actor=None, notify=True) -> None:
    """A locked open item: apply an earlier decision, otherwise assign a reviewer."""
    if not _applied_earlier_decision(item):
        assign(item, reason=reason, actor=actor, notify=notify)


def _apply_to_waiting(item) -> None:
    """After an identity decision, apply it at once to the same client's waiting current
    business, so nobody meets an item blocked on the very record just decided. try_reuse's
    rules apply to each. Rows another transaction holds are skipped, never waited for; they,
    and any beyond the limit, go first in line for the job."""
    from apps.crm.models import BusinessTransaction

    rows = list(
        InsuranceWorkItem.objects.filter(
            cfs_client_id=item.cfs_client_id,
            kind=InsuranceWorkKind.NEW_BUSINESS,
            status__in=OPEN,
        )
        .exclude(pk=item.pk)
        .order_by("created_at", "id")
        .values_list("pk", "business_transaction_id")
    )
    ids = [pk for pk, _ in rows]
    # transaction rows first, then items; whatever another transaction holds is left alone
    free = set(
        BusinessTransaction.objects.select_for_update(skip_locked=True, no_key=True, of=("self",))
        .filter(pk__in=[txn for _, txn in rows[:SWEEP_BATCH]])
        .values_list("pk", flat=True)
    )
    held = list(
        InsuranceWorkItem.objects.select_for_update(skip_locked=True)
        .filter(pk__in=[pk for pk, txn in rows[:SWEEP_BATCH] if txn in free])
        .order_by("created_at", "id")
        .values_list("pk", flat=True)
    )
    done = [pk for pk in held if _applied_earlier_decision(_locked_item(pk))]
    InsuranceWorkItem.objects.filter(
        pk__in=[pk for pk in held if pk not in done] + ids[SWEEP_BATCH:]
    ).update(last_swept_at=None)


def _cancel(item, actor=None) -> None:
    item.assignee, item.assigned_at, item.attention = None, None, ""
    item.status = Status.CANCELLED
    _save(item)
    _event(item, "CANCELLED", actor, reason="crm_business_no_longer_verified")
    _audit_work("insurance.work_cancelled", item, actor)


def _reopen(item) -> None:
    """Cancelled work whose CRM business is verified after all (an earlier link was rejected
    while the transaction was still pending) comes back; it is never silently dropped."""
    item.status = Status.CORRECTION_REQUIRED if item.links.exists() else Status.PENDING
    item.attention, item.completed_at = "", None
    _save(item)
    _event(item, "REOPENED", None, reason="crm_business_verified")
    _audit_work("insurance.work_reopened", item)


# --- routing from CRM -------------------------------------------------------------------------


def create_work_item(txn, *, kind=InsuranceWorkKind.NEW_BUSINESS, receipt=None, origin="recovered"):
    """(item, created). One per CRM transaction; the RM stays submitter and accountable.
    `origin` is "live" only when CRM verification creates it."""
    item, created = InsuranceWorkItem.objects.get_or_create(
        business_transaction=txn,
        defaults={
            "kind": kind,
            "cfs_client_id": txn.client_id,
            "rm_id": txn.rm_id,
            "submitted_by_id": txn.submitted_by_id,
            "source_receipt": receipt,
        },
    )
    if created:
        _event(item, "CREATED", None, source=kind, origin=origin)
        _audit_work("insurance.work_created", item, crm_transaction_id=txn.pk, origin=origin)
    return item, created


def on_transaction_verified(txn) -> None:
    """Called by CRM verification, inside its database transaction. A failure here is logged and
    repaired by sweep(); it never stops the CRM verification."""
    from apps.crm.models import KpiBucket

    if txn.product_category.kpi_bucket != KpiBucket.INSURANCE:
        return
    try:
        with transaction.atomic():
            item, created = create_work_item(txn, origin="live")
            reopen = not created and item.status == Status.CANCELLED
            if reopen:
                _reopen(_locked_item(item.pk))
    except Exception:
        logger.exception("Insurance work for CRM transaction %s was not created yet.", txn.pk)
        return
    if not created and not reopen:
        return
    try:
        with transaction.atomic():
            route(_locked_item(item.pk), reason="new_business")
    except Exception:
        logger.exception("Insurance work %s could not be assigned yet.", item.pk)


def on_transaction_reversed(txn) -> None:
    """Called by the CRM reversal inside its transaction, which holds the CRM transaction row.
    No active Insurance link may stay on reversed business: this transaction's own link is
    withdrawn (kept as history; records, receipts and other business's links are untouched) and
    its work is closed. Nothing is swallowed: if this cannot be done, the reversal fails."""
    item_id = (
        InsuranceWorkItem.objects.filter(business_transaction=txn)
        .values_list("pk", flat=True)
        .first()
    )
    if item_id is None:
        return
    item = _locked_item(item_id)  # lock order: transaction (held) -> item -> client -> record
    actor = txn.reversed_by
    active = InsuranceCrmLink.objects.filter(
        business_transaction=txn, status=InsuranceLinkStatus.ACTIVE
    )
    withdrawn = False
    if active.exists():
        _lock_crm_client(item.cfs_client_id)
        for record_id in sorted(active.values_list("insurance_client_id", flat=True)):
            InsuranceClient.objects.select_for_update(of=("self",)).get(pk=record_id)
        for link in active.select_for_update():
            link.status = InsuranceLinkStatus.REVOKED
            link.revoked_by, link.revoked_at = actor, timezone.now()
            link.revoke_reason = "The CRM business was reversed."
            link.save(update_fields=["status", "revoked_by", "revoked_at", "revoke_reason"])
            _client_event(link.insurance_client_id, "IDENTITY_LINK_REVOKED", actor, link)
            _event(item, "LINK_REVOKED", actor, link_id=link.pk, reason=link.revoke_reason)
            _audit_work("insurance.work_link_revoked", item, actor, link_id=link.pk)
            withdrawn = True
    if withdrawn or (
        item.status in OPEN and (item.kind == InsuranceWorkKind.NEW_BUSINESS or item.links.exists())
    ):
        item.completed_at = None
        _cancel(item, actor)


def _missing_sources():
    """(legacy receipts, verified transactions) that still have no work item."""
    from apps.crm.models import BusinessTransaction, KpiBucket, TransactionStatus

    legacy = InsuranceBusinessReceipt.objects.filter(
        source_transaction__isnull=False,
        crm_link__isnull=True,
        source_transaction__insurance_work__isnull=True,
    ).select_related("source_transaction")
    with_receipt = InsuranceBusinessReceipt.objects.filter(source_transaction__isnull=False).values(
        "source_transaction_id"
    )
    verified = BusinessTransaction.objects.filter(
        status=TransactionStatus.VERIFIED,
        product_category__kpi_bucket=KpiBucket.INSURANCE,
        insurance_work__isnull=True,
    ).exclude(pk__in=with_receipt)
    return legacy.order_by("id"), verified.order_by("id")


def _each(rows, make, what) -> tuple[int, int]:
    """(done, failed). Every row has its own savepoint."""
    done = failed = 0
    for row in rows:
        try:
            with transaction.atomic():
                done += make(row)
        except Exception:
            logger.exception("Insurance work could not be %s for record %s.", what, row.pk)
            failed += 1
    return done, failed


def _create_missing() -> tuple[int, int]:
    from apps.crm.models import TransactionStatus

    legacy, verified = _missing_sources()
    made, failed = _each(
        legacy[:SWEEP_BATCH],
        lambda r: create_work_item(
            r.source_transaction, kind=InsuranceWorkKind.LEGACY_REVIEW, receipt=r
        )[1],
        "created",
    )
    more, more_failed = _each(verified[:SWEEP_BATCH], lambda t: create_work_item(t)[1], "created")
    # cancelled work of business that is verified now and has no relationship
    dropped = InsuranceWorkItem.objects.filter(
        status=Status.CANCELLED, business_transaction__status=TransactionStatus.VERIFIED
    ).exclude(links__status=InsuranceLinkStatus.ACTIVE)
    _, reopen_failed = _each(
        dropped.order_by("id")[:SWEEP_BATCH],
        lambda i: _reopen(_locked_item(i.pk)) or 0,
        "reopened",
    )
    return made + more, failed + more_failed + reopen_failed


def _tend(item, now) -> str | None:
    """One locked open item: close, complete from an earlier decision, assign, replace its
    reviewer or escalate."""
    from apps.crm.models import TransactionStatus

    if item.business_transaction.status != TransactionStatus.VERIFIED and (
        item.kind == InsuranceWorkKind.NEW_BUSINESS or item.links.exists()
    ):
        _cancel(item)
        return "cancelled"
    if _applied_earlier_decision(item):
        return "completed"
    reviewer = item.assignee
    if reviewer is None:
        before = item.attention
        if assign(item, reason="sweep", notify=False, now=now):
            return "assigned"
        return "escalated" if item.attention and item.attention != before else None
    user = reviewer.user
    if (
        not reviewer.is_active
        or user is None
        or not is_eligible(user)
        or decision_block(user, item)
    ):
        _event(item, "REVIEWER_UNAVAILABLE", None, assignee_employee=reviewer.pk)
        assign(item, reason="reviewer_unavailable", notify=False, now=now)
        return "reassigned"
    today = to_ist(now).date()
    if on_leave(reviewer, today) and _options(item, (user.pk,), today)[0]:
        _event(item, "REVIEWER_ON_LEAVE", None, assignee_employee=reviewer.pk)
        assign(item, reason="reviewer_on_leave", exclude=(user.pk,), notify=False, now=now)
        return "reassigned"  # with nobody else available the item waits for them
    if item.escalated_at is None and item.assigned_at <= now - ESCALATE_AFTER:
        item.attention, item.escalated_at = InsuranceWorkAttention.OVERDUE, now
        _save(item)
        _event(item, "ESCALATED", None, assignee_employee=reviewer.pk)
        _audit_work("insurance.work_escalated", item)
        return "escalated"
    return None


def _batch() -> list[int]:
    """Open items, never looked at first, then the longest since the last look. A stored
    position, so no item can be skipped for ever by the limit, a missed run or a failure."""
    return list(
        InsuranceWorkItem.objects.filter(status__in=OPEN)
        .order_by(F("last_swept_at").asc(nulls_first=True), "id")
        .values_list("pk", flat=True)[:SWEEP_BATCH]
    )


def sweep(now=None) -> dict:
    """Idempotent and bounded. Runs with the existing 5-minute Insurance job and on request
    from verification management. What it could not reach in one run is reported (deferred,
    uncreated) and comes first next time. Notices are daily summaries only."""
    now = now or timezone.now()
    counts = dict.fromkeys(
        (
            "created",
            "completed",
            "assigned",
            "reassigned",
            "escalated",
            "cancelled",
            "failed",
            "deferred",
            "uncreated",
        ),
        0,
    )
    counts["created"], counts["failed"] = _create_missing()
    batch = _batch()
    counts["deferred"] = max(
        InsuranceWorkItem.objects.filter(status__in=OPEN).count() - len(batch), 0
    )
    for item_id in batch:
        try:
            with transaction.atomic():
                _lock_business(
                    InsuranceWorkItem.objects.filter(pk=item_id).values_list(
                        "business_transaction_id", flat=True
                    )
                )
                item = _locked_item(item_id)
                done = _tend(item, now) if item.status in OPEN else None
        except WorkBusy:
            counts["deferred"] += 1  # not a failure: it comes round again
            done = None
        except Exception:
            logger.exception("Insurance work %s could not be processed.", item_id)
            counts["failed"] += 1
            done = None
        # outside the savepoint: a failing item also moves to the back of the line
        InsuranceWorkItem.objects.filter(pk=item_id).update(last_swept_at=now)
        if done:
            counts[done] += 1
    legacy, verified = _missing_sources()
    counts["uncreated"] = legacy.count() + verified.count()
    if counts["deferred"] or counts["uncreated"]:
        logger.info(
            "Insurance work: %s item(s) deferred to later runs, %s still to be created.",
            counts["deferred"],
            counts["uncreated"],
        )
    try:
        with transaction.atomic():
            send_summaries(now)
    except Exception:
        logger.exception("Insurance work summaries could not be sent.")
    return counts


@transaction.atomic
def reassign(*, actor, item_id: int) -> InsuranceWorkItem:
    """Verification management asks for another reviewer. The system picks; nobody chooses."""
    confidentiality.require_unrestricted(actor)
    if not actor.has_perm(MANAGE_RULES):
        raise InsuranceAccessDenied()
    item = _locked_item(item_id)
    if item is None or item.status not in OPEN:
        raise WorkNotFound()
    previous = item.assignee
    exclude = () if previous is None else (previous.user_id,)
    _event(item, "RETURNS_CLEARED", actor)
    if previous is not None:
        if not _options(item, exclude, to_ist(timezone.now()).date())[0]:
            raise InsuranceStateConflict(
                "No other eligible, independent and available reviewer can take this item."
            )
    assign(item, reason="management_reassignment", actor=actor, exclude=exclude)
    return item


# --- reviewer actions -------------------------------------------------------------------------


def _mine(actor, item_id, version):
    require_reviewer(actor)
    item = _locked_item(item_id)
    if (
        item is None
        or item.status not in WITH_REVIEWER
        or item.assignee is None
        or item.assignee.user_id != actor.pk
    ):
        raise WorkNotFound()
    if item.version != version:
        raise InsuranceRecordVersionConflict()
    return item


def _require_can_decide(actor, item, *, chosen=None) -> None:
    problem = independence_problem(actor, item, chosen=chosen)
    if problem:
        raise InsuranceAccessDenied(f"{problem} Return this item for another reviewer.")
    if not has_required_access(actor, item):
        raise InsuranceAccessDenied(f"{NOT_YOURS} Return it for another reviewer.")


def _mine_for_decision(actor, item_id: int, version: int):
    """_mine for a decision about a relationship: the CRM transaction of MY item is locked
    first (without waiting), then the item."""
    require_reviewer(actor)
    _lock_business(
        InsuranceWorkItem.objects.filter(pk=item_id, assignee__user=actor).values_list(
            "business_transaction_id", flat=True
        )
    )
    return _mine(actor, item_id, version)


def _require_verified_business(item) -> None:
    from apps.crm.models import TransactionStatus

    # the status is read under the row lock, so a reversal cannot slip in before the commit
    locked = _lock_business([item.business_transaction_id])
    item.business_transaction.status = locked.get(item.business_transaction_id)
    if item.business_transaction.status == TransactionStatus.SUBMITTED:
        raise InsuranceStateConflict("Wait until the CRM business has been verified.")
    if item.business_transaction.status != TransactionStatus.VERIFIED:
        raise InsuranceStateConflict("The CRM business is no longer verified.")


def _require_ready_to_link(item) -> None:
    if _under_legacy_review(item) is not None:
        raise InsuranceStateConflict("Confirm or reject the earlier link first.")
    if item.links.filter(status=InsuranceLinkStatus.ACTIVE).exists():
        raise InsuranceStateConflict("This business already has a verified link.")


def _text(value, field, limit, *, required=False, message="This field is required."):
    text = str(value or "").strip()
    if required and not text:
        raise FieldValidationError(fields={field: [message]})
    if len(text) > limit:
        raise FieldValidationError(fields={field: [f"At most {limit} characters."]})
    return text


def _identity_proof(same_person_confirmed, evidence_ref) -> str:
    if same_person_confirmed is not True:
        raise FieldValidationError(
            fields={
                "same_person_confirmed": [
                    "Confirm that the Insurance record and the CRM client are the same person."
                ]
            }
        )
    return _text(
        evidence_ref,
        "evidence_ref",
        MAX_EVIDENCE,
        required=True,
        message="Give the reference of the identity evidence.",
    )


@transaction.atomic
def start(*, actor, item_id: int, version: int) -> InsuranceWorkItem:
    item = _mine(actor, item_id, version)
    if item.status != Status.PROCESSING:
        item.status = Status.PROCESSING
        _save(item)
        _event(item, "STARTED", actor)
    return item


@transaction.atomic
def return_item(*, actor, item_id: int, version: int, reason: str) -> InsuranceWorkItem:
    """The reviewer cannot complete it. The system assigns someone else when possible."""
    item = _mine(actor, item_id, version)
    reason = _text(reason, "reason", MAX_REASON, required=True, message="Give the reason.")
    _event(item, "RETURNED", actor, reason=reason)
    _audit_work("insurance.work_returned", item, actor)
    item.assignee, item.status = None, Status.RETURNED
    assign(item, reason="returned", actor=actor)
    return item


def _insurance_type(txn):
    code = CATEGORY_TYPE_CODES.get(txn.product_category.code)
    if code is None:
        return None
    return InsuranceOption.objects.filter(
        kind=OptionKind.INSURANCE_TYPE, code=code, is_active=True
    ).first()


def _client_event(client_id, event_type, actor, link, **extra) -> None:
    """The Insurance record's own history: identifiers only. Evidence, notes and reasons stay on
    the link and work history, which only eligible reviewers read."""
    InsuranceClientEvent.objects.create(
        client_id=client_id,
        event_type=event_type,
        actor=actor,
        changes={
            "link_id": link.pk,
            "receipt_id": link.receipt_id,
            "crm_transaction_id": link.business_transaction_id,
            "method": link.method,
            **extra,
        },
    )
    record(
        action=f"insurance.{event_type.lower()}",
        entity_type="insurance_client",
        entity_id=client_id,
        actor=actor,
        new={"link_id": link.pk, "receipt_id": link.receipt_id},
    )


def _complete(item, actor, link) -> None:
    item.status, item.completed_at = Status.VERIFIED, timezone.now()
    item.attention = ""
    if link.method == InsuranceLinkMethod.PRIOR_VERIFICATION and link.verified_by_id != actor.pk:
        item.assignee, item.assigned_at = None, None  # applied by the system
    _save(item)
    _event(item, "VERIFIED", actor, link_id=link.pk, method=link.method)
    _audit_work("insurance.work_verified", item, actor, link_id=link.pk)


def _write_link(
    item,
    client,
    actor,
    *,
    method,
    confirmed,
    evidence_ref,
    note,
    created_client=False,
    source=None,
    receipt=None,
    verifier=None,
    verified_at=None,
):
    """The one controlled operation that creates a verified relationship. `receipt` is given
    only for an earlier link being kept; `verifier` and `verified_at` only when an earlier
    decision is applied without a new one."""
    from .client_policy_services import _receipt_values

    # the one writer of a relationship: only for CRM business that is verified NOW
    _require_verified_business(item)
    txn = item.business_transaction
    if receipt is None:
        first = not InsuranceBusinessReceipt.objects.filter(source_transaction=txn).exists()
        receipt = InsuranceBusinessReceipt.objects.create(
            client=client,
            referring_rm=item.rm,
            received_on=txn.transaction_date,
            # a replacement leaves source_transaction on the first (revoked) receipt
            source_transaction=txn if first else None,
            insurance_type=_insurance_type(txn),
            policy_details=(
                f"{txn.product_category.name}: Rs {txn.amount} "
                f"({txn.get_frequency_display()}), RM reference {txn.external_ref}"
            )[:2000],
            created_by=actor,
            updated_by=actor,
        )
        new_receipt = True
    else:
        new_receipt = False
    link = InsuranceCrmLink.objects.create(
        work_item=item,
        business_transaction=txn,
        cfs_client_id=item.cfs_client_id,
        insurance_client=client,
        receipt=receipt,
        method=method,
        source_link=source,
        status=InsuranceLinkStatus.ACTIVE,
        same_person_confirmed=confirmed,
        evidence_ref=evidence_ref,
        note=note,
        verified_by=verifier or actor,
        verified_at=verified_at or timezone.now(),
    )
    if new_receipt:
        InsuranceClientEvent.objects.create(
            client=client,
            event_type="BUSINESS_RECEIVED",
            actor=actor,
            changes={
                "receipt_id": receipt.pk,
                "client_created": created_client,
                "values": {**_receipt_values(receipt), "source_transaction": txn.pk},
            },
        )
    _client_event(client.pk, "IDENTITY_LINK_VERIFIED", actor, link)
    _complete(item, actor, link)
    return link


def _lock_servicing(record_ids) -> None:
    """Lock these records and their policies WITHOUT waiting, so that who services them cannot
    change between the independence check and the commit. Every ownership change takes one of
    these rows (renewal reassignment locks the policy first). One already under way is a
    conflict; one that starts later waits for this decision."""
    ids = sorted({i for i in record_ids if i is not None})
    if not ids:
        return
    for rows in (
        InsuranceClient.objects.filter(pk__in=ids),
        InsurancePolicy.objects.filter(client_id__in=ids),
    ):
        _without_waiting(
            rows.select_for_update(nowait=True, no_key=True, of=("self",))
            .order_by("pk")
            .values_list("pk", flat=True)
        )


def _chosen_record(actor, item, record_id):
    """A record the reviewer may compare for this item, locked and usable for this CRM client.
    Any other id answers exactly like a missing one."""
    client = None
    if record_id in reviewable(actor, item, [record_id]):
        _lock_crm_client(item.cfs_client_id)
        _lock_servicing(required_records(item) | {record_id})
        client = InsuranceClient.objects.get(pk=record_id)  # locked above
    if client is None:
        raise WorkNotFound("Insurance record not found.")
    if not client.is_active:
        raise InsuranceStateConflict("Reactivate the Insurance record first.")
    if not _usable_record(client, item.cfs_client_id):
        raise InsuranceStateConflict(
            "This Insurance record already holds business of another CRM client."
        )
    return client


@transaction.atomic
def apply_verified(*, actor, item_id: int, version: int, insurance_client: int):
    """The identity of this CRM client and this record is already decided: attach the business
    without verifying identity again. No new identity decision, so creating the record does not
    disqualify; the submitter and RM rules still apply."""
    item = _mine_for_decision(actor, item_id, version)
    client = _chosen_record(actor, item, insurance_client)
    source = (
        _identity_decisions(item.cfs_client_id)
        .filter(insurance_client=client)
        .order_by("-verified_at", "-id")
        .first()
    )
    if source is None:
        raise InsuranceStateConflict("Nothing is verified yet: verify the identity.")
    if _identity_changed_since(client.pk, source.verified_at):
        raise InsuranceStateConflict(
            "The record's name or mobile changed since it was verified. Verify it again."
        )
    under_review = _under_legacy_review(item)
    if under_review is not None and under_review.pk != client.pk:
        raise InsuranceStateConflict("Confirm or reject the earlier link first.")
    _require_verified_business(item)
    if serviced_by(actor, required_records(item) | {client.pk}):
        raise InsuranceAccessDenied(f"{SERVICING} Return this item for another reviewer.")
    problem = independence_problem(actor, item)
    if problem and under_review is None:
        raise InsuranceAccessDenied(f"{problem} Return this item for another reviewer.")
    if actor.pk in (item.submitted_by_id, item.rm.user_id):
        raise InsuranceAccessDenied("You cannot decide business you submitted or own.")
    if under_review is None and not has_required_access(actor, item):
        raise InsuranceAccessDenied(f"{NOT_YOURS} Return it for another reviewer.")
    _write_link(
        item,
        client,
        actor,
        method=InsuranceLinkMethod.PRIOR_VERIFICATION,
        confirmed=False,
        evidence_ref="",
        note="",
        source=source,
        receipt=item.source_receipt if under_review is not None else None,
    )
    return item


@transaction.atomic
def create_record(*, actor, item_id: int, version: int, note: str = "") -> InsuranceWorkItem:
    """No existing record is this person: create one from the details the RM already gave."""
    from .client_policy_services import _client_values, _lock_client_keys

    item = _mine_for_decision(actor, item_id, version)
    _lock_crm_client(item.cfs_client_id)
    _require_verified_business(item)
    _require_ready_to_link(item)
    _lock_servicing(required_records(item))
    _require_can_decide(actor, item)
    note = _text(
        note,
        "note",
        MAX_REASON,
        required=bool(required_records(item)),
        message="Say why no suggested record is this person, or why identity is not proven.",
    )
    cfs = Client.objects.get(pk=item.cfs_client_id)  # locked above
    name, key = _insurance_name(cfs)
    mobile_key = _mobile_key(cfs) or f"cfs-{cfs.pk}"
    _lock_client_keys(key, mobile_key)
    client = InsuranceClient.objects.create(
        name=name,
        name_key=key,
        mobile=(cfs.mobile_raw or mobile_key)[:24],
        mobile_key=mobile_key,
        email=cfs.email or "",
        remarks="Created from CRM business after Insurance verification.",
        # No servicing owner: verifying is not servicing, and no allocation rule exists. It
        # joins the Insurance Manager's existing unassigned queue ("Assign to employee").
        created_by=actor,
        updated_by=actor,
    )
    InsuranceClientEvent.objects.create(
        client=client,
        event_type="CREATED",
        actor=actor,
        changes={
            "values": _client_values(client),
            "source": {"crm_transaction_id": item.business_transaction_id},
        },
    )
    record(
        action="insurance.client_created",
        entity_type="insurance_client",
        entity_id=client.pk,
        actor=actor,
        extra={"source": "insurance_work", "work_item": item.pk},
    )
    _write_link(
        item,
        client,
        actor,
        method=InsuranceLinkMethod.NEW_RECORD,
        confirmed=False,
        evidence_ref="",
        note=note,
        created_client=True,
    )
    _apply_to_waiting(item)
    return item


@transaction.atomic
def verify_record(
    *,
    actor,
    item_id: int,
    version: int,
    insurance_client: int,
    same_person_confirmed: bool = False,
    evidence_ref: str = "",
    note: str = "",
) -> InsuranceWorkItem:
    """Link an EXISTING record only after identity is proven."""
    require_reviewer(actor)
    evidence = _identity_proof(same_person_confirmed, evidence_ref)
    note = _text(note, "note", MAX_REASON)
    item = _mine_for_decision(actor, item_id, version)
    _require_verified_business(item)
    _require_ready_to_link(item)
    client = _chosen_record(actor, item, insurance_client)
    _require_can_decide(actor, item, chosen=client)
    _write_link(
        item,
        client,
        actor,
        method=InsuranceLinkMethod.EXISTING_RECORD,
        confirmed=True,
        evidence_ref=evidence,
        note=note,
        created_client=False,
    )
    _apply_to_waiting(item)
    return item


def _require_legacy(item) -> None:
    if _under_legacy_review(item) is None:
        raise InsuranceStateConflict("There is no earlier link waiting for review.")


@transaction.atomic
def confirm_legacy(
    *,
    actor,
    item_id: int,
    version: int,
    same_person_confirmed: bool = False,
    evidence_ref: str = "",
    note: str = "",
) -> InsuranceWorkItem:
    require_reviewer(actor)
    evidence = _identity_proof(same_person_confirmed, evidence_ref)
    note = _text(note, "note", MAX_REASON)
    item = _mine_for_decision(actor, item_id, version)
    _require_legacy(item)
    receipt = item.source_receipt
    _lock_crm_client(item.cfs_client_id)
    _require_verified_business(item)
    _lock_servicing([receipt.client_id])
    client = InsuranceClient.objects.get(pk=receipt.client_id)  # locked above
    if (
        InsuranceCrmLink.objects.filter(insurance_client=client, status=InsuranceLinkStatus.ACTIVE)
        .exclude(cfs_client_id=item.cfs_client_id)
        .exists()
    ):
        raise InsuranceStateConflict(
            "This record is verified for another CRM client. Reject this earlier link."
        )
    _require_can_decide(actor, item, chosen=client)
    _write_link(
        item,
        client,
        actor,
        method=InsuranceLinkMethod.LEGACY_CONFIRMED,
        confirmed=True,
        evidence_ref=evidence,
        note=note,
        receipt=receipt,
    )
    _apply_to_waiting(item)
    return item


def _needs_replacement(item, actor, reason: str) -> None:
    from apps.crm.models import TransactionStatus

    if item.business_transaction.status != TransactionStatus.VERIFIED:
        _cancel(item, actor)
        return
    item.completed_at = None
    item.status = Status.CORRECTION_REQUIRED
    _save(item)
    _event(item, "CORRECTION_REQUIRED", actor, reason=reason)


@transaction.atomic
def reject_legacy(*, actor, item_id: int, version: int, reason: str) -> InsuranceWorkItem:
    """The earlier link is wrong or unproven. It is recorded as revoked; every underlying
    record stays. The same item then needs a freshly verified replacement."""
    item = _mine_for_decision(actor, item_id, version)
    _require_legacy(item)
    reason = _text(reason, "reason", MAX_REASON, required=True, message="Give the reason.")
    _lock_crm_client(item.cfs_client_id)
    receipt = item.source_receipt
    _lock_servicing([receipt.client_id])
    _require_can_decide(actor, item)
    link = InsuranceCrmLink.objects.create(
        work_item=item,
        business_transaction=item.business_transaction,
        cfs_client_id=item.cfs_client_id,
        insurance_client_id=receipt.client_id,
        receipt=receipt,
        method=InsuranceLinkMethod.LEGACY_REJECTED,
        status=InsuranceLinkStatus.REVOKED,
        revoked_by=actor,
        revoked_at=timezone.now(),
        revoke_reason=reason,
    )
    _client_event(receipt.client_id, "LEGACY_LINK_REJECTED", actor, link)
    _event(item, "LEGACY_REJECTED", actor, link_id=link.pk, reason=reason)
    _needs_replacement(item, actor, "legacy_link_rejected")  # the same reviewer continues
    return item


def can_revoke(user, link) -> bool:
    """Correction duty (the caller is already an eligible verifier): whoever can already open
    the record, or made a decision on this pair. Never the submitter or RM."""
    if link.status != InsuranceLinkStatus.ACTIVE:
        return False
    if link.insurance_client_id in can_access(user, [link.insurance_client_id]):
        return True
    return InsuranceCrmLink.objects.filter(
        cfs_client_id=link.cfs_client_id,
        insurance_client_id=link.insurance_client_id,
        verified_by=user,
    ).exists()


@transaction.atomic
def revoke_link(*, actor, link_id: int, reason: str) -> InsuranceWorkItem:
    """Withdraw a verified relationship. A wrong identity is wrong for ALL the business that
    relies on it, so every active link of the same CRM client and record is revoked together.
    Nothing is deleted or merged. Each affected item needs a freshly verified replacement."""
    require_reviewer(actor)
    reason = _text(reason, "reason", MAX_REASON, required=True, message="Give the reason.")
    target = InsuranceCrmLink.objects.filter(pk=link_id).first()
    if target is None or not (
        can_revoke(actor, target)
        or target.verified_by_id == actor.pk
        or target.insurance_client_id in can_access(actor, [target.insurance_client_id])
    ):
        raise WorkNotFound()
    if target.status != InsuranceLinkStatus.ACTIVE:
        raise InsuranceStateConflict("This link is already revoked.")
    # ONE lock order, shared with CRM verification (which holds the CRM client row, then reaches
    # the Insurance record): work items -> CRM client -> Insurance record -> links. Taking the
    # Insurance record first and then needing the CRM client (an insert that refers to it) while
    # a verification held the client and wanted the record was a deadlock.
    pair = InsuranceCrmLink.objects.filter(
        cfs_client_id=target.cfs_client_id,
        insurance_client_id=target.insurance_client_id,
        status=InsuranceLinkStatus.ACTIVE,
    )
    item_ids = sorted(pair.values_list("work_item_id", flat=True))
    _lock_business(pair.values_list("business_transaction_id", flat=True))
    items = [_locked_item(i) for i in item_ids]  # items are always locked before links
    _lock_crm_client(target.cfs_client_id)
    InsuranceClient.objects.select_for_update(of=("self",)).get(pk=target.insurance_client_id)
    # A verification of more business of this CRM client may have applied the same decision while
    # the locks were being taken: its item exists now and its link is part of this revocation
    # (the CRM client lock keeps any further one out). Lock those items too, never skip them.
    late = sorted(set(pair.values_list("work_item_id", flat=True)) - set(item_ids))
    if late:  # waiting here, after the client lock, could deadlock: take them or refuse
        _lock_business(
            pair.filter(work_item_id__in=late).values_list("business_transaction_id", flat=True)
        )
        items += [_locked_item(i, nowait=True) for i in late]
    if any(actor.pk in (i.submitted_by_id, i.rm.user_id) for i in items):
        raise InsuranceAccessDenied("You cannot correct business you submitted or own.")
    result = None
    # applied (PRIOR_VERIFICATION) links first, then the decisions they rely on
    links = sorted(pair.select_for_update(), key=lambda x: (x.source_link_id is None, x.pk))
    if target.pk not in {link.pk for link in links}:
        # Revoked by someone else while the locks were being taken: nothing else is touched.
        raise InsuranceStateConflict("This link is already revoked.")
    for link in links:
        item = next(i for i in items if i.pk == link.work_item_id)
        link.status = InsuranceLinkStatus.REVOKED
        link.revoked_by, link.revoked_at, link.revoke_reason = actor, timezone.now(), reason
        link.save(update_fields=["status", "revoked_by", "revoked_at", "revoke_reason"])
        _client_event(link.insurance_client_id, "IDENTITY_LINK_REVOKED", actor, link)
        _event(item, "LINK_REVOKED", actor, link_id=link.pk, reason=reason)
        _audit_work("insurance.work_link_revoked", item, actor, link_id=link.pk)
        item.assignee, item.assigned_at = None, None
        _needs_replacement(item, actor, "link_revoked")
        if item.status in OPEN:
            assign(item, reason="link_revoked", actor=actor)
        if link.pk == target.pk:
            result = item
    return result


# --- reading ----------------------------------------------------------------------------------


def _with_relations(qs):
    return qs.select_related(
        "business_transaction__product_category",
        "business_transaction__intake",
        "cfs_client",
        "rm",
        "assignee__user",
        "source_receipt__client",
    )


def queue(actor, view: str = "mine"):
    """My assigned work, or the work I decided. There is no list of everyone's links."""
    require_reviewer(actor)
    items = InsuranceWorkItem.objects.all()
    if view == "completed":
        items = items.filter(
            pk__in=InsuranceCrmLink.objects.filter(
                Q(verified_by=actor) | Q(revoked_by=actor)
            ).values("work_item_id")
        ).order_by("-updated_at", "-id")
    else:
        items = items.filter(assignee__user=actor, status__in=WITH_REVIEWER)
        items = items.order_by("created_at", "id")
    return _with_relations(items)


def team_summary(actor) -> dict:
    """Counts only, so unassigned and legacy work is never invisible to the verifier team."""
    require_reviewer(actor)
    waiting = InsuranceWorkItem.objects.filter(status__in=OPEN)
    return {
        "open": waiting.count(),
        "unassigned": waiting.filter(assignee__isnull=True).count(),
        "legacy_open": waiting.filter(kind=InsuranceWorkKind.LEGACY_REVIEW).count(),
    }


def get_for_reviewer(actor, item_id):
    """(item, is_mine). Otherwise only work I decided, or a verified item whose record I can
    already open (correction duty). Anything else is not found."""
    require_reviewer(actor)
    item = _with_relations(InsuranceWorkItem.objects.filter(pk=item_id)).first()
    if item is None:
        raise WorkNotFound()
    mine = (
        item.assignee is not None
        and item.assignee.user_id == actor.pk
        and item.status in WITH_REVIEWER
    )
    if mine or item.links.filter(Q(verified_by=actor) | Q(revoked_by=actor)).exists():
        return item, mine
    linked = item.links.filter(status=InsuranceLinkStatus.ACTIVE).values_list(
        "insurance_client_id", flat=True
    )
    if item.status == Status.VERIFIED and can_access(actor, list(linked)):
        return item, mine
    raise WorkNotFound()


def sees_private_notes(user, item) -> bool:
    """Typed reasons may name a record: only for someone who can open every record involved."""
    involved = set(item.links.values_list("insurance_client_id", flat=True))
    involved |= required_records(item)
    return involved <= reviewable(user, item, involved)


def access_candidates(item, record_id, today, reviewers) -> list:
    """Eligible reviewers who could take the item if given access to this record: no Digital
    Marketing access (eligibility), independent of the submitter and RM, not currently
    servicing a record to be compared, never the creator of the record (unless this client and
    record are already verified, when no new identity decision is needed), not someone who
    returned the item, and not on leave."""
    from .renewal_services import assignee_problem

    record_ = InsuranceClient.objects.get(pk=record_id)
    # an identity that changed since it was verified is a NEW decision: its creator may not
    decided = not _needs_reverification(item.cfs_client_id, record_id)
    barred = _returners(item)
    return [
        e
        for e in reviewers
        if e.user_id not in barred
        and assignee_problem(e) is None
        and not serviced_by(e.user, [record_id])
        and not independence_problem(e.user, item, chosen=None if decided else record_)
        and not on_leave(e, today)
    ]


def _grantable(manager, item, record_id, today, reviewers) -> list:
    """Who THIS manager could give access to: never themselves."""
    return [
        e for e in access_candidates(item, record_id, today, reviewers) if e.user_id != manager.pk
    ]


def _require_assigner(actor) -> None:
    confidentiality.require_unrestricted(actor)
    if not is_insurance_manager(actor):
        raise InsuranceAccessDenied()


def access_requests(actor, now=None) -> list[dict]:
    """For an Insurance Manager: every blocked item, the records it needs compared and who
    could be given access. A record outside the manager's own reach shows only its number and
    responsible employee, never its client details."""
    _require_assigner(actor)
    today = to_ist(now or timezone.now()).date()
    needs = _blocked_needs()
    wanted = set().union(*(ids for _, ids in needs)) if needs else set()
    mine = assignable(actor, wanted)
    reviewers = eligible_reviewers()
    records = {
        r.pk: r
        for r in InsuranceClient.objects.select_related("responsible_employee").filter(
            pk__in=wanted
        )
    }
    rows = []
    for item, ids in needs:
        if not ids:
            continue
        rows.append(
            {
                "work_item": item.pk,
                "waiting_days": max((timezone.now() - item.created_at).days, 0),
                "records": [
                    {
                        "id": pk,
                        "name": records[pk].name if pk in mine else None,
                        "owner_name": getattr(records[pk].responsible_employee, "full_name", None),
                        "version": records[pk].version,
                        "reviewers": [
                            {"id": e.pk, "full_name": e.full_name}
                            for e in _grantable(actor, item, pk, today, reviewers)
                        ],
                    }
                    for pk in sorted(ids)
                ],
            }
        )
    return rows


def access_resolution(item, managers, today, reviewers) -> str:
    """Whether any Insurance Manager can unblock the item; says nothing about the record."""
    ids = required_records(item)
    for manager in managers:
        for pk in ids:
            if _grantable(manager, item, pk, today, reviewers):
                return "MANAGER_CAN_RESOLVE"
    return "NOBODY_CAN_RESOLVE"


@transaction.atomic
def grant_access(
    *,
    actor,
    item_id: int,
    insurance_client: int,
    client_version: int,
    reviewer: int,
    reason: str,
) -> InsuranceWorkItem:
    """An Insurance Manager gives ANOTHER eligible, independent verifier access to one blocking
    record for this one work item; the system then routes the item. Nobody's responsibility
    for the record, its policies or renewals changes. Recorded in the item's history."""
    _require_assigner(actor)
    reason = _text(reason, "reason", MAX_REASON, required=True, message="Give the reason.")
    item = _locked_item(item_id)
    if (
        item is None
        or item.status not in OPEN
        or item.attention != InsuranceWorkAttention.ACCESS_REQUIRED
        or insurance_client not in required_records(item)
    ):
        raise WorkNotFound()  # the same answer whichever it is
    _lock_servicing([insurance_client])
    if InsuranceClient.objects.get(pk=insurance_client).version != client_version:
        raise InsuranceRecordVersionConflict()
    today = to_ist(timezone.now()).date()
    target = next(
        (
            e
            for e in _grantable(actor, item, insurance_client, today, eligible_reviewers())
            if e.pk == reviewer
        ),
        None,
    )
    if target is None:
        raise FieldValidationError(
            fields={"reviewer": ["Choose an eligible independent verifier from the list."]}
        )
    granted = {"reviewer_employee": target.pk, "insurance_client": insurance_client}
    _event(item, "ACCESS_GRANTED", actor, reason=reason, **granted)
    _audit_work("insurance.work_access_granted", item, actor, **granted)
    assign(item, reason="access_granted", actor=actor)
    return item


# --- responsibility of a record the workflow created ------------------------------------------


def _handover_record(actor, client_id, *, lock=False):
    confidentiality.require_unrestricted(actor)
    me = scope.acting_employee(actor)
    qs = InsuranceClient.objects.all()
    if lock:
        qs = qs.select_for_update(of=("self",))
    client = qs.filter(pk=client_id).first()
    if (
        me is None
        or client is None
        or client.responsible_employee_id != me.pk
        or not InsuranceCrmLink.objects.filter(
            insurance_client_id=client_id, method=InsuranceLinkMethod.NEW_RECORD
        ).exists()
    ):
        raise WorkNotFound()
    return client


def handover_choices(actor, client_id) -> list:
    from apps.org.models import Employee

    from .access import INSURANCE_DEPARTMENT_CODE
    from .renewal_services import assignee_problem

    client = _handover_record(actor, client_id)
    people = (
        Employee.objects.select_related("user", "department")
        .filter(is_active=True, department__code=INSURANCE_DEPARTMENT_CODE)
        .exclude(pk=client.responsible_employee_id)
        .order_by("full_name", "id")
    )
    return [e for e in people if assignee_problem(e) is None]


@transaction.atomic
def hand_over(*, actor, client_id: int, version: int, employee_id: int, reason: str):
    """The default workflow owner passes a record THIS WORKFLOW created to another Insurance
    employee (the same targets an Insurance Manager may assign). Only the current responsible
    employee, only such records; policies keep their own responsible employee. Audited."""
    reason = _text(reason, "reason", MAX_REASON, required=True, message="Give the reason.")
    client = _handover_record(actor, client_id, lock=True)
    if client.version != version:
        raise InsuranceRecordVersionConflict()
    target = next((e for e in handover_choices(actor, client_id) if e.pk == employee_id), None)
    if target is None:
        raise FieldValidationError(
            fields={"responsible_employee": ["Choose an Insurance employee from the list."]}
        )
    old = client.responsible_employee
    client.responsible_employee = target
    client.version += 1
    client.updated_by = actor
    client.save(update_fields=["responsible_employee", "version", "updated_by", "updated_at"])
    InsuranceClientEvent.objects.create(
        client=client,
        event_type="REASSIGNED",
        actor=actor,
        changes={
            "fields": {"responsible_employee": {"old": old.full_name, "new": target.full_name}}
        },
    )
    record(
        action="insurance.client_reassigned",
        entity_type="insurance_client",
        entity_id=client.pk,
        actor=actor,
        new={"fields": ["responsible_employee"], "responsible_employee_id": target.pk},
        extra={"source": "workflow_owner_handover", "reason": reason},
    )
    return client


def links_of_record(actor, client_id):
    """The CRM links of one Insurance record the reviewer may already open."""
    require_reviewer(actor)
    if not (
        scope.can_see_client(actor, client_id)
        or scope.unassigned_clients(actor).filter(pk=client_id).exists()
    ):
        raise WorkNotFound()
    return (
        InsuranceCrmLink.objects.filter(insurance_client_id=client_id)
        .select_related(
            "insurance_client",
            "cfs_client",
            "verified_by__employee",
            "revoked_by__employee",
        )
        .order_by("id")
    )


def record_capabilities(actor, client_id) -> dict:
    """What the CRM-link controls of one record may offer THIS user: the same rules the
    endpoints enforce, evaluated without writing anything. The endpoints stay the boundary."""
    none = {"view_crm_links": False, "hand_over_responsibility": False}
    if confidentiality.is_restricted_viewer(actor):
        return none
    try:
        links_of_record(actor, client_id)
        view = True
    except AppError:
        view = False
    try:
        _handover_record(actor, client_id)
        hand = True
    except AppError:
        hand = False
    return {"view_crm_links": view, "hand_over_responsibility": hand}


def oversight(actor):
    """For verification management: waiting work with no client information at all."""
    confidentiality.require_unrestricted(actor)
    return _with_relations(InsuranceWorkItem.objects.filter(status__in=OPEN)).order_by(
        "created_at", "id"
    )


def next_action(item) -> str:
    if item.status == Status.VERIFIED:
        return "Complete"
    if item.status == Status.CANCELLED:
        return "Closed: the CRM business is no longer verified"
    if item.assignee_id is None:
        if item.attention == InsuranceWorkAttention.ACCESS_REQUIRED:
            return "A reviewer needs access to a record"
        return "Waiting for an eligible independent reviewer"
    if _under_legacy_review(item) is not None:
        return "Confirm or reject the earlier link"
    if item.status == Status.ASSIGNED:
        return "Start the review"
    if item.status == Status.CORRECTION_REQUIRED:
        return "Verify a replacement relationship"
    return "Create a new record or verify an existing one"


def rm_status(txn) -> str | None:
    """All a CRM user is told. One PROCESSING for every unfinished state, whatever suggestions,
    reviewers or assignment are behind it. ACTION_NEEDED is reserved for a state that needs the
    RM to do something: this workflow has none, so it is never returned today."""
    from apps.crm.models import TransactionStatus

    item = getattr(txn, "insurance_work", None)
    if txn.status == TransactionStatus.REVERSED:
        return None
    if item is None:
        # verified insurance business whose work item is still to be created by sweep()
        return "PROCESSING" if txn.status == TransactionStatus.VERIFIED else None
    if item.status == Status.CANCELLED:
        return None
    return "VERIFIED" if item.status == Status.VERIFIED else "PROCESSING"
