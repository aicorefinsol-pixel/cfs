"""Insurance API. Every endpoint except `insurance/access/` requires the access conditions
(HasInsuranceAccess) and works ONLY on records assigned to the caller (apps.insurance.scope): the
view helpers below take their querysets from there, so an id outside the caller's scope answers the
same 404 as an id that does not exist. Services re-check access and scope again.

After a successful change the response is built WITHOUT the scope filter (the service has already
proved the caller could act on the record), so a hand-over to another employee never turns the
answer into a 404.
"""

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response

from apps.clients.confidentiality import AggregateAccess
from apps.core.errors import FieldValidationError
from apps.core.pagination import StandardPagination
from apps.core.serializers import ErrorSerializer

from .. import business_link, conversion_services, premium_installments, scope, selectors, services
from ..access import check_access, has_insurance_access, is_insurance_manager
from ..errors import InsuranceAccessDenied, ProspectNotFound
from ..models import InsuranceContact, InsuranceFollowUp, Prospect
from . import serializers as s

_ERR = {
    400: ErrorSerializer,
    401: ErrorSerializer,
    403: ErrorSerializer,
    404: ErrorSerializer,
    409: ErrorSerializer,
}
_TAG = ["insurance"]


class HasInsuranceAccess(BasePermission):
    """Require authentication and all four Insurance access conditions."""

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and has_insurance_access(user))


def _reject_unknown_keys(request, serializer) -> None:
    """Reject fields the serializer does not know instead of silently ignoring them."""
    if not isinstance(request.data, dict):
        return

    unknown = sorted(key for key in request.data if key not in serializer.fields)
    if unknown:
        raise FieldValidationError(fields={key: ["This field cannot be set."] for key in unknown})


def _get(request, pk, *, scoped=True):
    """Return an accessible prospect or raise the standard 404 error. scoped=False only AFTER a
    service call that already checked the caller's scope."""
    qs = selectors.prospects(request.user)
    if not scoped:
        qs = Prospect.objects.select_related(
            "insurance_type",
            "source_category",
            "responsible_employee",
            "source_employee",
            "conversion",
            "created_by",
            "updated_by",
        )
    prospect = qs.filter(pk=pk).first()
    if prospect is None:
        raise ProspectNotFound()
    return prospect


class InsuranceAccessView(GenericAPIView):
    """Report the signed-in user's Insurance access conditions."""

    permission_classes = [IsAuthenticated]
    serializer_class = s.AccessSerializer

    @extend_schema(
        tags=_TAG,
        responses={200: s.AccessSerializer, 401: ErrorSerializer},
    )
    def get(self, request):
        from ..renewal_services import is_renewal_manager

        return Response(
            {
                **check_access(request.user).as_dict(),
                "renewal_manager": is_renewal_manager(request.user),
            }
        )


class InsuranceOptionListView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.OptionListsSerializer

    @extend_schema(
        tags=_TAG,
        responses={200: s.OptionListsSerializer, **_ERR},
    )
    def get(self, request):
        return Response(self.get_serializer(selectors.option_lists()).data)


class ResponsibleOptionListView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsuranceEmployeeRefSerializer
    pagination_class = None

    @extend_schema(
        tags=_TAG,
        responses={
            200: s.InsuranceEmployeeRefSerializer(many=True),
            **_ERR,
        },
    )
    def get(self, request):
        rows = selectors.responsible_candidates(request.user)
        return Response(self.get_serializer(rows, many=True).data)


class ProspectListCreateView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.ProspectListSerializer
    pagination_class = StandardPagination

    @extend_schema(
        tags=_TAG,
        parameters=[
            OpenApiParameter(
                "q",
                str,
                description="Name contains, or serial (IP-000012)",
            ),
            OpenApiParameter("status", str),
            OpenApiParameter("insurance_type", int),
            OpenApiParameter(
                "responsible",
                str,
                description='Employee id, or "none"',
            ),
            OpenApiParameter("page", int),
            OpenApiParameter("page_size", int),
        ],
        responses={200: s.ProspectListSerializer(many=True), **_ERR},
    )
    def get(self, request):
        qs = selectors.filter_prospects(
            selectors.prospects(request.user),
            request.query_params,
        )
        page = self.paginate_queryset(qs)
        return self.get_paginated_response(self.get_serializer(page, many=True).data)

    @extend_schema(
        tags=_TAG,
        request=s.ProspectCreateSerializer,
        responses={201: s.ProspectDetailSerializer, **_ERR},
    )
    def post(self, request):
        serializer = s.ProspectCreateSerializer(data=request.data)
        _reject_unknown_keys(request, serializer)
        serializer.is_valid(raise_exception=True)

        prospect = services.create_prospect(
            actor=request.user,
            data=dict(serializer.validated_data),
        )
        out = s.ProspectDetailSerializer(_get(request, prospect.pk, scoped=False))
        return Response(out.data, status=status.HTTP_201_CREATED)


class ProspectDetailView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.ProspectDetailSerializer

    @extend_schema(
        tags=_TAG,
        responses={200: s.ProspectDetailSerializer, **_ERR},
    )
    def get(self, request, pk):
        return Response(self.get_serializer(_get(request, pk)).data)

    @extend_schema(
        tags=_TAG,
        request=s.ProspectUpdateSerializer,
        responses={200: s.ProspectDetailSerializer, **_ERR},
    )
    def patch(self, request, pk):
        _get(request, pk)  # Check access before revealing validation details.

        serializer = s.ProspectUpdateSerializer(data=request.data)
        _reject_unknown_keys(request, serializer)
        serializer.is_valid(raise_exception=True)

        data = dict(serializer.validated_data)
        version = data.pop("version")

        services.update_prospect(
            actor=request.user,
            prospect_id=pk,
            version=version,
            data=data,
        )

        return Response(self.get_serializer(_get(request, pk, scoped=False)).data)


class ProspectConvertView(GenericAPIView):
    """Convert a prospect into an Insurance Client once the policy is ISSUED (Dec 2026)."""

    permission_classes = [HasInsuranceAccess]
    serializer_class = s.ProspectConversionSerializer

    @extend_schema(
        tags=_TAG,
        request=s.ProspectConvertSerializer,
        responses={201: s.ProspectConversionSerializer, **_ERR},
        summary="Convert to Client: the purchase is confirmed and the policy is issued",
    )
    def post(self, request, pk):
        _get(request, pk)  # scope first: an id outside the caller's scope is a 404
        serializer = s.ProspectConvertSerializer(data=request.data)
        _reject_unknown_keys(request, serializer)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        version = data.pop("version")
        conversion = conversion_services.convert_prospect(
            actor=request.user, prospect_id=pk, version=version, data=data
        )
        return Response(
            s.ProspectConversionSerializer(conversion).data, status=status.HTTP_201_CREATED
        )


class ProspectHistoryView(GenericAPIView):
    """Append-only history: creation, detail edits and status changes."""

    permission_classes = [HasInsuranceAccess]
    serializer_class = s.ProspectEventSerializer
    pagination_class = None

    @extend_schema(
        tags=_TAG,
        responses={200: s.ProspectEventSerializer(many=True), **_ERR},
    )
    def get(self, request, pk):
        _get(request, pk)
        rows = selectors.history(request.user, pk)
        return Response(self.get_serializer(rows, many=True).data)


class InsuranceContactListCreateView(GenericAPIView):
    """List existing contacts or append a new contact log."""

    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsuranceContactCreateSerializer
    pagination_class = None

    @extend_schema(
        tags=_TAG,
        responses={
            200: s.InsuranceContactSerializer(many=True),
            **_ERR,
        },
    )
    def get(self, request, pk):
        _get(request, pk)

        rows = (
            scope.prospect_contacts(request.user)
            .filter(prospect_id=pk)
            .select_related("logged_by")
            .order_by("-contacted_at", "-id")
        )

        return Response(s.InsuranceContactSerializer(rows, many=True).data)

    @extend_schema(
        tags=_TAG,
        request=s.InsuranceContactCreateSerializer,
        responses={201: s.InsuranceContactSerializer, **_ERR},
    )
    def post(self, request, pk):
        _get(request, pk)

        serializer = s.InsuranceContactCreateSerializer(data=request.data)
        _reject_unknown_keys(request, serializer)
        serializer.is_valid(raise_exception=True)

        contact = services.create_insurance_contact(
            actor=request.user,
            prospect_id=pk,
            data=dict(serializer.validated_data),
        )

        contact = InsuranceContact.objects.select_related("logged_by").get(pk=contact.pk)

        return Response(
            s.InsuranceContactSerializer(contact).data,
            status=status.HTTP_201_CREATED,
        )


class InsuranceFollowUpListCreateView(GenericAPIView):
    """List follow-ups and create a new follow-up."""

    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsuranceFollowUpCreateSerializer
    pagination_class = StandardPagination

    @extend_schema(
        tags=_TAG,
        parameters=[
            OpenApiParameter(
                "queue",
                str,
                description=("Filter: overdue, today, upcoming, completed, cancelled or all"),
            ),
            OpenApiParameter("prospect", int),
            OpenApiParameter("page", int),
            OpenApiParameter("page_size", int),
        ],
        responses={200: s.InsuranceFollowUpSerializer(many=True), **_ERR},
    )
    def get(self, request):
        queue = request.query_params.get("queue", "all").lower()
        prospect_id = request.query_params.get("prospect")

        allowed_queues = {
            "overdue",
            "today",
            "upcoming",
            "completed",
            "cancelled",
            "all",
        }
        if queue not in allowed_queues:
            raise FieldValidationError(fields={"queue": ["Invalid queue filter."]})

        qs = selectors.followups(request.user, queue=queue)

        if prospect_id is not None:
            try:
                prospect_id = int(prospect_id)
                if prospect_id < 1:
                    raise ValueError
            except (TypeError, ValueError):
                raise FieldValidationError(
                    fields={"prospect": ["Enter a valid prospect ID."]}
                ) from None

            _get(request, prospect_id)
            qs = qs.filter(prospect_id=prospect_id)

        page = self.paginate_queryset(qs)
        return self.get_paginated_response(s.InsuranceFollowUpSerializer(page, many=True).data)

    @extend_schema(
        tags=_TAG,
        request=s.InsuranceFollowUpCreateSerializer,
        responses={201: s.InsuranceFollowUpSerializer, **_ERR},
    )
    def post(self, request):
        serializer = s.InsuranceFollowUpCreateSerializer(data=request.data)
        _reject_unknown_keys(request, serializer)
        serializer.is_valid(raise_exception=True)

        followup = services.create_insurance_followup(
            actor=request.user,
            prospect_id=serializer.validated_data["prospect_id"],
            scheduled_at=serializer.validated_data["scheduled_at"],
        )

        followup = InsuranceFollowUp.objects.select_related(
            "prospect",
            "assigned_employee",
            "created_by",
        ).get(pk=followup.pk)

        return Response(
            s.InsuranceFollowUpSerializer(followup).data,
            status=status.HTTP_201_CREATED,
        )


class InsuranceFollowUpCompleteView(GenericAPIView):
    """Complete a pending follow-up and record the contact."""

    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsuranceFollowUpCompleteSerializer

    @extend_schema(
        tags=_TAG,
        request=s.InsuranceFollowUpCompleteSerializer,
        responses={200: s.InsuranceFollowUpSerializer, **_ERR},
    )
    def post(self, request, pk):
        serializer = s.InsuranceFollowUpCompleteSerializer(data=request.data)
        _reject_unknown_keys(request, serializer)
        serializer.is_valid(raise_exception=True)

        followup = services.complete_insurance_followup(
            actor=request.user,
            followup_id=pk,
            contact_data=dict(serializer.validated_data),
        )

        followup = InsuranceFollowUp.objects.select_related(
            "prospect",
            "assigned_employee",
            "created_by",
        ).get(pk=followup.pk)

        return Response(s.InsuranceFollowUpSerializer(followup).data)


class InsuranceFollowUpCancelView(GenericAPIView):
    """Cancel a pending follow-up."""

    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsuranceFollowUpSerializer

    @extend_schema(
        tags=_TAG,
        responses={200: s.InsuranceFollowUpSerializer, **_ERR},
    )
    def post(self, request, pk):
        if request.data:
            raise FieldValidationError(
                fields={"body": ["This endpoint does not accept a request body."]}
            )

        followup = services.cancel_insurance_followup(
            actor=request.user,
            followup_id=pk,
        )

        followup = InsuranceFollowUp.objects.select_related(
            "prospect",
            "assigned_employee",
            "created_by",
        ).get(pk=followup.pk)

        return Response(s.InsuranceFollowUpSerializer(followup).data)


# --- Insurance Client Master, insurers, policies (2 Nov 2026) ----------------------------------
# Separate from apps.clients. Every view: HasInsuranceAccess; the services re-check access.

from django.db.models import Count, Exists, OuterRef, Q, Subquery  # noqa: E402
from django.utils import timezone  # noqa: E402

from .. import client_policy_services as cps  # noqa: E402
from ..errors import (  # noqa: E402
    InsuranceBusinessReceiptNotFound,
    InsuranceClientNotFound,
    InsuranceCompanyNotFound,
    InsurancePolicyNotFound,
)
from ..models import (  # noqa: E402
    InsuranceBusinessReceipt,
    InsuranceClient,
    InsuranceCompany,
    InsurancePolicy,
)


def _bool_param(params, name):
    raw = (params.get(name) or "").strip().lower()
    if not raw:
        return None
    if raw not in ("true", "false"):
        raise FieldValidationError(fields={name: ["Use true or false."]})
    return raw == "true"


def _int_param(params, name):
    raw = (params.get(name) or "").strip()
    if not raw:
        return None
    if not raw.isdigit():
        raise FieldValidationError(fields={name: ["Must be a whole number."]})
    return int(raw)


def _clients(user, *, scoped=True):
    # Requirement 4: the RM of the client's first business received (attribution). Only receipts
    # the caller may see are used: clients they own and, for an Insurance Manager, the unassigned
    # queue (the RM who brought the business is needed to triage it). Counts include only visible
    # policies.
    visible_receipts = business_link.valid_receipts().filter(
        Q(client__in=scope.owned_clients(user).values("pk"))
        | Q(client__in=scope.unassigned_clients(user).values("pk"))
    )
    first = visible_receipts.filter(client_id=OuterRef("pk")).order_by("received_on", "id")
    qs = InsuranceClient.objects.all()
    if scoped:
        qs = qs.filter(pk__in=scope.clients(user).values("pk"))
    return qs.select_related(
        "responsible_employee", "source_prospect", "created_by", "updated_by"
    ).annotate(
        active_policy_count=Count(
            "policies",
            filter=Q(
                policies__status=InsurancePolicy.Status.ACTIVE,
                policies__pk__in=scope.policies(user).values("pk"),
            ),
        ),
        first_rm_id=Subquery(first.values("referring_rm_id")[:1]),
        first_rm_name=Subquery(first.values("referring_rm__full_name")[:1]),
        first_rm_active=Subquery(first.values("referring_rm__is_active")[:1]),
        first_received_on=Subquery(first.values("received_on")[:1]),
    )


def _client(user, pk, *, scoped=True):
    client = _clients(user, scoped=scoped).filter(pk=pk).first()
    if client is None:
        raise InsuranceClientNotFound()
    return client


def _policies(user, *, scoped=True):
    # Company comes from the policy's own FK (no copied name); renewal outcome is annotated.
    base = scope.policies(user) if scoped else InsurancePolicy.objects.all()
    return cps.with_renewal_decision(
        base.select_related(
            "client", "company", "insurance_type", "responsible_employee", "current_term"
        )
    )


def _policy(user, pk, *, detail=False, scoped=True):
    qs = _policies(user, scoped=scoped)
    if detail:
        qs = qs.prefetch_related("terms")
    policy = qs.filter(pk=pk).first()
    if policy is None:
        raise InsurancePolicyNotFound()
    return policy


def _company(pk):
    company = InsuranceCompany.objects.filter(pk=pk).first()
    if company is None:
        raise InsuranceCompanyNotFound()
    return company


class InsuranceCompanyListCreateView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsuranceCompanySerializer
    pagination_class = None

    @extend_schema(
        tags=_TAG,
        parameters=[OpenApiParameter("active", str, description="true or false")],
        responses={200: s.InsuranceCompanySerializer(many=True), **_ERR},
    )
    def get(self, request):
        qs = InsuranceCompany.objects.order_by("name", "id")
        active = _bool_param(request.query_params, "active")
        if active is not None:
            qs = qs.filter(is_active=active)
        return Response(self.get_serializer(qs, many=True).data)

    @extend_schema(
        tags=_TAG,
        request=s.InsuranceCompanyCreateSerializer,
        responses={201: s.InsuranceCompanySerializer, **_ERR},
    )
    def post(self, request):
        serializer = s.InsuranceCompanyCreateSerializer(data=request.data)
        _reject_unknown_keys(request, serializer)
        serializer.is_valid(raise_exception=True)
        company = cps.create_company(actor=request.user, data=dict(serializer.validated_data))
        return Response(self.get_serializer(company).data, status=status.HTTP_201_CREATED)


class InsuranceCompanyDetailView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsuranceCompanySerializer

    @extend_schema(tags=_TAG, responses={200: s.InsuranceCompanySerializer, **_ERR})
    def get(self, request, pk):
        return Response(self.get_serializer(_company(pk)).data)

    @extend_schema(
        tags=_TAG,
        request=s.InsuranceCompanyUpdateSerializer,
        responses={200: s.InsuranceCompanySerializer, **_ERR},
    )
    def patch(self, request, pk):
        _company(pk)
        serializer = s.InsuranceCompanyUpdateSerializer(data=request.data)
        _reject_unknown_keys(request, serializer)
        serializer.is_valid(raise_exception=True)
        company = cps.update_company(
            actor=request.user, company_id=pk, data=dict(serializer.validated_data)
        )
        return Response(self.get_serializer(company).data)


class InsuranceClientListCreateView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsuranceClientSerializer
    pagination_class = StandardPagination

    @extend_schema(
        tags=_TAG,
        parameters=[
            OpenApiParameter("q", str, description="Name contains, or mobile number"),
            OpenApiParameter("active", str, description="true or false"),
            OpenApiParameter("responsible", str, description='Employee id, or "none"'),
            OpenApiParameter(
                "business_rm", int, description="Clients with business received from this RM"
            ),
            OpenApiParameter("page", int),
            OpenApiParameter("page_size", int),
        ],
        responses={200: s.InsuranceClientSerializer(many=True), **_ERR},
    )
    def get(self, request):
        params = request.query_params
        qs = _clients(request.user)
        if q := (params.get("q") or "").strip()[:100]:
            condition = Q(name__icontains=q)
            digits = "".join(ch for ch in q if ch.isdigit())
            if len(digits) >= 4:
                condition |= Q(mobile_key__contains=digits)
            qs = qs.filter(condition)
        active = _bool_param(params, "active")
        if active is not None:
            qs = qs.filter(is_active=active)
        responsible = (params.get("responsible") or "").strip()
        if responsible.lower() == "none":
            qs = qs.filter(responsible_employee__isnull=True)
        elif (employee_id := _int_param(params, "responsible")) is not None:
            qs = qs.filter(responsible_employee_id=employee_id)
        if (rm_id := _int_param(params, "business_rm")) is not None:
            qs = qs.filter(
                Exists(
                    scope.receipts(request.user).filter(
                        client_id=OuterRef("pk"), referring_rm_id=rm_id
                    )
                )
            )
        page = self.paginate_queryset(qs.order_by("name", "id"))
        return self.get_paginated_response(self.get_serializer(page, many=True).data)

    @extend_schema(
        tags=_TAG,
        request=s.InsuranceClientCreateSerializer,
        responses={201: s.InsuranceClientSerializer, **_ERR},
    )
    def post(self, request):
        serializer = s.InsuranceClientCreateSerializer(data=request.data)
        _reject_unknown_keys(request, serializer)
        serializer.is_valid(raise_exception=True)
        client = cps.create_client(actor=request.user, data=dict(serializer.validated_data))
        return Response(
            self.get_serializer(_client(request.user, client.pk, scoped=False)).data,
            status=status.HTTP_201_CREATED,
        )


class InsuranceClientDetailView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsuranceClientDetailSerializer

    @extend_schema(tags=_TAG, responses={200: s.InsuranceClientDetailSerializer, **_ERR})
    def get(self, request, pk):
        return Response(self.get_serializer(_client(request.user, pk)).data)

    @extend_schema(
        tags=_TAG,
        request=s.InsuranceClientUpdateSerializer,
        responses={200: s.InsuranceClientDetailSerializer, **_ERR},
    )
    def patch(self, request, pk):
        _client(request.user, pk)
        serializer = s.InsuranceClientUpdateSerializer(data=request.data)
        _reject_unknown_keys(request, serializer)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        version = data.pop("version")
        cps.update_client(actor=request.user, client_id=pk, version=version, data=data)
        return Response(self.get_serializer(_client(request.user, pk, scoped=False)).data)


class InsuranceClientHistoryView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsuranceHistorySerializer
    pagination_class = None

    @extend_schema(tags=_TAG, responses={200: s.InsuranceHistorySerializer(many=True), **_ERR})
    def get(self, request, pk):
        _client(request.user, pk)
        rows = (
            scope.client_events(request.user)
            .filter(client_id=pk)
            .select_related("actor")
            .order_by("id")
        )
        return Response(self.get_serializer(rows, many=True).data)


class InsuranceClientActiveView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsuranceClientSerializer

    @extend_schema(
        tags=_TAG,
        request=s.InsuranceClientActiveSerializer,
        responses={200: s.InsuranceClientSerializer, **_ERR},
    )
    def post(self, request, pk):
        _client(request.user, pk)
        serializer = s.InsuranceClientActiveSerializer(data=request.data)
        _reject_unknown_keys(request, serializer)
        serializer.is_valid(raise_exception=True)
        cps.set_client_active(
            actor=request.user,
            client_id=pk,
            version=serializer.validated_data["version"],
            active=serializer.validated_data["active"],
        )
        return Response(self.get_serializer(_client(request.user, pk, scoped=False)).data)


class InsuranceClientLinkProspectView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsuranceClientSerializer

    @extend_schema(
        tags=_TAG,
        request=s.InsuranceClientLinkSerializer,
        responses={200: s.InsuranceClientSerializer, **_ERR},
    )
    def post(self, request, pk):
        _client(request.user, pk)
        serializer = s.InsuranceClientLinkSerializer(data=request.data)
        _reject_unknown_keys(request, serializer)
        serializer.is_valid(raise_exception=True)
        cps.link_prospect(
            actor=request.user,
            client_id=pk,
            version=serializer.validated_data["version"],
            prospect_id=serializer.validated_data["prospect"],
        )
        return Response(self.get_serializer(_client(request.user, pk, scoped=False)).data)


class InsuranceClientUnlinkProspectView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsuranceClientSerializer

    @extend_schema(
        tags=_TAG,
        request=s.InsuranceVersionSerializer,
        responses={200: s.InsuranceClientSerializer, **_ERR},
    )
    def post(self, request, pk):
        _client(request.user, pk)
        serializer = s.InsuranceVersionSerializer(data=request.data)
        _reject_unknown_keys(request, serializer)
        serializer.is_valid(raise_exception=True)
        cps.unlink_prospect(
            actor=request.user, client_id=pk, version=serializer.validated_data["version"]
        )
        return Response(self.get_serializer(_client(request.user, pk, scoped=False)).data)


class InsurancePolicyRenewalDateView(GenericAPIView):
    """Record or correct the Renewal Date of the policy's current term."""

    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsurancePolicyDetailSerializer

    @extend_schema(
        tags=_TAG,
        request=s.PolicyRenewalDateSerializer,
        responses={200: s.InsurancePolicyDetailSerializer, **_ERR},
        summary="Set the renewal date (a separate anchor; start and expiry are not changed)",
    )
    def post(self, request, pk):
        _policy(request.user, pk)
        serializer = s.PolicyRenewalDateSerializer(data=request.data)
        _reject_unknown_keys(request, serializer)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        cps.set_renewal_date(
            actor=request.user,
            policy_id=pk,
            version=data["version"],
            renewal_date=data["renewal_date"],
            reason=data.get("reason", ""),
        )
        return Response(
            self.get_serializer(_policy(request.user, pk, detail=True, scoped=False)).data
        )


class RenewalDateGapListView(GenericAPIView):
    """Policies whose current term has NO renewal date (the scheduler uses the expiry date for
    them): listed so they can be completed, never guessed."""

    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsurancePolicySerializer
    pagination_class = StandardPagination

    @extend_schema(tags=_TAG, responses={200: s.InsurancePolicySerializer(many=True), **_ERR})
    def get(self, request):
        qs = _policies(request.user).filter(
            status=InsurancePolicy.Status.ACTIVE,
            current_term__isnull=False,
            current_term__renewal_date__isnull=True,
        )
        page = self.paginate_queryset(qs.order_by("current_term__expiry_date", "id"))
        return self.get_paginated_response(self.get_serializer(page, many=True).data)


class InsurancePolicyListCreateView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsurancePolicySerializer
    pagination_class = StandardPagination

    @extend_schema(
        tags=_TAG,
        parameters=[
            OpenApiParameter("client", int),
            OpenApiParameter("company", int),
            OpenApiParameter("insurance_type", int),
            OpenApiParameter("status", str, description="ACTIVE, LAPSED or CANCELLED"),
            OpenApiParameter("bucket", str, description=", ".join(cps.BUCKETS)),
            OpenApiParameter("renewal", str, description=", ".join(cps.RENEWAL_FILTERS)),
            OpenApiParameter("month", str, description="YYYY-MM, with renewal=renewed"),
            OpenApiParameter("responsible", str, description='Employee id, or "none"'),
            OpenApiParameter(
                "q", str, description="Policy number, client name or insurance company"
            ),
            OpenApiParameter("page", int),
            OpenApiParameter("page_size", int),
        ],
        responses={200: s.InsurancePolicySerializer(many=True), **_ERR},
    )
    def get(self, request):
        params = request.query_params
        qs = _policies(request.user)
        for name, field in (
            ("client", "client_id"),
            ("company", "company_id"),
            ("insurance_type", "insurance_type_id"),
        ):
            if (value := _int_param(params, name)) is not None:
                qs = qs.filter(**{field: value})
        if policy_status := (params.get("status") or "").strip():
            if policy_status not in InsurancePolicy.Status.values:
                raise FieldValidationError(fields={"status": ["Not a valid status."]})
            qs = qs.filter(status=policy_status)
        if bucket := (params.get("bucket") or "").strip():
            qs = qs.filter(cps.bucket_filter(bucket, timezone.localdate()))
        renewal = (params.get("renewal") or "").strip()
        if renewal == "pending":
            qs = qs.filter(cps.pending_filter())
        elif renewal == "declined":
            qs = qs.filter(cps.declined_filter())
        elif renewal == "renewed":
            start, end, _ = cps.parse_month(params.get("month"), timezone.localdate())
            qs = qs.filter(cps.renewed_filter(start, end))
        elif renewal:
            raise FieldValidationError(fields={"renewal": ["Use pending, declined or renewed."]})
        responsible = (params.get("responsible") or "").strip()
        if responsible.lower() == "none":
            qs = qs.filter(responsible_employee__isnull=True)
        elif (employee_id := _int_param(params, "responsible")) is not None:
            qs = qs.filter(responsible_employee_id=employee_id)
        if q := (params.get("q") or "").strip()[:100]:
            condition = Q(client__name__icontains=q) | Q(company__name__icontains=q)
            key = "".join(ch for ch in q if ch.isascii() and ch.isalnum()).upper()
            if key:
                condition |= Q(policy_number_key__contains=key)
            qs = qs.filter(condition)
        by_expiry = bucket or renewal in ("pending", "declined")
        order = ("current_term__renewal_due", "id") if by_expiry else ("-id",)
        page = self.paginate_queryset(qs.order_by(*order))
        return self.get_paginated_response(self.get_serializer(page, many=True).data)

    @extend_schema(
        tags=_TAG,
        request=s.InsurancePolicyCreateSerializer,
        responses={201: s.InsurancePolicyDetailSerializer, **_ERR},
    )
    def post(self, request):
        serializer = s.InsurancePolicyCreateSerializer(data=request.data)
        _reject_unknown_keys(request, serializer)
        serializer.is_valid(raise_exception=True)
        cps.require_renewal_date_for_new_recurring_policy(serializer.validated_data)
        policy = cps.create_policy(actor=request.user, data=dict(serializer.validated_data))
        return Response(
            s.InsurancePolicyDetailSerializer(
                _policy(request.user, policy.pk, detail=True, scoped=False)
            ).data,
            status=status.HTTP_201_CREATED,
        )


class InsurancePolicyDetailView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsurancePolicyDetailSerializer

    @extend_schema(tags=_TAG, responses={200: s.InsurancePolicyDetailSerializer, **_ERR})
    def get(self, request, pk):
        return Response(self.get_serializer(_policy(request.user, pk, detail=True)).data)

    @extend_schema(
        tags=_TAG,
        request=s.InsurancePolicyUpdateSerializer,
        responses={200: s.InsurancePolicyDetailSerializer, **_ERR},
    )
    def patch(self, request, pk):
        _policy(request.user, pk)
        serializer = s.InsurancePolicyUpdateSerializer(data=request.data)
        _reject_unknown_keys(request, serializer)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        version = data.pop("version")
        cps.update_policy(actor=request.user, policy_id=pk, version=version, data=data)
        return Response(
            self.get_serializer(_policy(request.user, pk, detail=True, scoped=False)).data
        )


class InsurancePolicyInstallmentsView(GenericAPIView):
    """The recurring premium schedule is separate from policy-expiry renewal cases."""

    permission_classes = [HasInsuranceAccess]
    serializer_class = s.PremiumInstallmentScheduleSerializer
    pagination_class = None

    @extend_schema(
        tags=_TAG,
        responses={200: s.PremiumInstallmentScheduleSerializer, **_ERR},
        summary="Current term premium instalment schedule",
    )
    def get(self, request, pk):
        term, rows = premium_installments.schedule_for_policy(request.user, pk)
        from decimal import Decimal

        pending = [row for row in rows if row.status == row.Status.PENDING]
        unverified = [row for row in rows if row.status == row.Status.UNVERIFIED]
        paid = [row for row in rows if row.status == row.Status.PAID]
        payload = {
            "term_id": term.pk if term else None,
            "premium_frequency": term.premium_frequency if term else None,
            "annual_premium": term.premium_amount if term else None,
            "total_installments": len(rows),
            "pending_count": len(pending),
            "unverified_count": len(unverified),
            "unverified_total": sum((row.amount_due for row in unverified), Decimal("0.00")),
            "paid_count": len(paid),
            "paid_total": sum((row.amount_due for row in paid), Decimal("0.00")),
            "due_total": sum((row.amount_due for row in pending), Decimal("0.00")),
            "installments": rows,
        }
        return Response(self.get_serializer(payload).data)


class PremiumInstallmentPaidView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.PremiumInstallmentSerializer

    @extend_schema(
        tags=_TAG,
        request=s.PremiumInstallmentPaymentSerializer,
        responses={200: s.PremiumInstallmentSerializer, **_ERR},
        summary="Record a premium instalment payment",
    )
    def post(self, request, pk):
        if not scope.policies(request.user).filter(
            current_term__premium_installments__pk=pk
        ).exists():
            raise InsurancePolicyNotFound()
        serializer = s.PremiumInstallmentPaymentSerializer(data=request.data)
        _reject_unknown_keys(request, serializer)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        row = premium_installments.mark_installment_paid(
            actor=request.user,
            installment_id=pk,
            version=data["version"],
            paid_on=data.get("paid_on"),
            payment_reference=data.get("payment_reference", ""),
            notes=data.get("notes", ""),
        )
        return Response(self.get_serializer(row).data)


class InsurancePolicyHistoryView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsuranceHistorySerializer
    pagination_class = None

    @extend_schema(tags=_TAG, responses={200: s.InsuranceHistorySerializer(many=True), **_ERR})
    def get(self, request, pk):
        _policy(request.user, pk)
        rows = (
            scope.policy_events(request.user)
            .filter(policy_id=pk)
            .select_related("actor")
            .order_by("id")
        )
        return Response(self.get_serializer(rows, many=True).data)


class InsurancePolicyRenewView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsurancePolicyDetailSerializer

    @extend_schema(
        tags=_TAG,
        request=s.InsurancePolicyRenewSerializer,
        responses={200: s.InsurancePolicyDetailSerializer, **_ERR},
    )
    def post(self, request, pk):
        _policy(request.user, pk)
        serializer = s.InsurancePolicyRenewSerializer(data=request.data)
        _reject_unknown_keys(request, serializer)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        version = data.pop("version")
        cps.renew_policy(actor=request.user, policy_id=pk, version=version, data=data)
        return Response(
            self.get_serializer(_policy(request.user, pk, detail=True, scoped=False)).data
        )


class _PolicyActionView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsurancePolicyDetailSerializer
    action_name = ""

    @extend_schema(
        tags=_TAG,
        request=s.InsuranceVersionSerializer,
        responses={200: s.InsurancePolicyDetailSerializer, **_ERR},
    )
    def post(self, request, pk):
        _policy(request.user, pk)
        serializer = s.InsuranceVersionSerializer(data=request.data)
        _reject_unknown_keys(request, serializer)
        serializer.is_valid(raise_exception=True)
        cps.policy_action(
            actor=request.user,
            policy_id=pk,
            version=serializer.validated_data["version"],
            action=self.action_name,
        )
        return Response(
            self.get_serializer(_policy(request.user, pk, detail=True, scoped=False)).data
        )


class InsurancePolicyLapseView(_PolicyActionView):
    permission_classes = [HasInsuranceAccess]  # R2: declared on every view
    action_name = "lapse"


class InsurancePolicyCancelView(_PolicyActionView):
    permission_classes = [HasInsuranceAccess]  # R2: declared on every view
    action_name = "cancel"


class InsurancePolicyReinstateView(_PolicyActionView):
    permission_classes = [HasInsuranceAccess]  # R2: declared on every view
    action_name = "reinstate"


class _RenewalDecisionView(GenericAPIView):
    """Decline (client refused renewal) or reopen. Reason mandatory; no term is created."""

    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsurancePolicyDetailSerializer
    decision = ""

    @extend_schema(
        tags=_TAG,
        request=s.InsuranceRenewalDecisionSerializer,
        responses={200: s.InsurancePolicyDetailSerializer, **_ERR},
    )
    def post(self, request, pk):
        _policy(request.user, pk)
        serializer = s.InsuranceRenewalDecisionSerializer(data=request.data)
        _reject_unknown_keys(request, serializer)
        serializer.is_valid(raise_exception=True)
        cps.record_renewal_decision(
            actor=request.user,
            policy_id=pk,
            version=serializer.validated_data["version"],
            decision=self.decision,
            reason=serializer.validated_data["reason"],
        )
        return Response(
            self.get_serializer(_policy(request.user, pk, detail=True, scoped=False)).data
        )


class InsurancePolicyDeclineRenewalView(_RenewalDecisionView):
    permission_classes = [HasInsuranceAccess]  # R2: declared on every view
    decision = "decline"


class InsurancePolicyReopenRenewalView(_RenewalDecisionView):
    permission_classes = [HasInsuranceAccess]  # R2: declared on every view
    decision = "reopen"


class InsuranceRenewalSummaryView(GenericAPIView):
    permission_classes = [HasInsuranceAccess, AggregateAccess]
    serializer_class = s.InsuranceRenewalSummarySerializer

    @extend_schema(
        tags=_TAG,
        parameters=[OpenApiParameter("month", str, description="YYYY-MM (default: current, IST)")],
        responses={200: s.InsuranceRenewalSummarySerializer, **_ERR},
    )
    def get(self, request):
        summary = cps.renewal_summary(actor=request.user, month=request.query_params.get("month"))
        return Response(self.get_serializer(summary).data)


# --- Business RM onboarding (Requirement 4, 3 Nov 2026) ---------------------------------------


def _receipts(user, *, scoped=True):
    base = scope.receipts(user) if scoped else InsuranceBusinessReceipt.objects.all()
    return base.select_related(
        "client",
        "referring_rm",
        "source_transaction__product_category",
        "source_transaction__verified_by",
        "crm_link__business_transaction__product_category",
        "crm_link__business_transaction__verified_by",
        "company",
        "insurance_type",
        "created_by",
        "updated_by",
    )


class InsuranceRmBusinessListView(GenericAPIView):
    """Business received from RMs (CRM business records, Insurance KPI bucket), read only."""

    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsuranceRmBusinessSerializer
    pagination_class = StandardPagination

    @extend_schema(
        tags=_TAG,
        parameters=[
            OpenApiParameter("q", str, description="Client, RM, reference or mobile digits"),
            OpenApiParameter("onboarded", str, description="true or false"),
            OpenApiParameter("page", int),
            OpenApiParameter("page_size", int),
        ],
        responses={200: s.InsuranceRmBusinessSerializer(many=True), **_ERR},
    )
    def get(self, request):
        qs = cps.rm_business_queue(
            actor=request.user,
            q=request.query_params.get("q"),
            onboarded=_bool_param(request.query_params, "onboarded"),
        )
        page = self.paginate_queryset(qs)
        return self.get_paginated_response(self.get_serializer(page, many=True).data)


class InsuranceBusinessReceiptCreateView(GenericAPIView):
    """Onboard business received from an RM into the Insurance Client Master. No policy."""

    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsuranceOnboardResultSerializer

    @extend_schema(
        tags=_TAG,
        request=s.InsuranceBusinessOnboardSerializer,
        responses={201: s.InsuranceOnboardResultSerializer, **_ERR},
    )
    def post(self, request):
        serializer = s.InsuranceBusinessOnboardSerializer(data=request.data)
        _reject_unknown_keys(request, serializer)
        nested = request.data.get("new_client") if isinstance(request.data, dict) else None
        if isinstance(nested, dict):
            allowed = serializer.fields["new_client"].fields
            unknown = sorted(k for k in nested if k not in allowed)
            if unknown:
                raise FieldValidationError(
                    fields={f"new_client.{k}": ["This field cannot be set."] for k in unknown}
                )
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        if data.get("new_client") is not None:
            data["new_client"] = dict(data["new_client"])
        receipt = cps.onboard_business(actor=request.user, data=data)
        body = {
            "receipt": _receipts(request.user, scoped=False).get(pk=receipt.pk),
            "client": _client(request.user, receipt.client_id, scoped=False),
        }
        return Response(self.get_serializer(body).data, status=status.HTTP_201_CREATED)


class InsuranceBusinessReceiptDetailView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsuranceBusinessReceiptSerializer

    def _get(self, pk, *, scoped=True):
        receipt = _receipts(self.request.user, scoped=scoped).filter(pk=pk).first()
        if receipt is None:
            raise InsuranceBusinessReceiptNotFound()
        return receipt

    @extend_schema(tags=_TAG, responses={200: s.InsuranceBusinessReceiptSerializer, **_ERR})
    def get(self, request, pk):
        return Response(self.get_serializer(self._get(pk)).data)

    @extend_schema(
        tags=_TAG,
        request=s.InsuranceBusinessCorrectionSerializer,
        responses={200: s.InsuranceBusinessReceiptSerializer, **_ERR},
    )
    def patch(self, request, pk):
        self._get(pk)
        serializer = s.InsuranceBusinessCorrectionSerializer(data=request.data)
        _reject_unknown_keys(request, serializer)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        version = data.pop("version")
        cps.correct_business_receipt(actor=request.user, receipt_id=pk, version=version, data=data)
        return Response(self.get_serializer(self._get(pk, scoped=False)).data)


class InsuranceClientBusinessReceiptsView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsuranceBusinessReceiptSerializer
    pagination_class = None

    @extend_schema(
        tags=_TAG, responses={200: s.InsuranceBusinessReceiptSerializer(many=True), **_ERR}
    )
    def get(self, request, pk):
        _client(request.user, pk)
        rows = _receipts(request.user).filter(client_id=pk).order_by("received_on", "id")
        return Response(self.get_serializer(rows, many=True).data)


# --- Insurance Client call log (4 Nov 2026, approved plan Part E) ------------------------------

from .. import client_call_services as ccs  # noqa: E402


class InsuranceClientCallListCreateView(GenericAPIView):
    """Call history of one Insurance Client, newest first; Add call log. Insurance access only."""

    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsuranceClientCallSerializer
    pagination_class = StandardPagination

    @extend_schema(
        tags=_TAG,
        parameters=[OpenApiParameter("page", int), OpenApiParameter("page_size", int)],
        responses={200: s.InsuranceClientCallSerializer(many=True), **_ERR},
    )
    def get(self, request, pk):
        rows = ccs.calls_for_client(actor=request.user, client_id=pk)
        page = self.paginate_queryset(rows)
        return self.get_paginated_response(self.get_serializer(page, many=True).data)

    @extend_schema(
        tags=_TAG,
        request=s.InsuranceClientCallCreateSerializer,
        responses={201: s.InsuranceClientCallSerializer, **_ERR},
    )
    def post(self, request, pk):
        serializer = s.InsuranceClientCallCreateSerializer(data=request.data)
        _reject_unknown_keys(request, serializer)
        serializer.is_valid(raise_exception=True)
        call = ccs.log_call(actor=request.user, client_id=pk, data=dict(serializer.validated_data))
        return Response(self.get_serializer(call).data, status=status.HTTP_201_CREATED)


class InsuranceClientCallDetailView(GenericAPIView):
    """Edit one call log entry (creator: own entries; Insurance Manager: any). No delete."""

    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsuranceClientCallSerializer

    @extend_schema(
        tags=_TAG,
        request=s.InsuranceClientCallUpdateSerializer,
        responses={200: s.InsuranceClientCallSerializer, **_ERR},
    )
    def patch(self, request, pk, call_id):
        serializer = s.InsuranceClientCallUpdateSerializer(data=request.data)
        _reject_unknown_keys(request, serializer)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        version = data.pop("version")
        call = ccs.edit_call(
            actor=request.user, client_id=pk, call_id=call_id, version=version, data=data
        )
        return Response(self.get_serializer(call).data)


# --- Combined Insurance Follow-ups view (4 Nov 2026, correction 2; read only) -------------------

from .. import followup_overview  # noqa: E402


class InsuranceFollowUpOverviewView(GenericAPIView):
    """Prospect, client call and renewal follow-ups in one list. Reads the original records only;
    completing or changing a follow-up stays with its own module and endpoints."""

    permission_classes = [HasInsuranceAccess]
    serializer_class = s.FollowUpOverviewRowSerializer
    pagination_class = StandardPagination

    @extend_schema(
        tags=_TAG,
        parameters=[
            OpenApiParameter(
                "source",
                str,
                description="all, prospect, client_call, renewal or lead (CFS Lead follow-ups)",
            ),
            OpenApiParameter(
                "status",
                str,
                description=("open (default), overdue, today, upcoming, done, cancelled or all"),
            ),
            OpenApiParameter("date_from", str, description="YYYY-MM-DD (due date, IST)"),
            OpenApiParameter("date_to", str, description="YYYY-MM-DD (due date, IST)"),
            OpenApiParameter("page", int),
            OpenApiParameter("page_size", int),
        ],
        responses={200: s.FollowUpOverviewRowSerializer(many=True), **_ERR},
    )
    def get(self, request):
        rows = followup_overview.combined_follow_ups(
            actor=request.user, params=request.query_params
        )
        page = self.paginate_queryset(rows)
        return self.get_paginated_response(page)


# --- Insurance Manager: unassigned-client queue and assignment (assigned-only model) -------------


class InsuranceUnassignedClientListView(GenericAPIView):
    """Clients nobody is responsible for. Insurance Managers only; everyone else gets 403.
    Read only."""

    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsuranceClientSerializer
    pagination_class = StandardPagination

    @extend_schema(
        tags=_TAG,
        parameters=[
            OpenApiParameter("q", str, description="Name contains, or mobile number"),
            OpenApiParameter("page", int),
            OpenApiParameter("page_size", int),
        ],
        responses={200: s.InsuranceClientSerializer(many=True), **_ERR},
    )
    def get(self, request):
        if not is_insurance_manager(request.user):
            raise InsuranceAccessDenied("Only an Insurance Manager can see this.")
        qs = _clients(request.user, scoped=False).filter(
            pk__in=scope.unassigned_clients(request.user).values("pk")
        )
        if q := (request.query_params.get("q") or "").strip()[:100]:
            condition = Q(name__icontains=q)
            digits = "".join(ch for ch in q if ch.isdigit())
            if len(digits) >= 4:
                condition |= Q(mobile_key__contains=digits)
            qs = qs.filter(condition)
        page = self.paginate_queryset(qs.order_by("name", "id"))
        return self.get_paginated_response(self.get_serializer(page, many=True).data)


class InsuranceClientAssignView(GenericAPIView):
    """Assign (or hand over) a client to an active Insurance-department employee. Insurance
    Managers only (403 for everyone else); works on the unassigned queue and on the manager's own
    clients. Audited; the client's unassigned policies and unowned open renewal cases follow."""

    permission_classes = [HasInsuranceAccess]
    serializer_class = s.InsuranceClientSerializer

    @extend_schema(
        tags=_TAG,
        request=s.InsuranceClientAssignSerializer,
        responses={200: s.InsuranceClientSerializer, **_ERR},
    )
    def post(self, request, pk):
        if not is_insurance_manager(request.user):
            raise InsuranceAccessDenied("Only an Insurance Manager can assign clients.")
        if not scope.clients_for_assignment(request.user).filter(pk=pk).exists():
            raise InsuranceClientNotFound()
        serializer = s.InsuranceClientAssignSerializer(data=request.data)
        _reject_unknown_keys(request, serializer)
        serializer.is_valid(raise_exception=True)
        cps.assign_client(
            actor=request.user,
            client_id=pk,
            version=serializer.validated_data["version"],
            employee_id=serializer.validated_data["responsible_employee"],
        )
        return Response(self.get_serializer(_client(request.user, pk, scoped=False)).data)
