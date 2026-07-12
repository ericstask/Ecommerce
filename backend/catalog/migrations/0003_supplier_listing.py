from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0002_supplier_lot"),
    ]

    operations = [
        migrations.RenameModel(
            old_name="SupplierLot",
            new_name="SupplierListing",
        ),
        migrations.RenameField(
            model_name="catalogbatch",
            old_name="supplier_lot",
            new_name="supplier_listing",
        ),
        migrations.RenameField(
            model_name="supplierlisting",
            old_name="lot_url",
            new_name="listing_url",
        ),
        migrations.RemoveConstraint(
            model_name="supplierlisting",
            name="unique_supplier_lot",
        ),
        migrations.AddConstraint(
            model_name="supplierlisting",
            constraint=models.UniqueConstraint(
                fields=["supplier_key", "external_id"],
                name="unique_supplier_listing",
            ),
        ),
    ]
