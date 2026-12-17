from rest_framework import serializers

from ..models import InvestmentProduct, InvestmentProductEvent


def _name(user):
    if user is None:
        return None
    return (user.get_full_name() or user.email) if hasattr(user, "get_full_name") else user.email


class ProductAccessSerializer(serializers.Serializer):
    can_manage = serializers.BooleanField()


class ProductSerializer(serializers.ModelSerializer):
    category_code = serializers.CharField(source="category.code", read_only=True)
    category_name = serializers.CharField(source="category.name", read_only=True)
    created_by_name = serializers.SerializerMethodField()
    updated_by_name = serializers.SerializerMethodField()

    class Meta:
        model = InvestmentProduct
        fields = [
            "id",
            "code",
            "name",
            "product_type",
            "category",
            "category_code",
            "category_name",
            "provider",
            "plan",
            "option",
            "exit_load_disclosure",
            "is_active",
            "version",
            "created_by_name",
            "created_at",
            "updated_by_name",
            "updated_at",
            "last_reason",
        ]
        read_only_fields = fields

    def get_created_by_name(self, obj) -> str | None:
        return _name(obj.created_by)

    def get_updated_by_name(self, obj) -> str | None:
        return _name(obj.updated_by)


class ProductCreateSerializer(serializers.Serializer):
    code = serializers.CharField(allow_blank=True)
    name = serializers.CharField(allow_blank=True)
    product_type = serializers.CharField(allow_blank=True)
    category = serializers.IntegerField(min_value=1)
    provider = serializers.CharField(allow_blank=True)
    plan = serializers.CharField(required=False, allow_blank=True)
    option = serializers.CharField(required=False, allow_blank=True)
    exit_load_disclosure = serializers.CharField(required=False, allow_blank=True)
    reason = serializers.CharField(allow_blank=True)


class ProductUpdateSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)
    reason = serializers.CharField(allow_blank=True)
    name = serializers.CharField(required=False, allow_blank=True)
    exit_load_disclosure = serializers.CharField(required=False, allow_blank=True)


class ProductActionSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)
    reason = serializers.CharField(allow_blank=True)


class ProductEventSerializer(serializers.ModelSerializer):
    # plain text on purpose: the model's choices would add an enum component named "Action"
    action = serializers.CharField(read_only=True)
    actor_name = serializers.SerializerMethodField()

    class Meta:
        model = InvestmentProductEvent
        fields = [
            "id",
            "version",
            "action",
            "actor_name",
            "reason",
            "snapshot_old",
            "snapshot_new",
            "created_at",
        ]
        read_only_fields = fields

    def get_actor_name(self, obj) -> str | None:
        return _name(obj.actor)
