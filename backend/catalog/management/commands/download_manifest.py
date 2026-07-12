import logging

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from catalog.importers.registry import IMPORTERS
from catalog.services.download_manifest import ManifestDownloadService

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Download supplier manifests for active listings"

    def add_arguments(self, parser):
        parser.add_argument(
            "supplier",
            help="Supplier key to download manifests for",
        )
        parser.add_argument(
            "--listing-id",
            type=int,
            help="Download manifest for a single SupplierListing ID",
        )
        parser.add_argument(
            "--external-id",
            help="Download manifest for a single supplier external ID",
        )
        parser.add_argument(
            "--include-inactive",
            action="store_true",
            help="Include inactive listings",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Re-download even when the local file hash is unchanged",
        )
        parser.add_argument(
            "--import",
            action="store_true",
            help="Import each downloaded manifest after download",
        )

    def handle(self, *args, **options):
        supplier = options["supplier"]

        if supplier not in IMPORTERS:
            raise CommandError(
                f"Unknown supplier '{supplier}'. "
                f"Available suppliers: {', '.join(IMPORTERS)}",
            )

        logger.info(
            "Starting manifest download for supplier=%s listing_id=%s "
            "external_id=%s force=%s import=%s",
            supplier,
            options["listing_id"],
            options["external_id"],
            options["force"],
            options["import"],
            extra={
                "supplier_key": supplier,
                "listing_id": options["listing_id"],
                "external_id": options["external_id"],
                "force": options["force"],
                "import_after_download": options["import"],
            },
        )

        service = ManifestDownloadService()
        results = service.download_supplier(
            supplier,
            listing_id=options["listing_id"],
            external_id=options["external_id"],
            active_only=not options["include_inactive"],
            force=options["force"],
        )

        imported = 0
        if options["import"]:
            # Chain into import_manifest for each successfully downloaded file.
            for download in results["downloads"]:
                if download["status"] not in {"downloaded", "skipped"}:
                    continue

                call_command(
                    "import_manifest",
                    supplier,
                    download["path"],
                    listing_id=download["listing_id"],
                )
                imported += 1

        self.stdout.write("")
        self.stdout.write("=" * 41)
        self.stdout.write(f"Supplier: {IMPORTERS[supplier]['name']}")
        self.stdout.write(f"Listings processed: {results['total']}")
        self.stdout.write(f"Downloaded: {results['downloaded']}")
        self.stdout.write(f"Skipped: {results['skipped']}")
        self.stdout.write(f"Failed: {results['failed']}")
        self.stdout.write(f"No manifest URL: {results['no_manifest_url']}")
        if options["import"]:
            self.stdout.write(f"Imported: {imported}")
        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("Done."))
        self.stdout.write("=" * 41)
