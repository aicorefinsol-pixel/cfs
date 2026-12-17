"""Product Master API. Reachable only while PORTFOLIO_BASELINE_ENABLED is on (404 otherwise, even
for anonymous callers - the flag is checked first). Every management endpoint independently
enforces access.can_manage_products on the server: an Admin who is not a Boss holder. A Boss
receives 403 although it inherits every Admin permission. The access endpoint reports the same
answer for the signed-in user; no endpoint trusts what the frontend decided."""

from collections.abc import Mapping

from django.db.models import Q
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status as http
from rest_framework.exceptions import NotFound
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.errors import FieldValidationError
from apps.core.pagination import StandardPagination
from apps.core.serializers import ErrorSerializer

from .. import access, flags, services
from ..models import InvestmentProduct
from . import serializers as s

TAG = "portfolio products"
_ERR = {400: ErrorSerializer, 403: ErrorSerializer, 404: ErrorSerializer, 409: ErrorSerializer}
IDENTITY_MESSAGE = "These fields cannot be changed after creation: {names}."


class PortfolioBaselineEnabled(BasePermission):
    """Checked first: with the baseline flag off these endpoints do not exist."""

    def has_permission(self, request, view):
        if not flags.baseline_enabled():
            raise NotFound()
        return True


class ProductManager(BasePermission):
    message = "You may not manage the Product Master."

    def has_permission(self, request, view):
        return access.can_manage_products(request.user)


BASE = [PortfolioBaselineEnabled, IsAuthenticated]
MANAGE = [PortfolioBaselineEnabled, IsAuthenticated, ProductManager]


class ProductAccessView(APIView):
    permission_classes = BASE

    @extend_schema(tags=[TAG], responses={200: s.ProductAccessSerializer, 404: ErrorSerializer})
    def get(self, request):
        return Response(
            s.ProductAccessSerializer({"can_manage": access.can_manage_products(request.user)}).data
        )


class ProductListCreateView(GenericAPIView):
    permission_classes = MANAGE
    pagination_class = StandardPagination
    serializer_class = s.ProductSerializer

    def get_queryset(self):
        qs = InvestmentProduct.objects.select_related("category", "created_by", "updated_by")
        params = self.request.query_params
        active = params.get("active")
        if active in ("1", "true"):
            qs = qs.filter(is_active=True)
        elif active in ("0", "false"):
            qs = qs.filter(is_active=False)
        if params.get("product_type"):
            qs = qs.filter(product_type=params["product_type"])
        term = (params.get("q") or "").strip()
        if term:
            qs = qs.filter(Q(code__icontains=term) | Q(name__icontains=term))
        return qs.order_by("code")

    @extend_schema(
        tags=[TAG],
        parameters=[
            OpenApiParameter("active", str),
            OpenApiParameter("product_type", str),
            OpenApiParameter("q", str),
        ],
        responses={200: s.ProductSerializer(many=True), **_ERR},
    )
    def get(self, request):
        page = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response(s.ProductSerializer(page, many=True).data)

    @extend_schema(
        tags=[TAG], request=s.ProductCreateSerializer, responses={201: s.ProductSerializer, **_ERR}
    )
    def post(self, request):
        data = s.ProductCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        values = dict(data.validated_data)
        values["category_id"] = values.pop("category")
        product = services.create_product(actor=request.user, **values)
        return Response(s.ProductSerializer(product).data, status=http.HTTP_201_CREATED)


class ProductDetailView(GenericAPIView):
    permission_classes = MANAGE
    serializer_class = s.ProductUpdateSerializer

    @extend_schema(tags=[TAG], responses={200: s.ProductSerializer, **_ERR})
    def get(self, request, pk):
        return Response(s.ProductSerializer(services.get_product(request.user, pk)).data)

    @extend_schema(
        tags=[TAG], request=s.ProductUpdateSerializer, responses={200: s.ProductSerializer, **_ERR}
    )
    def patch(self, request, pk):
        # A JSON list, string or null is not an object: refuse it before any field is read, with a
        # controlled 400 (never a 500), and change nothing.
        if not isinstance(request.data, Mapping):
            raise FieldValidationError(fields={"body": ["The request body must be a JSON object."]})
        refused = sorted(set(request.data) & set(services.IDENTITY_FIELDS))
        if refused:
            message = IDENTITY_MESSAGE.format(names=", ".join(refused))
            raise FieldValidationError(fields={name: [message] for name in refused})
        if "is_active" in request.data:
            raise FieldValidationError(
                fields={"is_active": ["Use the deactivate or reactivate operation."]}
            )
        data = self.get_serializer(data=request.data)
        data.is_valid(raise_exception=True)
        product = services.update_product(actor=request.user, product_id=pk, **data.validated_data)
        return Response(s.ProductSerializer(product).data)


class _ActionView(GenericAPIView):
    permission_classes = MANAGE
    serializer_class = s.ProductActionSerializer
    # Not named `action`: drf-spectacular (and DRF viewsets) read view.action as a method NAME.
    operation_kind = None

    @extend_schema(
        tags=[TAG], request=s.ProductActionSerializer, responses={200: s.ProductSerializer, **_ERR}
    )
    def post(self, request, pk):
        data = self.get_serializer(data=request.data)
        data.is_valid(raise_exception=True)
        product = self.operation_kind(actor=request.user, product_id=pk, **data.validated_data)
        return Response(s.ProductSerializer(product).data)


class ProductDeactivateView(_ActionView):
    permission_classes = MANAGE  # stated on the concrete view (R2), same as the base
    operation_kind = staticmethod(services.deactivate_product)


class ProductReactivateView(_ActionView):
    permission_classes = MANAGE  # stated on the concrete view (R2), same as the base
    operation_kind = staticmethod(services.reactivate_product)


class ProductHistoryView(GenericAPIView):
    permission_classes = MANAGE
    serializer_class = s.ProductEventSerializer
    pagination_class = None

    @extend_schema(tags=[TAG], responses={200: s.ProductEventSerializer(many=True), **_ERR})
    def get(self, request, pk):
        events = services.product_history(request.user, pk)
        return Response(s.ProductEventSerializer(events, many=True).data)
