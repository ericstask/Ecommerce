import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="CatalogBatchLotScore",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("marketplace", models.CharField(choices=[("ebay", "eBay")], max_length=20)),
                ("scored_at", models.DateTimeField()),
                ("lot_score", models.DecimalField(blank=True, decimal_places=2, max_digits=6, null=True)),
                ("composite_lot_score", models.DecimalField(blank=True, decimal_places=2, max_digits=6, null=True)),
                ("total_items", models.PositiveIntegerField()),
                ("scorable_items", models.PositiveIntegerField()),
                ("skipped_items", models.PositiveIntegerField()),
                ("total_units", models.PositiveIntegerField(default=0)),
                ("supplier_listing_id", models.PositiveIntegerField(blank=True, null=True)),
                ("lot_metrics", models.JSONField()),
                ("item_results", models.JSONField()),
                (
                    "batch",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="lot_scores",
                        to="catalog.catalogbatch",
                    ),
                ),
            ],
            options={
                "ordering": ["-scored_at"],
                "indexes": [
                    models.Index(
                        fields=["batch", "marketplace", "-scored_at"],
                        name="catalog_cat_batch_i_6d0f0d_idx",
                    ),
                ],
            },
        ),
    ]
