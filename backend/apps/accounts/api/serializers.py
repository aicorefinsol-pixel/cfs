from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from .. import roles as role_defs
from ..models import User


class UserDepartmentSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField()


class UserSerializer(serializers.ModelSerializer):
    roles = serializers.SerializerMethodField()
    # 27 Oct 2026: the persisted department of the linked employee record (null without one).
    employee_id = serializers.SerializerMethodField()
    department = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            "id",
            "email",
            "first_name",
            "last_name",
            "full_name",
            "roles",
            "is_active",
            "last_login",
            "date_joined",
            "employee_id",
            "department",
        ]
        read_only_fields = fields

    @extend_schema_field(serializers.ListField(child=serializers.CharField()))
    def get_roles(self, obj) -> list[str]:
        return sorted(group.name for group in obj.groups.all())

    def _employee(self, obj):
        return getattr(obj, "employee", None)  # reverse one-to-one: None when not linked

    def get_employee_id(self, obj) -> int | None:
        employee = self._employee(obj)
        return employee.pk if employee else None

    @extend_schema_field(UserDepartmentSerializer(allow_null=True))
    def get_department(self, obj) -> dict | None:
        employee = self._employee(obj)
        if employee is None or employee.department_id is None:
            return None
        department = employee.department
        return {"id": department.pk, "code": department.code, "name": department.name}


class MeSerializer(UserSerializer):
    permissions = serializers.SerializerMethodField()
    insurance_access = serializers.SerializerMethodField()
    # N4 (27 Oct 2026): actions derived from the user's department (Operations / Insurance / Loan
    # verifiers), and the KPI buckets whose transactions the user may verify. For the screens
    # only; every service re-checks them.
    department_capabilities = serializers.SerializerMethodField()
    transaction_verify_buckets = serializers.SerializerMethodField()

    class Meta(UserSerializer.Meta):
        fields = [
            *UserSerializer.Meta.fields,
            "permissions",
            "insurance_access",
            "department_capabilities",
            "transaction_verify_buckets",
        ]
        read_only_fields = fields

    @extend_schema_field(serializers.ListField(child=serializers.CharField()))
    def get_permissions(self, obj) -> list[str]:
        return sorted(obj.get_all_permissions())

    @extend_schema_field(serializers.BooleanField())
    def get_insurance_access(self, obj) -> bool:
        """The menu flag: true only with exact Insurance access (the Insurance role, an active
        login and an active linked employee), the same rule every Insurance endpoint uses, so the
        screen and the API always agree."""
        from apps.insurance.access import check_access

        return check_access(obj).granted

    @extend_schema_field(serializers.ListField(child=serializers.CharField()))
    def get_department_capabilities(self, obj) -> list[str]:
        from apps.org import department_access

        return department_access.capabilities(obj)

    @extend_schema_field(serializers.ListField(child=serializers.CharField()))
    def get_transaction_verify_buckets(self, obj) -> list[str]:
        from apps.crm.verifiers import verify_buckets

        return sorted(verify_buckets(obj))


class LoginSerializer(serializers.Serializer):
    email = serializers.CharField(max_length=254)
    password = serializers.CharField(trim_whitespace=False, write_only=True)


class PasswordChangeSerializer(serializers.Serializer):
    current_password = serializers.CharField(trim_whitespace=False, write_only=True)
    new_password = serializers.CharField(trim_whitespace=False, write_only=True)


class UserCreateSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=254)
    first_name = serializers.CharField(max_length=150, allow_blank=True, required=False, default="")
    last_name = serializers.CharField(max_length=150, allow_blank=True, required=False, default="")
    roles = serializers.ListField(
        child=serializers.ChoiceField(choices=role_defs.ROLE_NAMES),
        allow_empty=True,
        required=False,
        default=list,
    )
    password = serializers.CharField(trim_whitespace=False, write_only=True)
    # 27 Oct 2026: optional - also create the person's employee record in this department and
    # link it to the new login (needs org.manage_employees and org.link_employee_login).
    department = serializers.IntegerField(required=False, allow_null=True, default=None)


class UserUpdateSerializer(serializers.Serializer):
    # Admin only (the users API requires accounts.manage_users). Normalised (trimmed, lower case)
    # and checked for duplicates in any letter case by the service; the linked employee follows.
    email = serializers.EmailField(max_length=254, required=False)
    first_name = serializers.CharField(max_length=150, allow_blank=True, required=False)
    last_name = serializers.CharField(max_length=150, allow_blank=True, required=False)
    roles = serializers.ListField(
        child=serializers.ChoiceField(choices=role_defs.ROLE_NAMES),
        allow_empty=True,
        required=False,
    )
    is_active = serializers.BooleanField(required=False)
    # 27 Oct 2026: move the linked employee record to this department (org.manage_employees;
    # never one's own; the login must be linked to an employee record).
    department = serializers.IntegerField(required=False, allow_null=True, default=None)


class SetPasswordSerializer(serializers.Serializer):
    password = serializers.CharField(trim_whitespace=False, write_only=True)


class RoleSerializer(serializers.Serializer):
    name = serializers.CharField()
    permissions = serializers.ListField(child=serializers.CharField())
