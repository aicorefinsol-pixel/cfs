"""N3 (27 Oct 2026): a REJECTED portfolio review must keep its decision remarks (D-21; the
service has always required them). Database-enforced from here on.

Preflight: the migration first counts existing REJECTED reviews with empty remarks. If any exist
it STOPS with that count and changes nothing (decided reviews are also frozen by the 0003
trigger, so they could not be rewritten anyway). Review them (read-only):
    SELECT id FROM clients_portfolio_review WHERE status = 'REJECTED' AND decision_remarks = '';
Reverse: drops the constraint only.
"""

from django.db import migrations, models


def preflight(apps, schema_editor):
    Review = apps.get_model("clients", "PortfolioReview")
    bad = Review.objects.filter(status="REJECTED", decision_remarks="").count()
    if bad:
        raise RuntimeError(
            f"clients 0004: {bad} rejected portfolio review(s) have no remarks. Nothing was "
            "changed. Record the reasons with the business owner before migrating."
        )


class Migration(migrations.Migration):
    dependencies = [("clients", "0003_review_decision_guard")]

    operations = [
        migrations.RunPython(preflight, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="portfolioreview",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("status", "REJECTED"), _negated=True),
                    models.Q(("decision_remarks", ""), _negated=True),
                    _connector="OR",
                ),
                name="clients_review_rejected_remarks_chk",
            ),
        ),
    ]
