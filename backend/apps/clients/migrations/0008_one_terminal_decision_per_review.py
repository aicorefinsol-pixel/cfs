"""Release B (D4): a portfolio review has at most ONE terminal decision (APPROVE or REJECT).

- Adds a partial UNIQUE index (clients_decision_one_terminal_per_review) on
  clients_portfolio_review_decision (review_id) WHERE action IN ('APPROVE', 'REJECT'). RETURN and
  RECOMMEND rows (including the historical BOSS-stage ones) are not terminal and stay unlimited.
  The service keeps its row lock (select_for_update); the index is the database backstop for
  concurrent requests and direct SQL / ORM writes. The append-only decision trigger is untouched.
- READ-ONLY PRECHECK, run first: if any review already has more than one terminal decision the
  migration stops with the review ids BEFORE anything is created; no decision is deleted,
  rewritten or merged - the owner resolves such data deliberately.
Reverse: drops only that index (no data is touched).
"""

from django.db import migrations, models
from django.db.models import Count

TERMINAL_ACTIONS = ["APPROVE", "REJECT"]


def duplicate_terminal_reviews(Decision):
    """Read-only: [(review_id, terminal_decision_count)] for reviews with more than one."""
    rows = (Decision.objects.filter(action__in=TERMINAL_ACTIONS)
            .values("review_id").annotate(n=Count("id")).filter(n__gt=1).order_by("review_id"))
    return [(row["review_id"], row["n"]) for row in rows]


def precheck(apps, schema_editor):
    duplicates = duplicate_terminal_reviews(apps.get_model("clients", "PortfolioReviewDecision"))
    if duplicates:
        listed = ", ".join(f"review {rid} ({n} terminal decisions)" for rid, n in duplicates[:50])
        raise RuntimeError(
            f"clients 0008 precheck: {len(duplicates)} review(s) already have more than one "
            f"terminal (APPROVE / REJECT) decision: {listed}. Nothing was changed. Resolve these "
            "reviews deliberately first; this migration never deletes or rewrites decisions.")


class Migration(migrations.Migration):

    dependencies = [
        ("clients", "0007_admin_only_portfolio_review"),
    ]

    operations = [
        migrations.RunPython(precheck, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="portfolioreviewdecision",
            constraint=models.UniqueConstraint(
                condition=models.Q(("action__in", TERMINAL_ACTIONS)),
                fields=("review",),
                name="clients_decision_one_terminal_per_review",
            ),
        ),
    ]
