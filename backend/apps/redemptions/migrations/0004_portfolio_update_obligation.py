"""Redemption Phase 5, step 1 (3 Nov 2026): the database foundation of "portfolio update pending".

ADDITIVE: four new tables (obligation, item, item declaration, event); no existing table, row,
column or migration is touched, and nothing here reads or writes a portfolio value, a review, R13,
the KRA, an incentive or a flow figure.

Besides the table definitions (Django constraints: one OPEN / UNABLE obligation per client and
kind, one item per execution and kind, one declaration per item and revision, the UNABLE /
CANCELLED / COVERED / VOIDED / correction state checks, one reminder stage per obligation) this
migration adds, in SQL:
- non-blank reasons and evidence references (not only white space of any kind);
- redemptions_pu_event: append-only (no UPDATE, DELETE or TRUNCATE);
- redemptions_pu_obligation: never deleted or truncated; closing it first locks its own row, which
  serialises it with a concurrent item insert (the item trigger locks the obligation FOR UPDATE); client and kind frozen; starts OPEN; only
  OPEN <-> UNABLE and OPEN / UNABLE -> RESOLVED | CANCELLED; RESOLVED needs a COVERED item and no
  PENDING one, CANCELLED needs neither a PENDING nor a COVERED one; RESOLVED / CANCELLED are final;
- redemptions_pu_item: never deleted or truncated; starts PENDING on an OPEN / UNABLE obligation of
  the same client and kind; it copies its execution (amount, date, reference, verification time)
  and its request (frozen RM, product) exactly; a redemption item needs a VERIFIED execution, a
  correction item a VOIDED one plus the COVERED redemption item of the same execution; `basis_at`
  is the execution's verified_at (redemption item) or voided_at (correction item); identity
  columns frozen; only PENDING -> COVERED or PENDING -> VOIDED (execution VOIDED); COVERED and
  VOIDED are final. COVERED needs a VERIFIED (correction item: VOIDED) execution and a review of the same client that is
  APPROVED, whose LATEST submitted revision declares this very item with non-blank evidence and
  was submitted strictly after `basis_at`;
- redemptions_pu_declaration: never truncated; inserted only for a PENDING item and a DRAFT
  revision of the same client's review; changed or deleted only while the revision is a DRAFT.
Reverse drops only these guards and tables, and refuses (changing nothing) once any obligation
exists, so history is never lost.
"""

import importlib

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


_append_only = importlib.import_module("apps.crm.migrations.0001_initial")._append_only

RAISE = "USING ERRCODE = 'integrity_constraint_violation'"

CHECKS = """
ALTER TABLE redemptions_pu_obligation
    ADD CONSTRAINT redemptions_puo_reasons_chk CHECK (
        (status <> 'UNABLE' OR unable_reason ~ '[^[:space:]]')
        AND (status <> 'CANCELLED' OR cancel_reason ~ '[^[:space:]]'));
ALTER TABLE redemptions_pu_item
    ADD CONSTRAINT redemptions_pui_reason_chk CHECK (
        (status <> 'VOIDED' AND kind <> 'CORRECTION') OR void_reason ~ '[^[:space:]]');
ALTER TABLE redemptions_pu_declaration
    ADD CONSTRAINT redemptions_pud_evidence_chk CHECK (evidence_reference ~ '[^[:space:]]');
"""
CHECKS_REVERSE = """
ALTER TABLE redemptions_pu_declaration DROP CONSTRAINT redemptions_pud_evidence_chk;
ALTER TABLE redemptions_pu_item DROP CONSTRAINT redemptions_pui_reason_chk;
ALTER TABLE redemptions_pu_obligation DROP CONSTRAINT redemptions_puo_reasons_chk;
"""


def _no_truncate(table):
    forward = f"""
CREATE FUNCTION {table}_no_truncate() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '{table} rows cannot be truncated' {RAISE};
END $$;
CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON {table}
    FOR EACH STATEMENT EXECUTE FUNCTION {table}_no_truncate();
"""
    reverse = f"""
DROP TRIGGER {table}_no_truncate ON {table};
DROP FUNCTION {table}_no_truncate();
"""
    return forward, reverse


OBLIGATION_FORWARD = f"""
CREATE FUNCTION redemptions_pu_obligation_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'redemptions_pu_obligation rows cannot be deleted' {RAISE};
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'OPEN' THEN
            RAISE EXCEPTION 'a portfolio update obligation starts as OPEN' {RAISE};
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.client_id IS DISTINCT FROM OLD.client_id OR NEW.kind IS DISTINCT FROM OLD.kind
       OR NEW.opened_at IS DISTINCT FROM OLD.opened_at THEN
        RAISE EXCEPTION 'redemptions_pu_obligation identity columns are immutable' {RAISE};
    END IF;
    IF OLD.status IN ('RESOLVED', 'CANCELLED') THEN
        RAISE EXCEPTION 'a % portfolio update obligation is final', OLD.status {RAISE};
    END IF;
    IF NEW.status <> OLD.status AND NOT (
           (OLD.status = 'OPEN' AND NEW.status IN ('UNABLE', 'RESOLVED', 'CANCELLED'))
        OR (OLD.status = 'UNABLE' AND NEW.status IN ('OPEN', 'RESOLVED', 'CANCELLED'))) THEN
        RAISE EXCEPTION 'obligation cannot move from % to %', OLD.status, NEW.status {RAISE};
    END IF;
    IF NEW.status IN ('RESOLVED', 'CANCELLED') THEN
        -- Serialise with a concurrent item insert (which locks this row FOR UPDATE): wait for it to
        -- commit, so the checks below see its item; or make it wait, so it sees a closed obligation.
        PERFORM 1 FROM redemptions_pu_obligation WHERE id = OLD.id FOR UPDATE;
    END IF;
    IF NEW.status = 'RESOLVED' AND (
           NOT EXISTS (SELECT 1 FROM redemptions_pu_item
                       WHERE obligation_id = OLD.id AND status = 'COVERED')
           OR EXISTS (SELECT 1 FROM redemptions_pu_item
                      WHERE obligation_id = OLD.id AND status = 'PENDING')) THEN
        RAISE EXCEPTION 'an obligation is resolved only when an item is covered and none is pending'
            {RAISE};
    END IF;
    IF NEW.status = 'CANCELLED' AND EXISTS (
           SELECT 1 FROM redemptions_pu_item
           WHERE obligation_id = OLD.id AND status IN ('PENDING', 'COVERED')) THEN
        RAISE EXCEPTION 'an obligation with a pending or covered item cannot be cancelled' {RAISE};
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER redemptions_pu_obligation_guard
    BEFORE INSERT OR UPDATE OR DELETE ON redemptions_pu_obligation
    FOR EACH ROW EXECUTE FUNCTION redemptions_pu_obligation_guard();
"""
OBLIGATION_REVERSE = """
DROP TRIGGER redemptions_pu_obligation_guard ON redemptions_pu_obligation;
DROP FUNCTION redemptions_pu_obligation_guard();
"""

ITEM_FORWARD = f"""
CREATE FUNCTION redemptions_pu_item_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    ob_status text;
    ob_kind text;
    ob_client bigint;
    ex_request bigint;
    ex_amount numeric;
    ex_date date;
    ex_reference text;
    ex_status text;
    ex_verified timestamptz;
    ex_voided timestamptz;
    rq_client bigint;
    rq_rm bigint;
    rq_product bigint;
    orig_execution bigint;
    orig_kind text;
    orig_status text;
    review_client bigint;
    review_status text;
    latest_id bigint;
    latest_submitted timestamptz;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'redemptions_pu_item rows cannot be deleted' {RAISE};
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'PENDING' THEN
            RAISE EXCEPTION 'a portfolio update item starts as PENDING' {RAISE};
        END IF;
        SELECT status, kind, client_id INTO ob_status, ob_kind, ob_client
        FROM redemptions_pu_obligation WHERE id = NEW.obligation_id FOR UPDATE;
        IF NOT FOUND OR ob_status NOT IN ('OPEN', 'UNABLE') THEN
            RAISE EXCEPTION 'an item can be added only to an OPEN or UNABLE obligation' {RAISE};
        END IF;
        IF ob_kind <> NEW.kind THEN
            RAISE EXCEPTION 'the item kind must match its obligation kind' {RAISE};
        END IF;
        SELECT request_id, amount, execution_date, reference, status, verified_at, voided_at
        INTO ex_request, ex_amount, ex_date, ex_reference, ex_status, ex_verified, ex_voided
        FROM redemptions_execution WHERE id = NEW.execution_id;
        IF NOT FOUND OR ex_request <> NEW.request_id THEN
            RAISE EXCEPTION 'the item request must be the request of its execution' {RAISE};
        END IF;
        SELECT client_id, rm_id, product_category_id INTO rq_client, rq_rm, rq_product
        FROM redemptions_request WHERE id = NEW.request_id;
        IF rq_client <> ob_client THEN
            RAISE EXCEPTION 'the item must belong to the client of its obligation' {RAISE};
        END IF;
        IF NEW.amount <> ex_amount OR NEW.execution_date <> ex_date
           OR NEW.reference <> ex_reference OR NEW.verified_at IS DISTINCT FROM ex_verified THEN
            RAISE EXCEPTION 'the item must copy the amount, date, reference and verification time of its execution'
                {RAISE};
        END IF;
        IF NEW.frozen_rm_id <> rq_rm OR NEW.product_category_id <> rq_product THEN
            RAISE EXCEPTION 'the item must keep the frozen RM and product of its request' {RAISE};
        END IF;
        IF NEW.kind = 'REDEMPTION_UPDATE' AND ex_status <> 'VERIFIED' THEN
            RAISE EXCEPTION 'a redemption item needs a VERIFIED execution' {RAISE};
        END IF;
        IF NEW.kind = 'REDEMPTION_UPDATE' AND NEW.basis_at IS DISTINCT FROM ex_verified THEN
            RAISE EXCEPTION 'the basis time of a redemption item is the verification time of its execution'
                {RAISE};
        END IF;
        IF NEW.kind = 'CORRECTION' AND NEW.basis_at IS DISTINCT FROM ex_voided THEN
            RAISE EXCEPTION 'the basis time of a correction item is the void time of its execution'
                {RAISE};
        END IF;
        IF NEW.kind = 'CORRECTION' THEN
            IF ex_status <> 'VOIDED' THEN
                RAISE EXCEPTION 'a correction item needs a VOIDED execution' {RAISE};
            END IF;
            SELECT execution_id, kind, status INTO orig_execution, orig_kind, orig_status
            FROM redemptions_pu_item WHERE id = NEW.original_item_id;
            IF NOT FOUND OR orig_execution <> NEW.execution_id
               OR orig_kind <> 'REDEMPTION_UPDATE' OR orig_status <> 'COVERED' THEN
                RAISE EXCEPTION 'a correction item refers to the COVERED redemption item of the same execution'
                    {RAISE};
            END IF;
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.obligation_id IS DISTINCT FROM OLD.obligation_id OR NEW.kind IS DISTINCT FROM OLD.kind
       OR NEW.execution_id IS DISTINCT FROM OLD.execution_id
       OR NEW.request_id IS DISTINCT FROM OLD.request_id
       OR NEW.product_category_id IS DISTINCT FROM OLD.product_category_id
       OR NEW.amount IS DISTINCT FROM OLD.amount
       OR NEW.execution_date IS DISTINCT FROM OLD.execution_date
       OR NEW.reference IS DISTINCT FROM OLD.reference
       OR NEW.verified_at IS DISTINCT FROM OLD.verified_at
       OR NEW.basis_at IS DISTINCT FROM OLD.basis_at
       OR NEW.frozen_rm_id IS DISTINCT FROM OLD.frozen_rm_id
       OR NEW.original_item_id IS DISTINCT FROM OLD.original_item_id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'redemptions_pu_item identity columns are immutable' {RAISE};
    END IF;
    IF OLD.kind = 'CORRECTION' AND NEW.void_reason IS DISTINCT FROM OLD.void_reason THEN
        RAISE EXCEPTION 'the void reason of a correction item is immutable' {RAISE};
    END IF;
    IF OLD.status <> 'PENDING' THEN
        IF NEW.status IS DISTINCT FROM OLD.status
           OR NEW.covered_by_review_id IS DISTINCT FROM OLD.covered_by_review_id
           OR NEW.covered_at IS DISTINCT FROM OLD.covered_at
           OR NEW.voided_at IS DISTINCT FROM OLD.voided_at
           OR NEW.void_reason IS DISTINCT FROM OLD.void_reason THEN
            RAISE EXCEPTION 'a % portfolio update item is final', OLD.status {RAISE};
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.status = 'COVERED' THEN
        SELECT status INTO ex_status FROM redemptions_execution WHERE id = OLD.execution_id;
        IF OLD.kind = 'REDEMPTION_UPDATE' AND ex_status <> 'VERIFIED' THEN
            RAISE EXCEPTION 'an item is covered only while its execution is VERIFIED' {RAISE};
        END IF;
        IF OLD.kind = 'CORRECTION' AND ex_status <> 'VOIDED' THEN
            RAISE EXCEPTION 'a correction item is covered only while its execution is VOIDED'
                {RAISE};
        END IF;
        SELECT client_id INTO ob_client FROM redemptions_pu_obligation WHERE id = OLD.obligation_id;
        SELECT client_id, status INTO review_client, review_status
        FROM clients_portfolio_review WHERE id = NEW.covered_by_review_id;
        IF review_client IS DISTINCT FROM ob_client THEN
            RAISE EXCEPTION 'an item is covered only by a review of the same client' {RAISE};
        END IF;
        IF review_status IS DISTINCT FROM 'APPROVED' THEN
            RAISE EXCEPTION 'an item is covered only by an APPROVED review' {RAISE};
        END IF;
        SELECT id, submitted_at INTO latest_id, latest_submitted
        FROM clients_portfolio_review_revision
        WHERE review_id = NEW.covered_by_review_id AND status = 'SUBMITTED'
        ORDER BY number DESC LIMIT 1;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'the review has no submitted revision' {RAISE};
        END IF;
        IF NOT EXISTS (SELECT 1 FROM redemptions_pu_declaration
                       WHERE item_id = OLD.id AND revision_id = latest_id) THEN
            RAISE EXCEPTION 'the latest submitted revision does not declare this item' {RAISE};
        END IF;
        IF NOT EXISTS (SELECT 1 FROM redemptions_pu_declaration
                       WHERE item_id = OLD.id AND revision_id = latest_id
                         AND evidence_reference ~ '[^[:space:]]') THEN
            RAISE EXCEPTION 'the declaration of this item has no evidence reference' {RAISE};
        END IF;
        IF latest_submitted IS NULL OR latest_submitted <= OLD.basis_at THEN
            RAISE EXCEPTION 'the revision was not submitted strictly after the redemption (or its void)'
                {RAISE};
        END IF;
    ELSIF NEW.status = 'VOIDED' THEN
        IF OLD.kind <> 'REDEMPTION_UPDATE' THEN
            RAISE EXCEPTION 'only a redemption item can be voided' {RAISE};
        END IF;
        SELECT status INTO ex_status FROM redemptions_execution WHERE id = OLD.execution_id;
        IF ex_status <> 'VOIDED' THEN
            RAISE EXCEPTION 'an item is voided only after its execution was voided' {RAISE};
        END IF;
    ELSIF NEW.status <> 'PENDING' THEN
        RAISE EXCEPTION 'item cannot move from % to %', OLD.status, NEW.status {RAISE};
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER redemptions_pu_item_guard BEFORE INSERT OR UPDATE OR DELETE ON redemptions_pu_item
    FOR EACH ROW EXECUTE FUNCTION redemptions_pu_item_guard();
"""
ITEM_REVERSE = """
DROP TRIGGER redemptions_pu_item_guard ON redemptions_pu_item;
DROP FUNCTION redemptions_pu_item_guard();
"""

DECLARATION_FORWARD = f"""
CREATE FUNCTION redemptions_pu_declaration_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    rev_status text;
    rev_client bigint;
    item_status text;
    ob_client bigint;
BEGIN
    IF TG_OP = 'DELETE' THEN
        SELECT status INTO rev_status FROM clients_portfolio_review_revision
        WHERE id = OLD.revision_id;
        IF rev_status IS DISTINCT FROM 'DRAFT' THEN
            RAISE EXCEPTION 'a declaration of a submitted revision cannot be deleted' {RAISE};
        END IF;
        RETURN OLD;
    END IF;
    IF TG_OP = 'INSERT' THEN
        SELECT r.status, v.client_id INTO rev_status, rev_client
        FROM clients_portfolio_review_revision r
        JOIN clients_portfolio_review v ON v.id = r.review_id
        WHERE r.id = NEW.revision_id FOR SHARE OF r;
        IF NOT FOUND OR rev_status <> 'DRAFT' THEN
            RAISE EXCEPTION 'items are declared only on a DRAFT revision' {RAISE};
        END IF;
        SELECT i.status, o.client_id INTO item_status, ob_client
        FROM redemptions_pu_item i
        JOIN redemptions_pu_obligation o ON o.id = i.obligation_id
        WHERE i.id = NEW.item_id;
        IF NOT FOUND OR item_status <> 'PENDING' THEN
            RAISE EXCEPTION 'only a PENDING item can be declared' {RAISE};
        END IF;
        IF ob_client <> rev_client THEN
            RAISE EXCEPTION 'the item and the revision must belong to the same client' {RAISE};
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.item_id IS DISTINCT FROM OLD.item_id OR NEW.revision_id IS DISTINCT FROM OLD.revision_id
       OR NEW.declared_by_id IS DISTINCT FROM OLD.declared_by_id
       OR NEW.declared_at IS DISTINCT FROM OLD.declared_at THEN
        RAISE EXCEPTION 'redemptions_pu_declaration identity columns are immutable' {RAISE};
    END IF;
    SELECT status INTO rev_status FROM clients_portfolio_review_revision WHERE id = OLD.revision_id;
    IF rev_status IS DISTINCT FROM 'DRAFT' THEN
        RAISE EXCEPTION 'a declaration of a submitted revision is immutable' {RAISE};
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER redemptions_pu_declaration_guard
    BEFORE INSERT OR UPDATE OR DELETE ON redemptions_pu_declaration
    FOR EACH ROW EXECUTE FUNCTION redemptions_pu_declaration_guard();
"""
DECLARATION_REVERSE = """
DROP TRIGGER redemptions_pu_declaration_guard ON redemptions_pu_declaration;
DROP FUNCTION redemptions_pu_declaration_guard();
"""


def refuse_reverse_with_data(apps, schema_editor):
    if apps.get_model("redemptions", "PortfolioUpdateObligation").objects.exists():
        raise RuntimeError(
            "redemptions 0004 cannot be reversed: portfolio update obligations exist. Nothing "
            "was changed. Fix forward, or restore a backup."
        )


OPERATIONS_TAIL = [
    migrations.RunSQL(CHECKS, CHECKS_REVERSE),
    migrations.RunSQL(*_append_only("redemptions_pu_event")),
    migrations.RunSQL(OBLIGATION_FORWARD, OBLIGATION_REVERSE),
    migrations.RunSQL(*_no_truncate("redemptions_pu_obligation")),
    migrations.RunSQL(ITEM_FORWARD, ITEM_REVERSE),
    migrations.RunSQL(*_no_truncate("redemptions_pu_item")),
    migrations.RunSQL(DECLARATION_FORWARD, DECLARATION_REVERSE),
    migrations.RunSQL(*_no_truncate("redemptions_pu_declaration")),
    migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_data),
]


class Migration(migrations.Migration):

    dependencies = [
        ("clients", "0007_admin_only_portfolio_review"),
        ("crm", "0005_rm_schedule"),
        ("org", "0006_employee_date_of_leaving"),
        ("redemptions", "0003_execution_integrity"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="PortfolioUpdateObligation",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            (
                                "REDEMPTION_UPDATE",
                                "Portfolio update after a verified redemption",
                            ),
                            (
                                "CORRECTION",
                                "Correction after a covered redemption was voided",
                            ),
                        ],
                        max_length=20,
                    ),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("OPEN", "Open"),
                            ("UNABLE", "Unable to assess (follow-up set)"),
                            ("RESOLVED", "Resolved"),
                            ("CANCELLED", "Cancelled"),
                        ],
                        default="OPEN",
                        max_length=10,
                    ),
                ),
                ("unable_reason", models.TextField(blank=True, default="")),
                ("next_followup_on", models.DateField(blank=True, null=True)),
                ("cancel_reason", models.TextField(blank=True, default="")),
                ("opened_at", models.DateTimeField(auto_now_add=True)),
                ("closed_at", models.DateTimeField(blank=True, null=True)),
                ("version", models.PositiveIntegerField(default=1)),
                (
                    "client",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="portfolio_update_obligations",
                        to="clients.client",
                    ),
                ),
                (
                    "responsible_rm",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="org.employee",
                    ),
                ),
            ],
            options={
                "db_table": "redemptions_pu_obligation",
                "ordering": ["-opened_at", "-id"],
                "default_permissions": (),
            },
        ),
        migrations.CreateModel(
            name="PortfolioUpdateItem",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            (
                                "REDEMPTION_UPDATE",
                                "Portfolio update after a verified redemption",
                            ),
                            (
                                "CORRECTION",
                                "Correction after a covered redemption was voided",
                            ),
                        ],
                        max_length=20,
                    ),
                ),
                ("amount", models.DecimalField(decimal_places=2, max_digits=18)),
                ("execution_date", models.DateField()),
                ("reference", models.CharField(max_length=60)),
                ("verified_at", models.DateTimeField()),
                ("basis_at", models.DateTimeField()),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("PENDING", "Pending a covering review"),
                            ("COVERED", "Covered by an approved review"),
                            ("VOIDED", "Voided before it was covered"),
                        ],
                        default="PENDING",
                        max_length=10,
                    ),
                ),
                ("covered_at", models.DateTimeField(blank=True, null=True)),
                ("voided_at", models.DateTimeField(blank=True, null=True)),
                ("void_reason", models.TextField(blank=True, default="")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("version", models.PositiveIntegerField(default=1)),
                (
                    "covered_by_review",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="clients.portfolioreview",
                    ),
                ),
                (
                    "execution",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="portfolio_update_items",
                        to="redemptions.redemptionexecution",
                    ),
                ),
                (
                    "frozen_rm",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="org.employee",
                    ),
                ),
                (
                    "original_item",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="corrections",
                        to="redemptions.portfolioupdateitem",
                    ),
                ),
                (
                    "product_category",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="crm.productcategory",
                    ),
                ),
                (
                    "request",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="portfolio_update_items",
                        to="redemptions.redemptionrequest",
                    ),
                ),
                (
                    "obligation",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="items",
                        to="redemptions.portfolioupdateobligation",
                    ),
                ),
            ],
            options={
                "db_table": "redemptions_pu_item",
                "ordering": ["verified_at", "id"],
                "default_permissions": (),
            },
        ),
        migrations.CreateModel(
            name="PortfolioUpdateEvent",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("action", models.CharField(max_length=40)),
                (
                    "from_status",
                    models.CharField(blank=True, default="", max_length=10),
                ),
                ("to_status", models.CharField(blank=True, default="", max_length=10)),
                ("reason", models.TextField(blank=True, default="")),
                ("reference", models.CharField(blank=True, default="", max_length=300)),
                ("stage_key", models.CharField(blank=True, default="", max_length=60)),
                ("details", models.JSONField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "actor",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "item",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="redemptions.portfolioupdateitem",
                    ),
                ),
                (
                    "obligation",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="events",
                        to="redemptions.portfolioupdateobligation",
                    ),
                ),
            ],
            options={
                "db_table": "redemptions_pu_event",
                "ordering": ["created_at", "id"],
                "default_permissions": (),
            },
        ),
        migrations.CreateModel(
            name="PortfolioUpdateItemDeclaration",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("evidence_reference", models.CharField(max_length=500)),
                ("declared_at", models.DateTimeField(auto_now_add=True)),
                (
                    "declared_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "item",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="declarations",
                        to="redemptions.portfolioupdateitem",
                    ),
                ),
                (
                    "revision",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="clients.portfolioreviewrevision",
                    ),
                ),
            ],
            options={
                "db_table": "redemptions_pu_declaration",
                "ordering": ["declared_at", "id"],
                "default_permissions": (),
                "constraints": [
                    models.UniqueConstraint(
                        fields=("item", "revision"),
                        name="redemptions_pud_item_revision_unique",
                    )
                ],
            },
        ),
        migrations.AddIndex(
            model_name="portfolioupdateobligation",
            index=models.Index(
                fields=["client", "status"], name="redemptions_puo_client_idx"
            ),
        ),
        migrations.AddIndex(
            model_name="portfolioupdateobligation",
            index=models.Index(
                fields=["responsible_rm", "status"], name="redemptions_puo_rm_idx"
            ),
        ),
        migrations.AddIndex(
            model_name="portfolioupdateobligation",
            index=models.Index(
                fields=["status", "next_followup_on"], name="redemptions_puo_follow_idx"
            ),
        ),
        migrations.AddConstraint(
            model_name="portfolioupdateobligation",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status__in", ["OPEN", "UNABLE"])),
                fields=("client", "kind"),
                name="redemptions_puo_one_open_per_kind",
            ),
        ),
        migrations.AddConstraint(
            model_name="portfolioupdateobligation",
            constraint=models.CheckConstraint(
                condition=models.Q(("kind__in", ["REDEMPTION_UPDATE", "CORRECTION"])),
                name="redemptions_puo_kind_chk",
            ),
        ),
        migrations.AddConstraint(
            model_name="portfolioupdateobligation",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("status__in", ["OPEN", "UNABLE", "RESOLVED", "CANCELLED"])
                ),
                name="redemptions_puo_status_chk",
            ),
        ),
        migrations.AddConstraint(
            model_name="portfolioupdateobligation",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("status", "UNABLE"), _negated=True),
                    models.Q(
                        models.Q(("unable_reason", ""), _negated=True),
                        ("next_followup_on__isnull", False),
                    ),
                    _connector="OR",
                ),
                name="redemptions_puo_unable_chk",
            ),
        ),
        migrations.AddConstraint(
            model_name="portfolioupdateobligation",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("status", "CANCELLED"), _negated=True),
                    models.Q(("cancel_reason", ""), _negated=True),
                    _connector="OR",
                ),
                name="redemptions_puo_cancelled_chk",
            ),
        ),
        migrations.AddConstraint(
            model_name="portfolioupdateobligation",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("closed_at__isnull", True), ("status__in", ["OPEN", "UNABLE"])
                    ),
                    models.Q(
                        ("closed_at__isnull", False),
                        ("status__in", ["RESOLVED", "CANCELLED"]),
                    ),
                    _connector="OR",
                ),
                name="redemptions_puo_closed_chk",
            ),
        ),
        migrations.AddIndex(
            model_name="portfolioupdateitem",
            index=models.Index(
                fields=["obligation", "status"], name="redemptions_pui_obl_idx"
            ),
        ),
        migrations.AddIndex(
            model_name="portfolioupdateitem",
            index=models.Index(fields=["request"], name="redemptions_pui_request_idx"),
        ),
        migrations.AddConstraint(
            model_name="portfolioupdateitem",
            constraint=models.UniqueConstraint(
                fields=("execution", "kind"), name="redemptions_pui_one_per_execution"
            ),
        ),
        migrations.AddConstraint(
            model_name="portfolioupdateitem",
            constraint=models.CheckConstraint(
                condition=models.Q(("kind__in", ["REDEMPTION_UPDATE", "CORRECTION"])),
                name="redemptions_pui_kind_chk",
            ),
        ),
        migrations.AddConstraint(
            model_name="portfolioupdateitem",
            constraint=models.CheckConstraint(
                condition=models.Q(("status__in", ["PENDING", "COVERED", "VOIDED"])),
                name="redemptions_pui_status_chk",
            ),
        ),
        migrations.AddConstraint(
            model_name="portfolioupdateitem",
            constraint=models.CheckConstraint(
                condition=models.Q(("amount__gt", 0)), name="redemptions_pui_amount_chk"
            ),
        ),
        migrations.AddConstraint(
            model_name="portfolioupdateitem",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("kind", "REDEMPTION_UPDATE"), ("original_item__isnull", True)
                    ),
                    models.Q(
                        ("kind", "CORRECTION"),
                        ("original_item__isnull", False),
                        models.Q(("void_reason", ""), _negated=True),
                        models.Q(("status", "VOIDED"), _negated=True),
                    ),
                    _connector="OR",
                ),
                name="redemptions_pui_correction_chk",
            ),
        ),
        migrations.AddConstraint(
            model_name="portfolioupdateitem",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("covered_at__isnull", False),
                        ("covered_by_review__isnull", False),
                        ("status", "COVERED"),
                    ),
                    models.Q(
                        models.Q(("status", "COVERED"), _negated=True),
                        ("covered_at__isnull", True),
                        ("covered_by_review__isnull", True),
                    ),
                    _connector="OR",
                ),
                name="redemptions_pui_covered_chk",
            ),
        ),
        migrations.AddConstraint(
            model_name="portfolioupdateitem",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("status", "VOIDED"),
                        ("voided_at__isnull", False),
                        models.Q(("void_reason", ""), _negated=True),
                    ),
                    models.Q(
                        models.Q(("status", "VOIDED"), _negated=True),
                        ("voided_at__isnull", True),
                    ),
                    _connector="OR",
                ),
                name="redemptions_pui_voided_chk",
            ),
        ),
        migrations.AddIndex(
            model_name="portfolioupdateevent",
            index=models.Index(
                fields=["obligation", "created_at"], name="redemptions_pue_obl_idx"
            ),
        ),
        migrations.AddConstraint(
            model_name="portfolioupdateevent",
            constraint=models.UniqueConstraint(
                condition=models.Q(("stage_key", ""), _negated=True),
                fields=("obligation", "stage_key"),
                name="redemptions_pue_stage_unique",
            ),
        ),
    ] + OPERATIONS_TAIL
