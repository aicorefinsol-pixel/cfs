"""HR submissions are separate from RM IAP data: no shared table, no foreign key, RM APIs
unchanged."""

import pytest
from django.apps import apps

pytestmark = pytest.mark.django_db


def test_no_relation_to_rm_iap_tables():
    from apps.crm.models import IapSession

    for model in apps.get_app_config("hr_performance").get_models():
        for field in model._meta.get_fields():
            related = getattr(field, "related_model", None)
            assert related is not IapSession, f"{model.__name__}.{field.name}"
            assert related is None or related._meta.app_label in {
                "hr_performance",
                "org",
                "accounts",
            }, f"{model.__name__}.{field.name} -> {related}"
    iap_tables = {
        m._meta.db_table
        for m in apps.get_app_config("crm").get_models()
        if "iap" in m._meta.model_name
    }
    hr_tables = {m._meta.db_table for m in apps.get_app_config("hr_performance").get_models()}
    assert not (iap_tables & hr_tables)


def test_hr_submission_does_not_create_rm_iap_rows(hr, period, entry_data, upload, private_media):
    from apps.crm.models import IapSession
    from apps.hr_performance import services

    before = IapSession.objects.count()
    draft = services.open_draft(hr, period[0], period[1])
    services.add_entry(hr, draft.pk, entry_data)
    services.add_evidence(hr, draft.pk, upload())
    services.submit(hr, draft.pk)
    assert IapSession.objects.count() == before


def test_rm_iap_routes_still_registered():
    from django.urls import get_resolver

    resolver_names = set(get_resolver().reverse_dict.keys())
    assert any(isinstance(n, str) and "iap" in n for n in resolver_names)
