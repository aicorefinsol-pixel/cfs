"""Direct-SQL tests of the Product Master database guards (portfolio_changes 0001 / 0002).

These statements go around the services on purpose. Every creation and change must name ITS OWN
actor and reason through two transaction-local settings (portfolio_changes.actor_id and
portfolio_changes.reason) set just before the statement; the trigger consumes and clears them,
validates them, overwrites updated_by / last_reason from them, and the DATABASE writes the audit
event. What these tests prove is limited by what the triggers can see: the settings are NOT proof
of the real human identity (a session with direct SQL access can name any active non-Boss user -
see the limit test at the end), pg_trigger_depth() does not authenticate WHICH trigger wrote an
event, and a superuser or table owner can disable triggers (not tested: nothing can prevent it).

The test database keeps the TRUNCATE guards disabled for the session (backend/conftest.py); the
TRUNCATE tests enable them inside the test's own transaction, which is rolled back."""

import pytest
from django.db import DatabaseError, connection, transaction

from apps.accounts import roles
from apps.crm.models import ProductCategory
from apps.portfolio_changes.models import InvestmentProduct, InvestmentProductEvent

pytestmark = pytest.mark.django_db

CONTEXT = (
    "SELECT set_config('portfolio_changes.actor_id', %s, true), "
    "set_config('portfolio_changes.reason', %s, true)"
)
# A raw statement no longer names the actor or the reason of an UPDATE: the settings do.
UPDATE = "UPDATE portfolio_changes_product SET {sets}, version = {version} WHERE id = %s"
INSERT_HEAD = (
    "INSERT INTO portfolio_changes_product (code, name, product_type, category_id, provider, "
    'plan, "option", exit_load_disclosure, is_active, version, created_by_id, created_at, '
    "updated_by_id, updated_at, last_reason) VALUES "
)
INSERT_ROW = "(%s, %s, %s, %s, %s, %s, %s, '', true, %s, %s, now(), %s, now(), %s)"
INSERT = INSERT_HEAD + INSERT_ROW
PLACEHOLDER = "placeholder - overwritten from the context"


def run(sql, params=()):
    with connection.cursor() as cursor:
        cursor.execute(sql, list(params))


def set_context(actor, reason):
    """The caller's per-operation context; `actor` is a user or any raw value to try."""
    run(CONTEXT, [str(getattr(actor, "pk", actor)), reason])


def refused(sql, params=(), match=None, actor=None, reason="Direct SQL change"):
    """The statement must fail and change nothing. The context (when given) is set inside the same
    savepoint, so a refused statement never leaves it behind for the next one."""
    with pytest.raises(DatabaseError, match=match), transaction.atomic():
        if actor is not None:
            set_context(actor, reason)
        run(sql, params)


def events(product):
    return list(InvestmentProductEvent.objects.filter(product_id=product.pk).order_by("version"))


def update(product, actor, sets, version=None, reason="Direct SQL change"):
    set_context(actor, reason)
    run(UPDATE.format(sets=sets, version=version or product.version + 1), [product.pk])


def insert_params(
    code, category, creator, *, version=1, name="Raw", product_type="MUTUAL_FUND", plan=""
):
    """Columns of INSERT_ROW. updated_by_id and last_reason are required columns that the trigger
    overwrites from the context, so what is written here for them does not matter."""
    return [
        code,
        name,
        product_type,
        category.pk,
        "Provider",
        plan,
        "",
        version,
        creator.pk,
        creator.pk,
        PLACEHOLDER,
    ]


def raw_insert(code, category, actor, reason="Raw SQL creation", **over):
    set_context(actor, reason)
    run(INSERT, insert_params(code, category, over.pop("creator", actor), **over))


@pytest.fixture
def product(new_product):
    return new_product()


# --- valid statements: the database writes the event itself, from the operation's own context -----


def test_a_direct_insert_with_its_context_is_accepted_and_the_database_writes_the_event(
    manager, category
):
    raw_insert("RAW_SQL_PRODUCT", category, manager)
    product = InvestmentProduct.objects.get(code="RAW_SQL_PRODUCT")
    (event,) = events(product)
    assert (event.action, event.version, event.actor_id) == ("CREATED", 1, manager.pk)
    assert event.reason == "Raw SQL creation" and event.snapshot_old is None
    # attribution comes from the context, not from the placeholder written in the statement
    assert product.last_reason == "Raw SQL creation" and product.updated_by_id == manager.pk
    assert product.created_by_id == manager.pk


def test_a_direct_insert_for_an_inactive_category_is_refused(manager, category):
    """D-09 database guard (migration 0004): INSERT-only, with a full valid context."""
    category.is_active = False
    category.save(update_fields=["is_active"])
    refused(
        INSERT,
        insert_params("RAW_INACTIVE_CAT", category, manager),
        match="active product category",
        actor=manager,
        reason="Raw SQL creation",
    )
    assert not InvestmentProduct.objects.exists()


def test_a_direct_update_of_a_product_whose_category_was_deactivated_is_still_accepted(
    product, manager, category
):
    category.is_active = False
    category.save(update_fields=["is_active"])
    update(product, manager, "name = 'Renamed raw'")
    product.refresh_from_db()
    assert product.name == "Renamed raw" and product.version == 2


def test_a_direct_name_update_with_its_context_writes_one_event(product, manager):
    update(product, manager, "name = 'Renamed directly'", reason="Corrected from the factsheet")
    created, updated = events(product)
    assert (updated.action, updated.version, updated.actor_id) == ("UPDATED", 2, manager.pk)
    assert updated.reason == "Corrected from the factsheet"
    assert updated.snapshot_old["name"] == "Example Fund A"
    assert updated.snapshot_new["name"] == "Renamed directly"


def test_a_direct_disclosure_update_writes_one_event(product, manager):
    update(product, manager, "exit_load_disclosure = 'Changed text'", reason="Disclosure changed")
    assert [e.action for e in events(product)] == ["CREATED", "UPDATED"]


def test_a_direct_deactivation_and_reactivation_each_write_their_event(product, manager):
    update(product, manager, "is_active = false", reason="Closed")
    update(product, manager, "is_active = true", version=3, reason="Reopened")
    assert [(e.action, e.version) for e in events(product)] == [
        ("CREATED", 1),
        ("DEACTIVATED", 2),
        ("REACTIVATED", 3),
    ]


def test_two_operations_in_one_transaction_each_record_their_own_actor_and_reason(
    product, manager, make_user
):
    other = make_user(roles.ADMIN, email="second-pm-admin@example.com")  # D-16: an Admin actor
    update(product, manager, "name = 'First'", reason="One")
    update(product, other, "name = 'Second'", version=3, reason="Two")
    rows = [(e.version, e.actor_id, e.reason, e.snapshot_new["name"]) for e in events(product)[1:]]
    assert rows == [(2, manager.pk, "One", "First"), (3, other.pk, "Two", "Second")]


def test_the_context_of_one_operation_cannot_serve_the_next(product, manager):
    update(product, manager, "name = 'First'", reason="One")
    # no new context: the earlier actor and reason were cleared by the trigger, not inherited
    refused(UPDATE.format(sets="name = 'Second'", version=3), [product.pk], match="own actor")
    refused(UPDATE.format(sets="name = 'Third'", version=3), [product.pk], match="own actor")
    product.refresh_from_db()
    assert product.name == "First" and product.version == 2 and len(events(product)) == 2


def test_the_trigger_overwrites_actor_and_reason_written_in_the_statement(
    product, manager, make_user
):
    other = make_user(email="named-in-sql@example.com")
    set_context(manager, "The context reason")
    run(
        "UPDATE portfolio_changes_product SET name = 'Overwritten attribution', version = 2, "
        f"updated_by_id = {other.pk}, last_reason = 'Reason written in the statement' "
        "WHERE id = %s",
        [product.pk],
    )
    product.refresh_from_db()
    assert (product.updated_by_id, product.last_reason) == (manager.pk, "The context reason")
    _, updated = events(product)
    assert (updated.actor_id, updated.reason) == (manager.pk, "The context reason")


def test_a_rolled_back_change_leaves_neither_the_change_nor_an_event(product, manager):
    savepoint = transaction.savepoint()
    update(product, manager, "name = 'Never committed'", reason="Rolled back")
    assert len(events(product)) == 2  # visible inside the transaction
    transaction.savepoint_rollback(savepoint)
    product.refresh_from_db()
    assert product.name == "Example Fund A" and product.version == 1
    assert len(events(product)) == 1


def test_a_rolled_back_creation_leaves_neither_the_product_nor_an_event(manager, category):
    savepoint = transaction.savepoint()
    raw_insert("ROLLED_BACK_PRODUCT", category, manager)
    assert InvestmentProduct.objects.filter(code="ROLLED_BACK_PRODUCT").exists()
    transaction.savepoint_rollback(savepoint)
    assert not InvestmentProduct.objects.exists() and not InvestmentProductEvent.objects.exists()


def test_a_statement_that_fails_leaves_no_orphan_event(product, manager):
    refused(
        UPDATE.format(sets=f"name = '{'x' * 300}'", version=2),
        [product.pk],
        actor=manager,
        reason="Too long",
    )
    product.refresh_from_db()
    assert product.version == 1 and len(events(product)) == 1


# --- no actor / reason of its own: the statement is refused --------------------------------------


def test_a_raw_update_without_a_context_is_refused_and_is_not_attributed_to_anyone(product):
    refused(UPDATE.format(sets="name = 'No context'", version=2), [product.pk], match="own actor")
    product.refresh_from_db()
    assert product.name == "Example Fund A" and product.version == 1 and len(events(product)) == 1


def test_a_raw_update_that_sets_the_columns_but_no_context_is_refused(product, manager):
    """The stale-attribution hole: naming (or omitting) the columns is not enough any more."""
    refused(
        "UPDATE portfolio_changes_product SET name = 'Columns only', version = 2, "
        f"updated_by_id = {manager.pk}, last_reason = 'Written in the statement' WHERE id = %s",
        [product.pk],
        match="own actor",
    )
    refused(
        "UPDATE portfolio_changes_product SET name = 'Omits both', version = 2 WHERE id = %s",
        [product.pk],
        match="own actor",
    )
    assert len(events(product)) == 1


def test_a_raw_insert_without_a_context_is_refused(manager, category):
    refused(INSERT, insert_params("NO_CONTEXT", category, manager), match="own actor")
    assert not InvestmentProduct.objects.exists()


@pytest.mark.parametrize(
    "actor",
    ["", " ", "abc", " 5", "5 ", "5\n", "-1", "1.5", "1e3", "5; SELECT 1", "9" * 19],
    ids=repr,
)
def test_a_blank_or_malformed_actor_is_refused(product, actor):
    refused(
        UPDATE.format(sets="name = 'Bad actor'", version=2),
        [product.pk],
        match="own actor",
        actor=actor,
    )
    assert len(events(product)) == 1


@pytest.mark.parametrize("reason", ["", " ", "   ", "\t", "\n", " \t\r\n "], ids=repr)
def test_a_blank_reason_is_refused(product, manager, reason):
    refused(
        UPDATE.format(sets="name = 'No reason'", version=2),
        [product.pk],
        match="own reason",
        actor=manager,
        reason=reason,
    )
    product.refresh_from_db()
    assert product.name == "Example Fund A" and len(events(product)) == 1


def test_a_context_that_gives_only_the_actor_or_only_the_reason_is_refused(product, manager):
    sql = UPDATE.format(sets="name = 'Half a context'", version=2)
    with pytest.raises(DatabaseError, match="own reason"), transaction.atomic():
        run("SELECT set_config('portfolio_changes.actor_id', %s, true)", [str(manager.pk)])
        run(sql, [product.pk])
    with pytest.raises(DatabaseError, match="own actor"), transaction.atomic():
        run("SELECT set_config('portfolio_changes.reason', 'Only a reason', true)")
        run(sql, [product.pk])
    assert len(events(product)) == 1


def test_an_unknown_actor_is_refused(product):
    refused(
        UPDATE.format(sets="name = 'Nobody'", version=2),
        [product.pk],
        match="active user",
        actor=999999999,
    )


def test_an_inactive_actor_is_refused(product, make_user, category):
    inactive = make_user(email="gone@example.com", is_active=False)
    refused(
        UPDATE.format(sets="name = 'By an inactive user'", version=2),
        [product.pk],
        match="active user",
        actor=inactive,
    )
    refused(
        INSERT,
        insert_params("INACTIVE_PRODUCT", category, inactive),
        match="active user",
        actor=inactive,
    )
    assert InvestmentProduct.objects.count() == 1 and len(events(product)) == 1


def test_a_boss_holder_is_refused_as_actor_of_a_change_and_of_a_creation(
    product, boss_admin, category
):
    refused(
        UPDATE.format(sets="name = 'By a Boss'", version=2),
        [product.pk],
        match="Boss",
        actor=boss_admin,
    )
    refused(
        INSERT,
        insert_params("BOSS_PRODUCT", category, boss_admin),
        match="Boss",
        actor=boss_admin,
    )
    assert InvestmentProduct.objects.count() == 1 and len(events(product)) == 1


@pytest.mark.parametrize("who", ["permission_holder", "superuser_without_admin", "roleless_user"])
def test_an_actor_outside_the_admin_group_is_refused_whatever_else_it_holds(
    who, request, product, category
):
    """D-16 (migration 0003): the NAMED actor must be an Admin-group member. A permission held
    through another group, the superuser flag, or no role at all is refused for a change and for a
    creation, and nothing is written."""
    actor = request.getfixturevalue(who)
    refused(
        UPDATE.format(sets="name = 'By a non-Admin'", version=2),
        [product.pk],
        match="Admin actor",
        actor=actor,
    )
    refused(
        INSERT,
        insert_params("NON_ADMIN_PRODUCT", category, actor),
        match="Admin actor",
        actor=actor,
    )
    product.refresh_from_db()
    assert product.version == 1 and InvestmentProduct.objects.count() == 1
    assert len(events(product)) == 1


def test_an_admin_whose_groups_do_not_hold_manage_products_is_refused(product, manager, category):
    """D-16: Admin membership alone is not enough. The permission is taken from the Admin group
    inside this test's own transaction (rolled back at its end)."""
    from django.contrib.auth.models import Group, Permission

    permission = Permission.objects.get(
        content_type__app_label="portfolio_changes", codename="manage_products"
    )
    Group.objects.get(name=roles.ADMIN).permissions.remove(permission)
    refused(
        UPDATE.format(sets="name = 'Admin without the permission'", version=2),
        [product.pk],
        match="manage_products",
        actor=manager,
    )
    refused(
        INSERT,
        insert_params("NO_PERMISSION_PRODUCT", category, manager),
        match="manage_products",
        actor=manager,
    )
    assert InvestmentProduct.objects.count() == 1 and len(events(product)) == 1


def test_an_authorized_admin_is_still_accepted_and_a_boss_is_still_refused_first(
    product, manager, boss_admin
):
    update(product, manager, "name = 'By an authorized Admin'", reason="D-16 positive case")
    assert [e.action for e in events(product)] == ["CREATED", "UPDATED"]
    # the Boss exclusion still comes first (a Boss always also holds Admin and the permission)
    refused(
        UPDATE.format(sets="name = 'By a Boss'", version=3),
        [product.pk],
        match="Boss",
        actor=boss_admin,
    )


def test_a_statement_that_writes_several_rows_is_refused_whole(new_product, manager, category):
    """The settings belong to one operation and are consumed by its first row: a statement that
    would write a second row has no context left and fails, so nothing is half written."""
    first = new_product()
    second = new_product(code="SECOND_PRODUCT", name="Second")
    refused(
        "UPDATE portfolio_changes_product SET name = name || ' (bulk)', version = version + 1",
        match="own actor",
        actor=manager,
        reason="Bulk rename",
    )
    refused(
        INSERT_HEAD + INSERT_ROW + ", " + INSERT_ROW,
        [
            *insert_params("BULK_ONE", category, manager),
            *insert_params("BULK_TWO", category, manager),
        ],
        match="own actor",
        actor=manager,
    )
    for row in (first, second):
        row.refresh_from_db()
        assert row.version == 1 and "(bulk)" not in row.name
        assert len(events(row)) == 1
    assert InvestmentProduct.objects.count() == 2


# --- creation attribution and the other row rules -------------------------------------------------


def test_a_creation_starts_at_version_one_and_its_actor_is_its_creator(
    manager, make_user, category
):
    other = make_user(email="other-admin@example.com")
    refused(
        INSERT,
        insert_params("WRONG_VERSION", category, manager, version=2),
        match="version 1",
        actor=manager,
    )
    refused(
        INSERT,
        insert_params("WRONG_CREATOR", category, other),  # created_by = other, actor = manager
        match="creator",
        actor=manager,
    )
    assert not InvestmentProduct.objects.exists()


def test_the_version_must_increase_by_exactly_one(product, manager):
    for version in (1, 3, 0):
        refused(
            UPDATE.format(sets="name = 'Wrong version'", version=version),
            [product.pk],
            actor=manager,
            reason="Reason",
        )
    assert len(events(product)) == 1


def test_an_update_that_changes_no_mutable_field_is_refused(product, manager):
    refused(
        UPDATE.format(sets="name = name", version=2),
        [product.pk],
        match="mutable field",
        actor=manager,
        reason="Nothing changes",
    )


def test_is_active_changes_alone(product, manager):
    refused(
        UPDATE.format(sets="is_active = false, name = 'Both at once'", version=2),
        [product.pk],
        match="alone",
        actor=manager,
        reason="Two things",
    )
    product.refresh_from_db()
    assert product.is_active is True


# --- identity columns are immutable ---------------------------------------------------------------


@pytest.mark.parametrize(
    "sets",
    [
        "code = 'CHANGED_CODE'",
        "product_type = 'OTHER_TYPE'",
        "provider = 'Another provider'",
        "plan = 'OTHER_PLAN'",
        "\"option\" = 'OTHER_OPTION'",
        "created_at = created_at + interval '1 day'",
    ],
)
def test_identity_columns_cannot_be_changed(product, manager, sets):
    refused(
        UPDATE.format(sets=sets, version=2),
        [product.pk],
        match="immutable",
        actor=manager,
        reason="Try to change identity",
    )
    product.refresh_from_db()
    assert product.version == 1 and len(events(product)) == 1


def test_the_category_and_the_creator_cannot_be_changed(product, manager, make_user):
    other_category = ProductCategory.objects.create(code="OTHER_CATEGORY", name="Other")
    other_user = make_user(email="another-admin@example.com")
    refused(
        UPDATE.format(sets=f"category_id = {other_category.pk}", version=2),
        [product.pk],
        match="immutable",
        actor=manager,
        reason="Move it",
    )
    refused(
        UPDATE.format(sets=f"created_by_id = {other_user.pk}", version=2),
        [product.pk],
        match="immutable",
        actor=manager,
        reason="Change creator",
    )


def test_a_product_cannot_be_deleted(product):
    refused("DELETE FROM portfolio_changes_product WHERE id = %s", [product.pk], match="deleted")
    assert InvestmentProduct.objects.count() == 1 and len(events(product)) == 1


def enable_truncate_guard(table, trigger):
    """backend/conftest.py DISABLES every TRUNCATE guard for the pytest session (the flush of
    transaction tests truncates). The migration installs them enabled, so for the test's own
    transaction (rolled back at its end) the guard under test is enabled again.

    The fixture rows were created in this same transaction, so their foreign-key checks are still
    PENDING (deferred); PostgreSQL refuses ALTER TABLE while events are pending. SET CONSTRAINTS
    ALL IMMEDIATE runs and clears them first (it checks them, it does not skip them)."""
    run("SET CONSTRAINTS ALL IMMEDIATE")
    run(f"ALTER TABLE {table} ENABLE TRIGGER {trigger}")
    state = _names(f"SELECT tgenabled FROM pg_trigger WHERE tgname = '{trigger}'")
    assert state <= {"O", "A"}, (trigger, state)


def _names(sql):
    with connection.cursor() as cursor:
        cursor.execute(sql)
        return {row[0] for row in cursor.fetchall()}


def test_the_product_table_cannot_be_truncated(product):
    enable_truncate_guard("portfolio_changes_product", "portfolio_changes_product_no_truncate")
    # CASCADE because the event table references the product table; only THIS table's guard is
    # enabled, so the refusal below can only come from the product table's own trigger
    refused(
        "TRUNCATE portfolio_changes_product CASCADE", match="portfolio_changes_product is never"
    )
    assert InvestmentProduct.objects.count() == 1 and len(events(product)) == 1


def test_the_event_table_cannot_be_truncated(product):
    enable_truncate_guard(
        "portfolio_changes_product_event", "portfolio_changes_product_event_no_truncate"
    )
    refused("TRUNCATE portfolio_changes_product_event", match="product_event is never truncated")
    assert InvestmentProduct.objects.count() == 1 and len(events(product)) == 1


def test_both_truncate_guards_are_defined_as_statement_level_before_truncate():
    """Not a session state: the trigger definitions themselves are the TRUNCATE guards (the
    session-wide disabling is a test-runner setting, undone by enable_truncate_guard above)."""
    definitions = _names(
        "SELECT pg_get_triggerdef(oid) FROM pg_trigger WHERE tgname IN "
        "('portfolio_changes_product_no_truncate', 'portfolio_changes_product_event_no_truncate')"
    )
    assert len(definitions) == 2
    assert all("BEFORE TRUNCATE" in d and "FOR EACH STATEMENT" in d for d in definitions)


# --- events are append-only and are written only by the product trigger ---------------------------


def test_an_event_cannot_be_updated_or_deleted(product):
    event = events(product)[0]
    refused(
        "UPDATE portfolio_changes_product_event SET reason = 'edited' WHERE id = %s",
        [event.pk],
        match="append-only",
    )
    refused(
        "DELETE FROM portfolio_changes_product_event WHERE id = %s", [event.pk], match="append-only"
    )
    event.refresh_from_db()
    assert event.reason == "Initial entry from the approved product list"


def _forged_event(product, version, actor):
    return (
        "INSERT INTO portfolio_changes_product_event (product_id, version, action, actor_id, "
        "reason, snapshot_old, snapshot_new, created_at) VALUES "
        f"({product.pk}, {version}, 'UPDATED', {actor.pk}, 'Forged', NULL, "
        '\'{"name": "Forged"}\'::jsonb, now())'
    )


def test_a_direct_insert_into_the_event_table_is_refused(product, manager):
    # for the next version (an update that never occurred) and for an existing one
    for version in (product.version + 1, product.version):
        refused(_forged_event(product, version, manager), match="only by the product trigger")
    assert len(events(product)) == 1


def test_the_gate_also_refuses_an_insert_made_from_a_do_block_or_a_plain_function(product, manager):
    refused(f"DO $$ BEGIN {_forged_event(product, 2, manager)}; END $$", match="only by")
    run(
        "CREATE FUNCTION tmp_forge_event() RETURNS void LANGUAGE plpgsql AS $$ BEGIN "
        f"{_forged_event(product, 2, manager)}; END $$"
    )
    refused("SELECT tmp_forge_event()", match="only by")
    assert len(events(product)) == 1


def test_an_update_inside_another_trigger_still_writes_its_event(product, manager):
    """The gate is a depth test (>= 2), not an identity test: a change made from within another
    trigger is still turned into its event by the product trigger, one level deeper. It must set
    its own context like every other writer."""
    run("CREATE TABLE tmp_probe (n integer)")
    run(
        "CREATE FUNCTION tmp_probe_fn() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
        f"PERFORM set_config('portfolio_changes.actor_id', '{manager.pk}', true); "
        "PERFORM set_config('portfolio_changes.reason', 'Probe', true); "
        "UPDATE portfolio_changes_product SET name = 'Renamed by a trigger', "
        f"version = version + 1 WHERE id = {product.pk}; "
        "RETURN NEW; END $$"
    )
    run(
        "CREATE TRIGGER tmp_probe_trigger AFTER INSERT ON tmp_probe FOR EACH ROW "
        "EXECUTE FUNCTION tmp_probe_fn()"
    )
    run("INSERT INTO tmp_probe VALUES (1)")
    product.refresh_from_db()
    assert product.name == "Renamed by a trigger" and product.version == 2
    created, updated = events(product)
    assert (created.action, updated.action) == ("CREATED", "UPDATED")
    assert (updated.actor_id, updated.reason) == (manager.pk, "Probe")


# --- format rules the CHECK constraints repeat in the database ---------------------------------


@pytest.mark.parametrize(
    ("code", "name", "product_type", "plan"),
    [
        ("lower_case", "Name", "MUTUAL_FUND", ""),
        ("AB", "Name", "MUTUAL_FUND", ""),
        ("GOOD_CODE", "   ", "MUTUAL_FUND", ""),
        ("GOOD_CODE", "Name", "lower", ""),
        ("GOOD_CODE", "Name", "MUTUAL_FUND", "lower plan"),
    ],
)
def test_the_check_constraints_refuse_malformed_rows(
    manager, category, code, name, product_type, plan
):
    refused(
        INSERT,
        insert_params(code, category, manager, name=name, product_type=product_type, plan=plan),
        actor=manager,
        reason="Reason",
    )
    assert not InvestmentProduct.objects.exists()


# --- the limits, stated as tests ---------------------------------------------------------------


def test_limit_a_sql_session_can_name_any_eligible_admin_as_the_actor(product, manager, make_user):
    """The settings prove that every change names a valid, eligible actor (an active, non-Boss
    Admin-group member holding manage_products) and a reason of its own; they do NOT prove WHO is
    really connected. A session that can run SQL and write to these tables can name another
    eligible Admin: the database cannot authenticate the human or stop a forged eligible actor ID.
    The write-privilege boundary and credential isolation are a separate matter."""
    someone_else = make_user(roles.ADMIN, email="somebody-else@example.com")
    update(product, someone_else, "name = 'Renamed by anyone'", reason="Not who it claims")
    _, updated = events(product)
    assert updated.actor_id == someone_else.pk  # accepted: the database cannot check the human
