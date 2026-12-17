"""P2 (27 Oct 2026): Admin -> Verification rules. Every endpoint needs
verification.manage_verification_rules (Admin); the services re-check it."""

from django.conf import settings
from django.db.models import Q
from drf_spectacular.utils import extend_schema
from rest_framework import status as http
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response

from apps.core.permissions import require_perm
from apps.core.serializers import ErrorSerializer
from apps.portfolio_changes import flags as portfolio_flags

from .. import rules, services
from ..models import VerificationCategory, VerificationRule, VerifierAssignment
from . import serializers as s

TAG = "verification rules"
MANAGERS = require_perm(services.MANAGE)
_ERR = {400: ErrorSerializer, 403: ErrorSerializer, 404: ErrorSerializer, 409: ErrorSerializer}
ROLE_NOTE = {
    # K1 (28 Oct 2026): no role records KYC by permission; Admin and Boss manage these rules only.
    "KYC": (
        "Only the department verifiers below record KYC. Admin and Boss manage these rules "
        "but do not record KYC themselves, and nobody records the KYC of their own client."
    ),
    "REDEMPTION": (
        "Operations members approve client redemptions and verify their executions. "
        "Where only one eligible member exists that person may act in several steps "
        "of the same request; every such use is recorded with a reason and a "
        "reference."
    ),
    "PORTFOLIO": (
        "Operations members verify portfolio baselines and product-change executions, and never "
        "their own work. Admin and Boss manage this rule but can never verify it. There is no "
        "single-person exception: with nobody eligible the item stays pending and is escalated."
    ),
}


def _name(user):
    if user is None:
        return None
    return (user.get_full_name() or user.email) if hasattr(user, "get_full_name") else user.email


def _rule_body(category: str) -> dict:
    from apps.org.models import Department

    rule, _ = VerificationRule.objects.get_or_create(category=category)
    codes = sorted(rules.protected_departments(category))
    names = dict(Department.objects.filter(code__in=codes).values_list("code", "name"))
    assignments = []
    for a in VerifierAssignment.objects.filter(category=category, is_active=True).select_related(
        "employee__department", "employee__user", "added_by"
    ):
        why = rules.ineligibility(a.employee, category)
        assignments.append(
            {
                "id": a.pk,
                "employee": a.employee_id,
                "name": a.employee.full_name,
                "department": a.employee.department.code if a.employee.department_id else None,
                "eligible": why is None,
                "ineligible_reason": why,
                "added_by": _name(a.added_by),
                "added_at": a.added_at,
                "added_reason": a.added_reason,
            }
        )
    return {
        "category": category,
        "label": VerificationCategory(category).label,
        "protected_departments": [{"code": c, "name": names.get(c, c)} for c in codes],
        "mode": rule.mode,
        "version": rule.version,
        "updated_by": _name(rule.updated_by),
        "updated_at": rule.updated_at,
        "last_reason": rule.last_reason,
        "current_verifiers": [
            {"employee": e.pk, "name": e.full_name, "department": e.department.code}
            for e in rules.current_verifiers(category)
        ],
        "assignments": assignments,
        "role_note": ROLE_NOTE.get(category, ""),
    }


def _categories() -> list[str]:
    """The categories the Admin screen offers. REDEMPTION (2 Nov 2026) is hidden - listed nowhere
    and 404 everywhere - until REDEMPTIONS_ENABLED is on, so a deployment that carries the
    category changes nothing for the Admin until the module is switched on. PORTFOLIO (Nov 2026)
    is hidden the same way until PORTFOLIO_BASELINE_ENABLED is exactly true."""
    enabled = getattr(settings, "REDEMPTIONS_ENABLED", False)
    portfolio = portfolio_flags.baseline_enabled()
    return [
        c
        for c in VerificationCategory.values
        if (enabled or c != VerificationCategory.REDEMPTION)
        and (portfolio or c != VerificationCategory.PORTFOLIO)
    ]


def _category(value: str) -> str:
    from rest_framework.exceptions import NotFound

    if value not in _categories():
        raise NotFound()
    return value


class VerificationRuleListView(GenericAPIView):
    permission_classes = [MANAGERS]
    serializer_class = s.VerificationRuleSerializer
    pagination_class = None

    @extend_schema(tags=[TAG], responses={200: s.VerificationRuleSerializer(many=True)})
    def get(self, request):
        return Response(
            s.VerificationRuleSerializer([_rule_body(c) for c in _categories()], many=True).data
        )


class VerificationRuleDetailView(GenericAPIView):
    permission_classes = [MANAGERS]
    serializer_class = s.VerificationRuleModeInputSerializer

    @extend_schema(tags=[TAG], responses={200: s.VerificationRuleSerializer, **_ERR})
    def get(self, request, category):
        return Response(s.VerificationRuleSerializer(_rule_body(_category(category))).data)

    @extend_schema(
        tags=[TAG],
        request=s.VerificationRuleModeInputSerializer,
        responses={200: s.VerificationRuleSerializer, **_ERR},
    )
    def patch(self, request, category):
        data = self.get_serializer(data=request.data)
        data.is_valid(raise_exception=True)
        services.set_mode(actor=request.user, category=_category(category), **data.validated_data)
        return Response(s.VerificationRuleSerializer(_rule_body(category)).data)


class VerificationCandidatesView(GenericAPIView):
    """Employees who may be assigned to the category (eligible members of its department)."""

    permission_classes = [MANAGERS]
    serializer_class = s.VerificationVerifierSerializer
    pagination_class = None

    @extend_schema(tags=[TAG], responses={200: s.VerificationVerifierSerializer(many=True), **_ERR})
    def get(self, request, category):
        assigned = set(
            VerifierAssignment.objects.filter(
                category=_category(category), is_active=True
            ).values_list("employee_id", flat=True)
        )
        rows = [
            {"employee": e.pk, "name": e.full_name, "department": e.department.code}
            for e in rules.eligible_employees(category)
            if e.pk not in assigned and e.user_id != request.user.pk
        ]
        return Response(s.VerificationVerifierSerializer(rows, many=True).data)


class VerificationAssignmentCreateView(GenericAPIView):
    permission_classes = [MANAGERS]
    serializer_class = s.VerificationAssignmentInputSerializer

    @extend_schema(
        tags=[TAG],
        request=s.VerificationAssignmentInputSerializer,
        responses={201: s.VerificationRuleSerializer, **_ERR},
    )
    def post(self, request, category):
        data = self.get_serializer(data=request.data)
        data.is_valid(raise_exception=True)
        services.add_assignment(
            actor=request.user,
            category=_category(category),
            employee_id=data.validated_data["employee"],
            reason=data.validated_data["reason"],
        )
        return Response(
            s.VerificationRuleSerializer(_rule_body(category)).data, status=http.HTTP_201_CREATED
        )


class VerificationAssignmentRemoveView(GenericAPIView):
    permission_classes = [MANAGERS]
    serializer_class = s.VerificationRemovalInputSerializer

    @extend_schema(
        tags=[TAG],
        request=s.VerificationRemovalInputSerializer,
        responses={200: s.VerificationRuleSerializer, **_ERR},
    )
    def post(self, request, pk):
        data = self.get_serializer(data=request.data)
        data.is_valid(raise_exception=True)
        assignment = services.remove_assignment(
            actor=request.user, assignment_id=pk, reason=data.validated_data["reason"]
        )
        return Response(s.VerificationRuleSerializer(_rule_body(assignment.category)).data)


class VerificationHistoryView(GenericAPIView):
    """Read-only history of rule changes, from the audit log (newest first, last 200)."""

    permission_classes = [MANAGERS]
    serializer_class = s.VerificationHistorySerializer
    pagination_class = None

    @extend_schema(tags=[TAG], responses={200: s.VerificationHistorySerializer(many=True)})
    def get(self, request):
        from apps.audit.models import AuditLog

        rows = (
            AuditLog.objects.filter(Q(entity_type="verification_rule"))
            .select_related("actor_user")
            .order_by("-occurred_at", "-id")[:200]
        )
        return Response(
            s.VerificationHistorySerializer(
                [
                    {
                        "id": r.pk,
                        "occurred_at": r.occurred_at,
                        "actor": _name(r.actor_user),
                        "action": r.action,
                        "category": r.entity_id,
                        "old": r.old_value,
                        "new": r.new_value,
                        "reason": (r.context or {}).get("reason", ""),
                    }
                    for r in rows
                ],
                many=True,
            ).data
        )
