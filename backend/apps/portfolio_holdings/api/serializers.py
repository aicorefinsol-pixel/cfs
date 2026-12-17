"""The response contract of the holdings endpoint. The same invariants are checked again by the
frontend (holdingsApi.parseHoldings), so neither side can show a pending baseline as zero."""

from rest_framework import serializers

from .. import selectors


class _ProductSerializer(serializers.Serializer):
    id = serializers.IntegerField(allow_null=True)  # null: a product the RM entered by name
    code = serializers.CharField()
    name = serializers.CharField()
    provider = serializers.CharField()
    plan = serializers.CharField(allow_blank=True, required=False)
    option = serializers.CharField(allow_blank=True, required=False)


class HoldingRowSerializer(serializers.Serializer):
    entry_id = serializers.IntegerField()
    entry_type = serializers.ChoiceField(choices=["OPENING", "EXECUTION"])
    position_id = serializers.IntegerField()
    asset_class = serializers.ChoiceField(choices=["INVESTMENT", "INSURANCE", "LIABILITY"])
    product = _ProductSerializer()
    identifier_kind = serializers.CharField()
    identifier_value = serializers.CharField()
    value_kind = serializers.ChoiceField(
        choices=["CURRENT_VALUE", "INSURANCE_COVER", "LOAN_OUTSTANDING", "LOAN_SANCTIONED"]
    )
    value = serializers.DecimalField(
        max_digits=24, decimal_places=2, allow_null=True
    )  # null = unavailable
    provenance = serializers.ChoiceField(choices=["COMPLETE", "INCOMPLETE_HISTORICAL"])
    evidence = serializers.ListField(child=serializers.DictField())


class _BaselineSerializer(serializers.Serializer):
    snapshot_id = serializers.IntegerField()
    number = serializers.IntegerField()
    kind = serializers.CharField()
    as_of_date = serializers.DateField()
    verified_at = serializers.DateTimeField()
    provenance = serializers.ChoiceField(choices=["COMPLETE", "INCOMPLETE_HISTORICAL"])


class _SipSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    product = _ProductSerializer()
    provider_key = serializers.CharField()
    mandate_reference = serializers.CharField()
    monthly_amount = serializers.DecimalField(max_digits=24, decimal_places=2)
    frequency_code = serializers.CharField()
    frequency_label = serializers.CharField(allow_blank=True)
    start_date = serializers.DateField()
    end_date = serializers.DateField(allow_null=True)
    source_status = serializers.CharField()


class _CommitmentSerializer(serializers.Serializer):
    source = serializers.CharField()  # BASELINE_MANDATE | EXECUTED_TASK (plain: no enum name clash)
    id = serializers.IntegerField()
    amount = serializers.DecimalField(max_digits=24, decimal_places=2, allow_null=True)
    reference = serializers.CharField(allow_blank=True)


class _SipMonthlySerializer(serializers.Serializer):
    product = _ProductSerializer()
    monthly_amount = serializers.DecimalField(max_digits=24, decimal_places=2, allow_null=True)
    commitments = _CommitmentSerializer(many=True)


class _TotalsSerializer(serializers.Serializer):
    investments = serializers.CharField()
    liabilities = serializers.CharField()  # loans OUTSTANDING only
    loans_sanctioned = serializers.CharField()
    investments_without_amount = serializers.IntegerField()
    liabilities_without_amount = serializers.IntegerField()
    loans_sanctioned_without_amount = serializers.IntegerField()


class HoldingsSerializer(serializers.Serializer):
    state = serializers.ChoiceField(choices=list(selectors.STATES))
    rows = HoldingRowSerializer(many=True, allow_null=True)
    baseline = _BaselineSerializer(allow_null=True)
    sip_mandates = _SipSerializer(many=True, allow_null=True)
    sip_monthly = _SipMonthlySerializer(many=True, allow_null=True)
    totals = _TotalsSerializer(allow_null=True)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        check_contract(data)
        return data


def check_contract(data) -> None:
    """The three states and nothing else. Raises ValueError on a payload that breaks the
    contract."""
    state, rows = data["state"], data["rows"]
    if state == selectors.BASELINE_PENDING:
        if rows is not None or data["baseline"] is not None or data["totals"] is not None:
            raise ValueError("a pending baseline carries no rows, baseline or totals (never zero)")
    elif state == selectors.VERIFIED_ZERO:
        if rows != [] or data["baseline"] is None:
            raise ValueError("a verified zero has an empty row list and its baseline")
    elif state == selectors.VERIFIED_HOLDINGS:
        if not isinstance(rows, list) or data["baseline"] is None:
            raise ValueError("verified holdings have a row list and their baseline")
    else:
        raise ValueError(f"unknown holdings state {state!r}")
