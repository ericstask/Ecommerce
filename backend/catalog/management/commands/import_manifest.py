import hashlib
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from catalog.models import CatalogBatch, RawCatalogItem
from catalog.importers.registry import IMPORTERS


def calculate_file_hash(file_path):
        sha256 = hashlib.sha256()

        with open(file_path, "rb") as f:
            for chunk in iter(lambda: f.read(8192), b""):
                sha256.update(chunk)

        return sha256.hexdigest()


class Command(BaseCommand):
    help = "Import a supplier manifest"

    def add_arguments(self, parser):
        parser.add_argument(
            "supplier",
            help="Supplier importer to use"
        )

        parser.add_argument(
            "file",
            help="Manifest to import"
        )

    def handle(self, *args, **options):

        file = options["file"]

        supplier = options["supplier"]

        if supplier not in IMPORTERS:
            raise CommandError(
                f"Unknown supplier '{supplier}'. "
                f"Available suppliers: {', '.join(IMPORTERS)}"
            )

        config = IMPORTERS[supplier]

        batch = CatalogBatch.objects.create(
            source_distributor=config["name"],
            source_file=file,
            file_hash=calculate_file_hash(file),
        )

        importer = config["importer"]()

        imported = 0
        skipped = 0

        for item in importer.parse(file):
            try:
                RawCatalogItem.objects.create(
                    catalog_batch=batch,
                    **item
                )
                imported += 1

            except Exception as e:
                skipped += 1
                self.stderr.write(f"Skipped row: {e}")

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