from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0019_listing_depth"),
    ]

    operations = [
        migrations.AddField(
            model_name="rawcatalogitem",
            name="enrichment_error",
            field=models.TextField(blank=True, null=True),
        ),
    ]
