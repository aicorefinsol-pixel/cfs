"""HR Hiring API (/api/v1/hr-hiring/ and /api/v1/reason-review/). Thin: every rule lives in
services.py / review_center.py and is enforced there again; each view declares its permission
class."""

from django.db.models import Q
from django.http import FileResponse
from drf_spectacular.utils import extend_schema
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.errors import FieldValidationError
from apps.performance import config_services

from .. import access, review_center, services
from ..errors import HiringNotFound
from ..models import Evidence, Hold, MatrixVersion, Requirement, RequirementStatus
from . import presenters as p

TAG = "hr hiring"
RELATED = ("department", "hr_owner__department", "initiated_by", "matrix")


def _qs(user):
    qs = Requirement.objects.select_related(*RELATED).prefetch_related(
        "stages__completed_by__department", "evidence", "closures"
    )
    if access.can_read_all(user):
        return qs
    me = access.employee_of(user)
    if access.is_hr(user) and me is not None:
        return qs.filter(Q(hr_owner=me) | Q(stages__completed_by=me)).distinct()
    return qs.none()


def _get(user, pk) -> Requirement:
    obj = _qs(user).filter(pk=pk).first()
    if obj is None:
        raise HiringNotFound()
    return obj


def _out(request, pk, status=200):
    return Response(
        p.requirement_dict(_get(request.user, pk), request.user, detail=True), status=status
    )


class AccessView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=[TAG], responses={200: dict})
    def get(self, request):
        u = request.user
        matrix = MatrixVersion.objects.order_by("-effective_from", "-version").first()
        try:
            current = services.current_matrix()
        except Exception:
            current = matrix
        return Response(
            {
                "is_hr": access.is_hr(u),
                "is_admin": access.is_admin_writer(u),
                "is_boss": access.is_boss(u),
                "can_read_all": access.can_read_all(u),
                "can_review_center": access.can_read_all(u) or access.is_hr(u),
                "sla_working_days": services.SLA_WORKING_DAYS,
                "matrix": p.matrix_dict(current) if current else None,
                "hr_kra_maximum": str(config_services.TOTAL_POINTS),
            }
        )


class OptionsView(APIView):
    """Choices for the create / reassign forms: departments and active HR employees with a login."""

    permission_classes = [access.IsAdminOrBoss]

    @extend_schema(tags=[TAG], responses={200: dict})
    def get(self, request):
        from apps.accounts import roles
        from apps.org.models import Department, Employee

        hr = (
            Employee.objects.filter(
                is_active=True, user__is_active=True, user__groups__name=roles.HR
            )
            .exclude(user__groups__name=roles.BOSS)
            .select_related("department")
            .distinct()
            .order_by("full_name")
        )
        return Response(
            {
                "departments": [
                    {"id": d.pk, "name": d.name} for d in Department.objects.order_by("name")
                ],
                "hr_employees": [{"id": e.pk, "name": e.full_name} for e in hr],
            }
        )


class MatrixView(APIView):
    permission_classes = [access.IsAdminOrBoss]
    parser_classes = [JSONParser]

    @extend_schema(tags=[TAG], responses={200: dict})
    def get(self, request):
        rows = MatrixVersion.objects.select_related("created_by")
        used = set(Requirement.objects.values_list("matrix_id", flat=True))
        current = services.current_matrix()
        return Response(
            {
                "current_id": current.pk,
                "versions": [{**p.matrix_dict(m), "in_use": m.pk in used} for m in rows],
                "can_edit": access.is_admin_writer(request.user),
            }
        )

    @extend_schema(tags=[TAG], request=dict, responses={201: dict})
    def post(self, request):
        d = request.data
        from datetime import date

        try:
            eff = date.fromisoformat(str(d.get("effective_from")))
        except ValueError:
            raise FieldValidationError(fields={"effective_from": ["Choose a date."]}) from None
        m = services.create_matrix_version(
            actor=request.user,
            jd=d.get("jd_weight"),
            interview=d.get("interview_weight"),
            close=d.get("close_weight"),
            effective_from=eff,
            note=d.get("note", ""),
        )
        return Response(p.matrix_dict(m), status=201)


class RequirementListView(APIView):
    permission_classes = [access.IsReader]
    parser_classes = [JSONParser]

    @extend_schema(tags=[TAG], responses={200: dict}, operation_id="hr_hiring_requirements_list")
    def get(self, request):
        q = request.query_params
        qs = _qs(request.user)
        if q.get("status") in RequirementStatus.values:
            qs = qs.filter(status=q["status"])
        if q.get("overdue") == "1":
            qs = qs.filter(overdue_at__isnull=False)
        if q.get("hr_owner", "").isdigit():
            qs = qs.filter(hr_owner_id=int(q["hr_owner"]))
        if q.get("department", "").isdigit():
            qs = qs.filter(department_id=int(q["department"]))
        if q.get("hold") == "pending":
            qs = qs.filter(holds__status="REQUESTED")
        if q.get("q"):
            qs = qs.filter(title__icontains=q["q"][:80])
        try:
            page, size = (
                max(1, int(q.get("page", 1))),
                max(1, min(100, int(q.get("page_size", 25)))),
            )
        except ValueError:
            page, size = 1, 25
        total = qs.count()
        rows = list(qs.order_by("-initiated_at", "-id")[(page - 1) * size : page * size])
        return Response(
            {
                "count": total,
                "page": page,
                "page_size": size,
                "results": [p.requirement_dict(r, request.user) for r in rows],
            }
        )

    @extend_schema(tags=[TAG], request=dict, responses={201: dict})
    def post(self, request):
        d = request.data
        req = services.create_requirement(
            actor=request.user,
            title=d.get("title"),
            department_id=d.get("department"),
            vacancies=d.get("vacancies"),
            jd_details=d.get("jd_details", ""),
            hr_owner_id=d.get("hr_owner"),
        )
        return _out(request, req.pk, 201)


class RequirementDetailView(APIView):
    permission_classes = [access.IsReader]

    @extend_schema(tags=[TAG], responses={200: dict})
    def get(self, request, pk):
        return _out(request, pk)


class EvidenceUploadView(APIView):
    permission_classes = [access.IsHr]
    parser_classes = [MultiPartParser]

    @extend_schema(tags=[TAG], request=dict, responses={201: dict})
    def post(self, request, pk):
        upload = request.FILES.get("file")
        if upload is None:
            raise FieldValidationError(fields={"file": ["Choose a file."]})
        services.upload_evidence(actor=request.user, req_id=pk, upload=upload)
        return _out(request, pk, 201)


class EvidenceDownloadView(APIView):
    """Private download: the assigned HR employee, Admin and Boss."""

    permission_classes = [access.IsReader]

    @extend_schema(tags=[TAG], responses={200: bytes})
    def get(self, request, pk):
        row = Evidence.objects.filter(pk=pk).first()
        if row is None:
            raise HiringNotFound()
        _get(request.user, row.requirement_id)
        return FileResponse(row.file.open("rb"), as_attachment=True, filename=row.original_filename)


class _Action(APIView):
    parser_classes = [JSONParser]
    permission_classes = [IsAuthenticated]  # each service re-checks the role and the ownership

    def run(self, request, pk):  # pragma: no cover
        raise NotImplementedError

    @extend_schema(tags=[TAG], request=dict, responses={200: dict})
    def post(self, request, pk):
        self.run(request, pk)
        return _out(request, pk)


class StageCompleteView(_Action):
    permission_classes = [IsAuthenticated]  # each service re-checks the role and the ownership

    @extend_schema(tags=[TAG], request=dict, responses={200: dict})
    def post(self, request, pk, stage):
        services.complete_stage(
            actor=request.user, req_id=pk, stage=stage, note=request.data.get("note", "")
        )
        return _out(request, pk)


class ProgressView(_Action):
    permission_classes = [IsAuthenticated]  # each service re-checks the role and the ownership

    def run(self, request, pk):
        services.record_progress(actor=request.user, req_id=pk, note=request.data.get("note"))


class CloseView(_Action):
    permission_classes = [IsAuthenticated]  # each service re-checks the role and the ownership

    def run(self, request, pk):
        services.close_positions(
            actor=request.user,
            req_id=pk,
            count=request.data.get("count"),
            note=request.data.get("note", ""),
        )


class ReassignView(_Action):
    permission_classes = [IsAuthenticated]  # each service re-checks the role and the ownership

    def run(self, request, pk):
        services.reassign(
            actor=request.user,
            req_id=pk,
            hr_owner_id=request.data.get("hr_owner"),
            reason=request.data.get("reason"),
        )


class CancelView(_Action):
    permission_classes = [IsAuthenticated]  # each service re-checks the role and the ownership

    def run(self, request, pk):
        services.cancel(actor=request.user, req_id=pk, reason=request.data.get("reason"))


class HoldRequestView(_Action):
    permission_classes = [IsAuthenticated]  # each service re-checks the role and the ownership

    def run(self, request, pk):
        services.request_hold(actor=request.user, req_id=pk, reason=request.data.get("reason"))


class OverdueReasonView(_Action):
    permission_classes = [IsAuthenticated]  # each service re-checks the role and the ownership

    def run(self, request, pk):
        services.submit_overdue_reason(
            actor=request.user, req_id=pk, reason=request.data.get("reason")
        )


class ReviewResponseView(_Action):
    permission_classes = [IsAuthenticated]  # each service re-checks the role and the ownership

    def run(self, request, pk):
        services.respond_to_review(
            actor=request.user, req_id=pk, response=request.data.get("response")
        )


class HoldDecideView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    @extend_schema(tags=[TAG], request=dict, responses={200: dict})
    def post(self, request, pk):
        h = services.decide_hold(
            actor=request.user,
            hold_id=pk,
            decision=request.data.get("decision"),
            reason=request.data.get("reason", ""),
        )
        return _out(request, h.requirement_id)


class HoldEndView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    @extend_schema(tags=[TAG], request=dict, responses={200: dict})
    def post(self, request, pk):
        h = services.end_hold(actor=request.user, hold_id=pk)
        return _out(request, h.requirement_id)


class HolderListView(APIView):
    """Hold requests waiting for the Admin."""

    permission_classes = [access.IsAdminOrBoss]

    @extend_schema(tags=[TAG], responses={200: dict})
    def get(self, request):
        rows = (
            Hold.objects.filter(status="REQUESTED")
            .select_related("requirement", "requested_by")
            .order_by("requested_at")
        )
        return Response(
            [
                {
                    "id": h.pk,
                    "requirement_id": h.requirement_id,
                    "ref": h.requirement.ref,
                    "title": h.requirement.title,
                    "requested_by": h.requested_by.full_name,
                    "reason": h.request_reason,
                    "requested_at": h.requested_at,
                }
                for h in rows[:200]
            ]
        )


# ---- consolidated review centre ------------------------------------------------------------------
class ReviewQueueView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["reason review"], responses={200: dict}, operation_id="reason_review_queue"
    )
    def get(self, request):
        q = request.query_params
        return Response(
            review_center.queue(
                request.user,
                source=q.get("source") or None,
                status=q.get("status") or None,
                employee=q.get("employee") or None,
                department=q.get("department") or None,
                page=q.get("page", 1),
                page_size=q.get("page_size", 25),
            )
        )


class ReviewCaseView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["reason review"], responses={200: dict})
    def get(self, request, ref):
        return Response(review_center.case(request.user, ref))


class ReviewActionView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    @extend_schema(tags=["reason review"], request=dict, responses={200: dict})
    def post(self, request, ref):
        return Response(
            review_center.review(
                actor=request.user,
                ref=ref,
                decision=request.data.get("decision"),
                comment=request.data.get("comment", ""),
            )
        )
