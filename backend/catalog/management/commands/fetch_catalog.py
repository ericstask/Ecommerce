import logging

from django.core.management.base import BaseCommand, CommandError

from catalog.fetchers.registry import FETCHERS
from catalog.services.fetch_catalog import CatalogFetchService

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Fetch active supplier listings from external catalog sources"

    def add_arguments(self, parser):
        parser.add_argument(
            "supplier",
            help="Supplier fetcher to use",
        )
        parser.add_argument(
            "--page-size",
            type=int,
            default=40,
            help="Number of listings to request per API page",
        )
        parser.add_argument(
            "--max-pages",
            type=int,
            help="Maximum number of API pages to fetch",
        )

    def handle(self, *args, **options):
        supplier = options["supplier"]

        if supplier not in FETCHERS:
            raise CommandError(
                f"Unknown supplier '{supplier}'. "
                f"Available suppliers: {', '.join(FETCHERS)}",
            )

        logger.info(
            "Starting catalog fetch for supplier=%s page_size=%s max_pages=%s",
            supplier,
            options["page_size"],
            options["max_pages"],
            extra={
                "supplier_key": supplier,
                "page_size": options["page_size"],
                "max_pages": options["max_pages"],
            },
        )

        service = CatalogFetchService()
        results = service.fetch_supplier(
            supplier,
            page_size=options["page_size"],
            max_pages=options["max_pages"],
        )

        self.stdout.write("")
        self.stdout.write("=" * 41)
        self.stdout.write(f"Supplier: {FETCHERS[supplier]['name']}")
        self.stdout.write(f"Listings fetched: {results['total']}")
        self.stdout.write(f"Created: {results['created']}")
        self.stdout.write(f"Updated: {results['updated']}")
        self.stdout.write(f"Deactivated: {results['deactivated']}")
        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("Done."))
        self.stdout.write("=" * 41)
