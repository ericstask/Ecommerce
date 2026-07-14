import logging

from django.core.management.base import BaseCommand, CommandError

from catalog.models import CatalogBatch, Marketplace
from catalog.presentation import LOT_METRIC_FIELDS, serialize_lot_score_summary
from catalog.services.lot_scoring import LotScoringService

logger = logging.getLogger(__name__)

LOT_METRIC_DISPLAY_FIELDS = (
    ("composite_lot_score", "Composite lot score"),
    *LOT_METRIC_FIELDS,
)


class Command(BaseCommand):
    help = "Score manifest items in a catalog batch using latest market snapshots"

    def add_arguments(self, parser):
        parser.add_argument(
            "--batch-id",
            type=int,
            required=True,
            help="CatalogBatch ID to score",
        )
        parser.add_argument(
            "--marketplace",
            default=Marketplace.EBAY,
            choices=[choice.value for choice in Marketplace],
            help="Marketplace snapshot source (default: ebay)",
        )
        parser.add_argument(
            "--fetch-missing-snapshots",
            action="store_true",
            help="Fetch eBay snapshots for items missing a cached market snapshot",
        )
        parser.add_argument(
            "--show-items",
            action="store_true",
            help="Print per-line item scores",
        )

    def handle(self, *args, **options):
        batch_id = options["batch_id"]
        marketplace = options["marketplace"]
        fetch_missing = options["fetch_missing_snapshots"]
        show_items = options["show_items"]

        if not CatalogBatch.objects.filter(pk=batch_id).exists():
            raise CommandError(f"CatalogBatch {batch_id} does not exist")

        service = LotScoringService()
        result = service.score_and_persist_batch_id(
            batch_id,
            marketplace=marketplace,
            fetch_missing_snapshots=fetch_missing,
        )

        logger.info(
            "Lot score complete for batch_id=%s lot_score=%s scorable=%s skipped=%s",
            batch_id,
            result.get("lot_score"),
            result.get("scorable_items"),
            result.get("skipped_items"),
            extra={
                "batch_id": batch_id,
                "lot_score": str(result.get("lot_score")),
                "scorable_items": result.get("scorable_items"),
                "skipped_items": result.get("skipped_items"),
            },
        )

        self.stdout.write("")
        self.stdout.write("=" * 42)
        self.stdout.write(f"Batch ID: {batch_id}")
        self.stdout.write(f"Marketplace: {marketplace}")
        self.stdout.write(f"Lot score: {result.get('lot_score')}")
        self.stdout.write(
            f"Scorable items: {result.get('scorable_items')} / {result.get('total_items')}",
        )
        self.stdout.write(f"Skipped items: {result.get('skipped_items')}")
        self.stdout.write(f"Weighted units: {result.get('total_units')}")
        if result.get("lot_score_id"):
            self.stdout.write(f"Saved lot score record: {result['lot_score_id']}")

        lot_metrics = result.get("lot_metrics") or {}
        if lot_metrics:
            self.stdout.write("")
            self.stdout.write("Lot metrics:")
            for field, label in LOT_METRIC_DISPLAY_FIELDS:
                value = lot_metrics.get(field)
                if value is None:
                    continue
                self.stdout.write(f"  {label}: {value}")

        self.stdout.write("=" * 42)

        if show_items:
            self.stdout.write("")
            for item in result["items"]:
                if not item.get("scorable"):
                    self.stdout.write(
                        f"  SKIP item={item.get('catalog_item_id')} "
                        f"reason={item.get('reason')}",
                    )
                    continue

                self.stdout.write(
                    f"  item={item.get('catalog_item_id')} "
                    f"qty={item.get('quantity')} "
                    f"raw={item.get('raw_score')} "
                    f"adj={item.get('adjusted_score')} "
                    f"integrity={item.get('data_integrity_multiplier')}",
                )

        self.stdout.write("")
        self.stdout.write("Done.")
        self.stdout.write("")
