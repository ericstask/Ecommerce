import logging
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from catalog.batch_listing import resolve_supplier_listing_for_batch
from catalog.manifest_storage import calculate_file_hash
from catalog.models import (
    CatalogBatch,
    CatalogItemIdentifier,
    RawCatalogItem,
    SupplierListing,
)
from catalog.importers.registry import IMPORTERS

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Import a supplier manifest"

    def add_arguments(self, parser):
        parser.add_argument(
            "supplier",
            help="Supplier importer to use",
        )

        parser.add_argument(
            "file",
            help="Manifest to import",
        )

        parser.add_argument(
            "--listing-id",
            type=int,
            help="SupplierListing ID to associate with this import batch",
        )

    def handle(self, *args, **options):
        file = options["file"]
        supplier = options["supplier"]
        listing_id = options.get("listing_id")

        if supplier not in IMPORTERS:
            logger.error(
                "Unknown supplier requested for manifest import: %s",
                supplier,
                extra={"supplier": supplier, "file": file},
            )
            raise CommandError(
                f"Unknown supplier '{supplier}'. "
                f"Available suppliers: {', '.join(IMPORTERS)}",
            )

        config = IMPORTERS[supplier]

        supplier_listing = None
        if listing_id is not None:
            try:
                supplier_listing = SupplierListing.objects.get(pk=listing_id)
            except SupplierListing.DoesNotExist:
                raise CommandError(
                    f"SupplierListing with id={listing_id} does not exist.",
                )

            if supplier_listing.supplier_key != supplier:
                raise CommandError(
                    f"SupplierListing {listing_id} belongs to "
                    f"'{supplier_listing.supplier_key}', not '{supplier}'.",
                )

        logger.info(
            "Starting manifest import for supplier=%s file=%s",
            supplier,
            file,
            extra={"supplier": supplier, "file": file},
        )

        file_hash = calculate_file_hash(file)
        batch = CatalogBatch(
            supplier_listing=supplier_listing,
            source_distributor=config["name"],
            source_file=file,
            file_hash=file_hash,
        )
        if supplier_listing is None:
            supplier_listing = resolve_supplier_listing_for_batch(batch)
            batch.supplier_listing = supplier_listing

        batch.save()

        importer = config["importer"]()

        imported = 0
        skipped = 0

        for item in importer.parse(file):
            try:
                # Identifiers are stored separately from RawCatalogItem fields.
                identifiers = item.pop("identifiers", [])
                raw_item = RawCatalogItem.objects.create(
                    catalog_batch=batch,
                    **item,
                )

                for identifier in identifiers:
                    CatalogItemIdentifier.objects.create(
                        catalog_item=raw_item,
                        identifier_type=identifier["type"],
                        value=identifier["value"],
                    )

                imported += 1

            except Exception:
                skipped += 1
                logger.warning(
                    "Skipped manifest row during import",
                    exc_info=True,
                    extra={
                        "supplier": supplier,
                        "batch_id": batch.id,
                        "file": file,
                    },
                )

        logger.info(
            "Manifest import complete: imported=%s skipped=%s batch_id=%s",
            imported,
            skipped,
            batch.id,
            extra={
                "supplier": supplier,
                "batch_id": batch.id,
                "file": file,
                "file_hash": batch.file_hash,
                "imported": imported,
                "skipped": skipped,
            },
        )

        self.stdout.write("")
        self.stdout.write("=" * 41)
        self.stdout.write(f"Supplier: {batch.source_distributor}")
        self.stdout.write(f"File: {Path(file).name}")
        self.stdout.write(f"Batch ID: {batch.id}")
        self.stdout.write(f"Hash: {batch.file_hash[:12]}")
        self.stdout.write("")
        self.stdout.write(f"Rows imported: {imported}")
        self.stdout.write(f"Rows skipped: {skipped}")
        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("Done."))
        self.stdout.write("=" * 41)
