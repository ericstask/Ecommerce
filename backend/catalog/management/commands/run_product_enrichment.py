import logging

from django.core.management.base import BaseCommand

from catalog.models import EnrichmentStatus, RawCatalogItem
from catalog.services.enrich_product import ProductEnrichmentService

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Run product enrichment for pending catalog items"

    def add_arguments(self, parser):
        parser.add_argument(
            "--batch-id",
            type=int,
            help="Only enrich items from this catalog batch",
        )
        parser.add_argument(
            "--limit",
            type=int,
            help="Maximum number of items to process",
        )
        parser.add_argument(
            "--status",
            default=EnrichmentStatus.PENDING,
            choices=EnrichmentStatus.values,
            help="Only process items with this enrichment status",
        )

    def handle(self, *args, **options):
        queryset = RawCatalogItem.objects.filter(
            enrichment_status=options["status"],
        ).order_by("id")

        if options["batch_id"]:
            queryset = queryset.filter(catalog_batch_id=options["batch_id"])

        if options["limit"]:
            queryset = queryset[: options["limit"]]

        items = list(queryset)
        total = len(items)

        if total == 0:
            logger.info(
                "No catalog items found for enrichment status=%s batch_id=%s limit=%s",
                options["status"],
                options["batch_id"],
                options["limit"],
                extra={
                    "status": options["status"],
                    "batch_id": options["batch_id"],
                    "limit": options["limit"],
                },
            )
            self.stdout.write(self.style.WARNING("No items to enrich."))
            return

        logger.info(
            "Starting product enrichment for %s items status=%s batch_id=%s limit=%s",
            total,
            options["status"],
            options["batch_id"],
            options["limit"],
            extra={
                "total": total,
                "status": options["status"],
                "batch_id": options["batch_id"],
                "limit": options["limit"],
            },
        )

        service = ProductEnrichmentService()
        results = service.enrich_items(items)

        logger.info(
            "Product enrichment complete: matched=%s not_found=%s error=%s total=%s",
            results["matched"],
            results["not_found"],
            results["error"],
            total,
            extra={
                **results,
                "total": total,
                "status": options["status"],
                "batch_id": options["batch_id"],
            },
        )

        self.stdout.write("")
        self.stdout.write("=" * 41)
        self.stdout.write(f"Items processed: {total}")
        self.stdout.write(f"Matched: {results['matched']}")
        self.stdout.write(f"Not found: {results['not_found']}")
        self.stdout.write(f"Errors: {results['error']}")
        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("Done."))
        self.stdout.write("=" * 41)
