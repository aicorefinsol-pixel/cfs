"""Read-only API of the quarterly Portfolio Review Completion (Package 4). Every endpoint answers
404
unless PORTFOLIO_REVIEW_TRACKER_ENABLED is exactly true (checked first). No new permission exists:

  me/                  the signed-in RM's own quarter and client-wise tracker
  (clients.work_own_clients;
                       never a Boss - the same rule as the review schedule);
  rms/                 per-RM summaries: figures only, never a client id (crm.view_rm_dashboards, as
                       the RM overview; a Boss follows the same rule);
  rms/<employee_id>/   one RM's full tracker (clients.manage_all_clients or view_all_clients; never
  a
                       Boss, who has no part in the portfolio-review workflow). Only an RM can be
                       asked for: any other employee id answers 404 and discloses no name;

Clients whose quarter-start assignment is unproven belong to no RM: their identities are returned
only
to an Admin (clients.manage_all_clients), on the two Admin-visible endpoints; everyone else gets
their
number and the reasons.
  quarters/            the quarters that can be chosen.

Nothing here writes anything."""

from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.exceptions import NotFound
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.clients import confidentiality, portfolio
from apps.clients import perms as client_perms
from apps.clients.confidentiality import AggregateAccess
from apps.core.errors import FieldValidationError
from apps.crm import perms as crm_perms

from .. import completion, quarters
from ..flags import tracker_enabled
from ..models import QuarterAssignmentSnapshot

TAG = "Portfolio review completion"
PARAM = OpenApiParameter(
    "quarter", str, description="A quarter such as 2027Q1 (default: the current one)."
)


class TrackerEnabled(BasePermission):
    def has_permission(self, request, view):
        if not tracker_enabled():
            raise NotFound()
        return True


class NotBoss(BasePermission):
    def has_permission(self, request, view):
        return not portfolio._is_boss(request.user)


class HoldsAny(BasePermission):
    perms: tuple = ()

    def has_permission(self, request, view):
        return any(request.user.has_perm(p) for p in self.perms)


class RmOwn(HoldsAny):
    perms = (client_perms.WORK_OWN_CLIENTS,)


class RmOverview(HoldsAny):
    perms = (crm_perms.VIEW_RM_DASHBOARDS,)


class ClientLevelReader(HoldsAny):
    perms = (client_perms.MANAGE_ALL_CLIENTS, client_perms.VIEW_ALL_CLIENTS)


def _sees_unresolved(user) -> bool:
    """Only an Admin (manage_all_clients, never a Boss) may see unproven clients' identities."""
    return user.has_perm(client_perms.MANAGE_ALL_CLIENTS) and not portfolio._is_boss(user)


def _may_open_rm(employee, quarter) -> bool:
    """Who `rms/<id>/` may name. An RM is proven by the organisation (the RM department, current or
    former) or by the frozen snapshot of the REQUESTED quarter that names the employee as holding
    clients at its start. A historical ClientAssignment alone proves nothing: an Admin who once
    held a
    client is not an RM, and an unrelated employee never has a name disclosed."""
    from ..snapshots import RM_DEPARTMENT_CODE

    if employee.department_id and employee.department.code == RM_DEPARTMENT_CODE:
        return True
    return QuarterAssignmentSnapshot.objects.filter(
        rm_id=employee.pk, quarter_start=quarter.start
    ).exists()


def _quarter(request) -> quarters.Quarter:
    raw = request.query_params.get("quarter")
    if not raw:
        return quarters.at(timezone.now())
    try:
        return quarters.parse(raw)
    except quarters.BadQuarter as exc:
        raise FieldValidationError(fields={"quarter": [str(exc)]}) from exc


def _unavailable(quarter, now, rm=None) -> dict:
    """The honest answer when there is no snapshot: why, never an invented figure."""
    if not quarter.reconstructable:
        reason = "NOT_AVAILABLE"
        message = "No quarterly figures exist before Q4 2026: that history was never recorded."
    elif not quarter.has_started(now):
        reason, message = "FUTURE", "This quarter has not started yet."
    else:
        reason = "SNAPSHOT_PENDING"
        message = "The quarter-start snapshot has not been created yet; it is built automatically."
    body = {
        **completion.quarter_block(quarter, now),
        "available": False,
        "reason": reason,
        "message": message,
    }
    if rm is not None:
        body["rm"] = rm
    return body


def _snapshot(quarter, rm_id, now):
    if not quarter.reconstructable or not quarter.has_started(now):
        return None
    return (
        QuarterAssignmentSnapshot.objects.filter(quarter_start=quarter.start, rm_id=rm_id)
        .select_related("rm")
        .first()
    )


BASE = [TrackerEnabled, IsAuthenticated]


def _without(node, hidden: set):
    """`node` without any row about a hidden client, or its id in a counted list."""
    if isinstance(node, dict):
        return {
            key: [i for i in value if i not in hidden]
            if key == "counted_client_ids"
            else _without(value, hidden)
            for key, value in node.items()
        }
    if isinstance(node, (list, tuple)):
        return [
            _without(item, hidden)
            for item in node
            if not (isinstance(item, dict) and item.get("client_id") in hidden)
        ]
    return node


def _respond(request, body) -> Response:
    """Second layer only: these views already refuse a Digital Marketing holder outright
    (AggregateAccess). Should that ever be lifted, RM-internal clients still leave every list."""
    if confidentiality.is_restricted_viewer(request.user):
        hidden = set(confidentiality.internal_client_ids().values_list("pk", flat=True))
        body = _without(body, hidden)
    return Response(body)


class QuartersView(APIView):
    permission_classes = BASE + [NotBoss] + [AggregateAccess]

    @extend_schema(tags=[TAG], responses=OpenApiTypes.OBJECT)
    def get(self, request):
        now = timezone.now()
        current = quarters.at(now)
        items, quarter = [], quarters.Quarter(quarters.FIRST_INFORMATIONAL)
        while quarter.start <= current.start:
            items.append(
                {
                    "quarter": quarter.label,
                    "is_official": quarter.is_official,
                    "quarter_status": completion.quarter_status_of(quarter, now),
                    "state": completion.quarter_block(quarter, now)["state"],
                }
            )
            quarter = quarters.Quarter(quarter.next_start)
        return Response({"current": current.label, "quarters": list(reversed(items))})


class MyQuarterView(APIView):
    permission_classes = BASE + [NotBoss, RmOwn] + [AggregateAccess]

    @extend_schema(tags=[TAG], parameters=[PARAM], responses=OpenApiTypes.OBJECT)
    def get(self, request):
        employee = getattr(request.user, "employee", None)
        if employee is None:
            raise NotFound()
        quarter, now = _quarter(request), timezone.now()
        snapshot = _snapshot(quarter, employee.pk, now)
        if snapshot is None:
            return Response(
                _unavailable(quarter, now, {"id": employee.pk, "name": employee.full_name})
            )
        return _respond(request, {"available": True, **completion.tracker(snapshot, now)})


class RmSummariesView(APIView):
    permission_classes = BASE + [RmOverview] + [AggregateAccess]

    @extend_schema(
        tags=[TAG],
        parameters=[PARAM],
        responses=OpenApiTypes.OBJECT,
        operation_id="portfolio_review_completion_rm_summaries",
    )
    def get(self, request):
        quarter, now = _quarter(request), timezone.now()
        if not quarter.reconstructable or not quarter.has_started(now):
            return Response({**_unavailable(quarter, now), "rms": []})
        rows, unresolved = [], []
        snapshots = QuarterAssignmentSnapshot.objects.filter(quarter_start=quarter.start)
        for snapshot in snapshots.select_related("rm"):
            figures = completion.compute(snapshot)
            summary = completion.summary_block(
                snapshot,
                quarter,
                figures,
                completion.latest_result(snapshot),
                now,
                with_client_ids=False,
            )
            unresolved = completion.remaining_unresolved(
                snapshot
            )  # quarter-wide, same in every snapshot
            rows.append(
                {
                    "rm": {"id": snapshot.rm_id, "name": snapshot.rm.full_name},
                    "snapshot": completion.snapshot_block(snapshot),
                    "summary": summary,
                    "warnings": completion.warnings(snapshot, quarter),  # counts and reasons only
                }
            )
        rows.sort(key=lambda r: (r["rm"]["name"].lower(), r["rm"]["id"]))
        body = {
            "available": True,
            **completion.quarter_block(quarter, now),
            "quarter_status": completion.quarter_status_of(quarter, now),  # the aggregate rule
            "rms": rows,
        }
        if _sees_unresolved(request.user):
            body["unresolved_clients"] = unresolved  # Admin only; attributed to no RM
        return _respond(request, body)


class RmQuarterView(APIView):
    permission_classes = BASE + [NotBoss, ClientLevelReader] + [AggregateAccess]

    @extend_schema(
        tags=[TAG],
        parameters=[PARAM],
        responses=OpenApiTypes.OBJECT,
        operation_id="portfolio_review_completion_rm_quarter",
    )
    def get(self, request, employee_id: int):
        from apps.org.models import Employee

        quarter, now = _quarter(request), timezone.now()
        employee = Employee.objects.select_related("department").filter(pk=employee_id).first()
        if employee is None or not _may_open_rm(employee, quarter):
            raise NotFound()  # one answer for "unknown" and "not an RM": no name leaks
        snapshot = _snapshot(quarter, employee.pk, now)
        if snapshot is None:
            return Response(
                _unavailable(quarter, now, {"id": employee.pk, "name": employee.full_name})
            )
        return _respond(
            request,
            {
                "available": True,
                **completion.tracker(snapshot, now, see_unresolved=_sees_unresolved(request.user)),
            },
        )
