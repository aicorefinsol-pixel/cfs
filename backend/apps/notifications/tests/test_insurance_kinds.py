"""Notification kinds added for Insurance renewals (notifications 0010, choices only)."""

import importlib

import pytest
from django.db import connection
from django.db.migrations.loader import MigrationLoader

from apps.accounts.tests.factories import UserFactory
from apps.notifications.models import Notification, NotificationKind

pytestmark = pytest.mark.django_db

KINDS = ["INS_RENEWAL_DUE", "INS_RENEWAL_CASE", "INS_RENEWAL_FLAG"]


def test_the_three_insurance_kinds_exist_and_fit_the_column():
    values = {choice.value for choice in NotificationKind}
    assert set(KINDS) <= values
    max_length = Notification._meta.get_field("kind").max_length
    assert max_length == 16
    assert all(len(kind) <= max_length for kind in values)


@pytest.mark.parametrize("kind", KINDS)
def test_a_notification_of_each_insurance_kind_validates_and_saves(kind):
    user = UserFactory(email=f"{kind.lower()}@example.com")
    note = Notification(
        recipient=user, kind=kind, title="Renewal", body="Body", dedup_key=f"test-{kind}"
    )
    note.full_clean()
    note.save()
    assert Notification.objects.get(dedup_key=f"test-{kind}").kind == kind


def test_migrations_0010_and_0011_are_choices_only_and_0011_is_the_single_leaf():
    module = importlib.import_module("apps.notifications.migrations.0010_insurance_renewal_kinds")
    migration = module.Migration
    assert migration.dependencies == [("notifications", "0009_leave_requests")]
    assert [type(op).__name__ for op in migration.operations] == ["AlterField"]
    assert migration.operations[0].model_name == "notification"
    assert migration.operations[0].name == "kind"
    earlier = {value for value, _ in migration.operations[0].field.choices}
    later = importlib.import_module(
        "apps.notifications.migrations.0011_insurance_work_kinds"
    ).Migration
    assert later.dependencies == [("notifications", "0010_insurance_renewal_kinds")]
    assert [type(op).__name__ for op in later.operations] == ["AlterField"]
    assert (later.operations[0].model_name, later.operations[0].name) == ("notification", "kind")
    graph = MigrationLoader(connection).graph
    # 0012 (RM lifecycle) dropped the two kinds by mistake and 0013 restores them: 0011 stays in the
    # leaf's history and the leaf's choices are exactly 0011's.
    leaf = ("notifications", "0013_restore_insurance_work_kinds")
    assert graph.leaf_nodes("notifications") == [leaf]
    assert ("notifications", "0011_insurance_work_kinds") in graph.forwards_plan(leaf)
    restore = importlib.import_module(f"apps.notifications.migrations.{leaf[1]}").Migration
    assert {v for v, _ in restore.operations[0].field.choices} == {
        v for v, _ in later.operations[0].field.choices
    }
    choices = {value for value, _ in later.operations[0].field.choices}
    assert choices == {choice.value for choice in NotificationKind}
    assert choices - earlier == {"INS_WORK", "INS_WORK_FLAG"} and earlier < choices
