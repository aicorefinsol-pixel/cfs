"""HR Performance API (/api/v1/hr-performance/). Thin: every rule lives in services.py and is
enforced there again; each view still declares its own permission class."""

from django.conf import settings
from django.http import FileResponse
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status as http
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.errors import FieldValidationError
from apps.core.serializers import ErrorSerializer

from .. import access, services
from . import serializers as s
from .presenters import revision_dict

TAG = "hr performance"
_ERR = {400: ErrorSerializer, 403: ErrorSerializer, 404: ErrorSerializer, 409: ErrorSerializer}


def _valid(serializer_class, data):
    serializer = serializer_class(data=data)
    if not serializer.is_valid():
        raise FieldValidationError(
            fields={k: [str(e) for e in v] for k, v in serializer.errors.items()}
        )
    return serializer.validated_data


def _detail(request, revision):
    return Response(s.HrpRevisionSerializer(revision_dict(revision, request.user)).data)


def _fresh(request, revision_id):
    return services.get_visible_revision(request.user, revision_id)


class AccessView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=[TAG], responses={200: s.HrpAccessSerializer})
    def get(self, request):
        return Response(
            s.HrpAccessSerializer(
                {
                    "can_submit": access.can_submit(request.user),
                    "can_verify": access.can_verify(request.user),
                    "can_read_all": access.can_read_all(request.user),
                    "scoring_enabled": bool(settings.HR_PERFORMANCE_SCORING_ENABLED),
                }
            ).data
        )


class MyMonthsView(APIView):
    permission_classes = [access.IsSubmitter]

    @extend_schema(tags=[TAG], responses={200: s.HrpMonthRowSerializer(many=True), **_ERR})
    def get(self, request):
        rows = []
        for row in services.my_months(request.user):
            head, latest, baseline = row["head"], row["latest"], row["baseline"]
            rows.append(
                {
                    "year": head.year,
                    "month": head.month,
                    "latest_revision_id": latest.pk if latest else None,
                    "latest_revision_no": latest.revision_no if latest else None,
                    "latest_state": latest.state if latest else "",
                    "baseline_revision_id": baseline.pk if baseline else None,
                    "baseline_totals": services.totals(baseline) if baseline else None,
                }
            )
        return Response(s.HrpMonthRowSerializer(rows, many=True).data)


class OpenDraftView(APIView):
    permission_classes = [access.IsSubmitter]

    @extend_schema(tags=[TAG], request=None, responses={200: s.HrpRevisionSerializer, **_ERR})
    def post(self, request, year, month):
        revision = services.open_draft(request.user, int(year), int(month))
        return _detail(request, _fresh(request, revision.pk))


class RevisionDetailView(APIView):
    permission_classes = [access.IsSubmitterOrReader]

    def get_permissions(self):
        # Reading is open to the owner, Admin and Boss; changing the notes is the owner's alone
        # (Admin and Boss get a clear 403, never a silent edit of submitted actuals).
        if self.request.method == "PATCH":
            return [access.IsSubmitter()]
        return super().get_permissions()

    @extend_schema(tags=[TAG], responses={200: s.HrpRevisionSerializer, **_ERR})
    def get(self, request, pk):
        return _detail(request, _fresh(request, pk))

    @extend_schema(
        tags=[TAG], request=s.HrpNotesInput, responses={200: s.HrpRevisionSerializer, **_ERR}
    )
    def patch(self, request, pk):
        data = _valid(s.HrpNotesInput, request.data)
        services.update_notes(
            request.user, pk, data["notes"], expected_version=data.get("expected_version")
        )
        return _detail(request, _fresh(request, pk))


class EntryCreateView(APIView):
    permission_classes = [access.IsSubmitter]

    @extend_schema(
        tags=[TAG], request=s.HrpEntryInput, responses={201: s.HrpRevisionSerializer, **_ERR}
    )
    def post(self, request, pk):
        data = _valid(s.HrpEntryInput, request.data)
        services.add_entry(request.user, pk, dict(data))
        return Response(
            s.HrpRevisionSerializer(revision_dict(_fresh(request, pk), request.user)).data,
            status=http.HTTP_201_CREATED,
        )


class EntryDetailView(APIView):
    permission_classes = [access.IsSubmitter]

    @extend_schema(
        tags=[TAG], request=s.HrpEntryInput, responses={200: s.HrpRevisionSerializer, **_ERR}
    )
    def patch(self, request, pk):
        data = dict(_valid(s.HrpEntryInput, request.data))
        version = data.pop("expected_version", None)
        entry = services.update_entry(request.user, pk, data, expected_version=version)
        return _detail(request, _fresh(request, entry.revision_id))


class EntryRemoveView(APIView):
    permission_classes = [access.IsSubmitter]

    @extend_schema(
        tags=[TAG], request=s.HrpVersionInput, responses={200: s.HrpRevisionSerializer, **_ERR}
    )
    def post(self, request, pk):
        data = _valid(s.HrpVersionInput, request.data)
        entry = services.remove_entry(
            request.user, pk, expected_version=data.get("expected_version")
        )
        return _detail(request, _fresh(request, entry.revision_id))


class EvidenceCreateView(APIView):
    permission_classes = [access.IsSubmitter]
    parser_classes = [MultiPartParser]

    @extend_schema(
        tags=[TAG],
        request={"multipart/form-data": s.HrpEvidenceUploadInput},
        responses={201: s.HrpRevisionSerializer, **_ERR},
    )
    def post(self, request, pk):
        data = _valid(s.HrpEvidenceUploadInput, request.data)
        services.add_evidence(
            request.user, pk, data["file"], kind=data.get("kind", ""), entry_id=data.get("entry")
        )
        return Response(
            s.HrpRevisionSerializer(revision_dict(_fresh(request, pk), request.user)).data,
            status=http.HTTP_201_CREATED,
        )


class EvidenceRemoveView(APIView):
    permission_classes = [access.IsSubmitter]

    @extend_schema(
        tags=[TAG], request=s.HrpVersionInput, responses={200: s.HrpRevisionSerializer, **_ERR}
    )
    def post(self, request, pk):
        data = _valid(s.HrpVersionInput, request.data)
        evidence = services.remove_evidence(
            request.user, pk, expected_version=data.get("expected_version")
        )
        return _detail(request, _fresh(request, evidence.revision_id))


class EvidenceDownloadView(APIView):
    permission_classes = [access.IsSubmitterOrReader]

    @extend_schema(
        tags=[TAG],
        parameters=[OpenApiParameter("pk", int, OpenApiParameter.PATH)],
        responses={
            (200, "application/octet-stream"): bytes,
            403: ErrorSerializer,
            404: ErrorSerializer,
        },
    )
    def get(self, request, pk):
        evidence = services.get_evidence_for_download(request.user, pk)
        response = FileResponse(
            evidence.file.open("rb"),
            as_attachment=True,
            filename=evidence.original_filename,
            content_type="application/octet-stream",
        )
        response["X-Content-Type-Options"] = "nosniff"
        return response


class SubmitView(APIView):
    permission_classes = [access.IsSubmitter]

    @extend_schema(
        tags=[TAG], request=s.HrpVersionInput, responses={200: s.HrpRevisionSerializer, **_ERR}
    )
    def post(self, request, pk):
        data = _valid(s.HrpVersionInput, request.data)
        services.submit(request.user, pk, expected_version=data.get("expected_version"))
        return _detail(request, _fresh(request, pk))


class WithdrawView(APIView):
    permission_classes = [access.IsSubmitter]

    @extend_schema(
        tags=[TAG], request=s.HrpWithdrawInput, responses={200: s.HrpRevisionSerializer, **_ERR}
    )
    def post(self, request, pk):
        data = _valid(s.HrpWithdrawInput, request.data)
        services.withdraw(request.user, pk, reason=data.get("reason", ""))
        return _detail(request, _fresh(request, pk))


class DecideView(APIView):
    permission_classes = [access.IsVerifier]

    @extend_schema(
        tags=[TAG],
        request=s.HrpDecisionInput,
        responses={200: s.HrpDecisionResultSerializer, **_ERR},
    )
    def post(self, request, pk):
        data = _valid(s.HrpDecisionInput, request.data)
        result = services.decide(request.user, pk, data["decision"], data.get("reason", ""))
        recalculation = result["recalculation"]
        return Response(
            s.HrpDecisionResultSerializer(
                {
                    "revision": revision_dict(_fresh(request, pk), request.user),
                    "recalculation_state": recalculation["state"],
                    "recalculation_message": recalculation.get("message", ""),
                }
            ).data
        )


class QueueView(APIView):
    permission_classes = [access.IsReaderOfAll]

    @extend_schema(
        tags=[TAG],
        parameters=[
            OpenApiParameter("state", str, description="pending (default), decided or all")
        ],
        responses={200: s.HrpQueueRowSerializer(many=True), **_ERR},
    )
    def get(self, request):
        state = request.query_params.get("state", "pending")
        rows = []
        for r in services.queue(request.user, state)[:500]:
            rows.append(
                {
                    "id": r.pk,
                    "employee_name": r.month.employee.full_name,
                    "year": r.month.year,
                    "month": r.month.month,
                    "revision_no": r.revision_no,
                    "state": r.state,
                    "is_correction": r.corrects_id is not None,
                    "submitted_at": r.submitted_at,
                    "submitted_by": (
                        r.submitted_by.get_full_name() or r.submitted_by.get_username()
                    )
                    if r.submitted_by
                    else "",
                    "totals": services.totals(r),
                }
            )
        return Response(s.HrpQueueRowSerializer(rows, many=True).data)
