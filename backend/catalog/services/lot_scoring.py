import logging
from decimal import Decimal, ROUND_HALF_UP

from django.utils import timezone

from catalog.batch_listing import resolve_supplier_listing_for_batch
from catalog.lot_score_storage import latest_lot_score_result, persist_lot_score_result
from catalog.market.registry import MARKET_PROVIDERS
from catalog.models import (
    CatalogBatch,
    EnrichmentStatus,
    Marketplace,
    ProductMarketSnapshot,
    RawCatalogItem,
)
from catalog.scoring.item_score import score_catalog_item
from catalog.scoring.lot_metrics import compute_lot_metrics
from catalog.services.market_snapshot import MarketSnapshotService

logger = logging.getLogger(__name__)


class LotScoringService:

    def __init__(self, snapshot_service=None):
        self.snapshot_service = snapshot_service or MarketSnapshotService()

    def score_item(
        self,
        catalog_item,
        *,
        marketplace=Marketplace.EBAY,
        snapshot=None,
        fetch_snapshot=False,
    ):
        if catalog_item.enrichment_status != EnrichmentStatus.MATCHED:
            return {
                "scorable": False,
                "reason": f"ENRICHMENT_{catalog_item.enrichment_status}",
                "catalog_item_id": catalog_item.id,
            }

        if catalog_item.product_id is None:
            return {
                "scorable": False,
                "reason": "NO_PRODUCT",
                "catalog_item_id": catalog_item.id,
            }

        snapshot = snapshot or self._latest_snapshot(
            catalog_item.product_id,
            marketplace,
        )

        if snapshot is None and fetch_snapshot:
            snapshot = self.snapshot_service.snapshot_product(
                catalog_item.product,
                marketplace=marketplace,
            )

        if snapshot is None:
            return {
                "scorable": False,
                "reason": "NO_MARKET_SNAPSHOT",
                "catalog_item_id": catalog_item.id,
                "product_id": catalog_item.product_id,
            }

        result = score_catalog_item(catalog_item, snapshot)
        result["scorable"] = True
        result["marketplace"] = marketplace
        result["quantity"] = catalog_item.quantity
        result["snapshot_metrics"] = {
            "lowest_active_price": snapshot.lowest_active_price,
            "reference_retail_price": snapshot.reference_retail_price,
            "liquidation_saturation_penalty": snapshot.liquidation_saturation_penalty,
        }
        return result

    def score_batch(
        self,
        batch,
        *,
        marketplace=Marketplace.EBAY,
        fetch_missing_snapshots=False,
    ):
        if marketplace not in MARKET_PROVIDERS:
            raise ValueError(
                f"Unknown marketplace '{marketplace}'. "
                f"Available: {', '.join(MARKET_PROVIDERS)}",
            )

        items = list(
            RawCatalogItem.objects.filter(catalog_batch=batch)
            .select_related("product")
            .order_by("id")
        )

        item_results = []
        weighted_total = Decimal("0")
        weight_sum = 0
        scorable_count = 0
        skipped_count = 0

        for catalog_item in items:
            item_result = self.score_item(
                catalog_item,
                marketplace=marketplace,
                fetch_snapshot=fetch_missing_snapshots,
            )
            item_results.append(item_result)

            if not item_result.get("scorable"):
                skipped_count += 1
                continue

            scorable_count += 1
            quantity = max(int(item_result.get("quantity") or 1), 1)
            weighted_total += item_result["adjusted_score"] * Decimal(quantity)
            weight_sum += quantity

        lot_score = None
        if weight_sum > 0:
            lot_score = (weighted_total / Decimal(weight_sum)).quantize(
                Decimal("0.01"),
                rounding=ROUND_HALF_UP,
            )

        supplier_listing = resolve_supplier_listing_for_batch(batch)
        if supplier_listing is None and batch.supplier_listing_id:
            supplier_listing = batch.supplier_listing

        lot_metrics = compute_lot_metrics(
            catalog_items=items,
            item_results=item_results,
            supplier_listing=supplier_listing,
        )

        return {
            "batch_id": batch.id,
            "marketplace": marketplace,
            "scored_at": timezone.now(),
            "total_items": len(item_results),
            "scorable_items": scorable_count,
            "skipped_items": skipped_count,
            "total_units": weight_sum,
            "lot_score": lot_score,
            "lot_metrics": lot_metrics,
            "supplier_listing_id": supplier_listing.id if supplier_listing else None,
            "items": item_results,
        }

    def score_and_persist_batch(
        self,
        batch,
        *,
        marketplace=Marketplace.EBAY,
        fetch_missing_snapshots=False,
    ):
        score_result = self.score_batch(
            batch,
            marketplace=marketplace,
            fetch_missing_snapshots=fetch_missing_snapshots,
        )
        record = persist_lot_score_result(batch, score_result)
        score_result["lot_score_id"] = record.id
        return score_result

    def latest_batch_score(self, batch, *, marketplace=Marketplace.EBAY):
        return latest_lot_score_result(batch, marketplace=marketplace)

    def score_batch_id(self, batch_id, **kwargs):
        batch = CatalogBatch.objects.get(pk=batch_id)
        return self.score_batch(batch, **kwargs)

    def score_and_persist_batch_id(self, batch_id, **kwargs):
        batch = CatalogBatch.objects.get(pk=batch_id)
        return self.score_and_persist_batch(batch, **kwargs)

    def _latest_snapshot(self, product_id, marketplace):
        return (
            ProductMarketSnapshot.objects.filter(
                product_id=product_id,
                marketplace=marketplace,
            )
            .order_by("-fetched_at")
            .first()
        )
