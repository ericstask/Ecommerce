from datetime import datetime
from decimal import Decimal

from catalog.models import CatalogBatchLotScore, Marketplace


def make_json_safe(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: make_json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [make_json_safe(item) for item in value]
    return value


def score_result_from_record(record):
    return {
        "batch_id": record.batch_id,
        "marketplace": record.marketplace,
        "scored_at": record.scored_at,
        "total_items": record.total_items,
        "scorable_items": record.scorable_items,
        "skipped_items": record.skipped_items,
        "total_units": record.total_units,
        "lot_score": record.lot_score,
        "lot_metrics": record.lot_metrics,
        "supplier_listing_id": record.supplier_listing_id,
        "items": record.item_results,
        "lot_score_id": record.id,
    }


def persist_lot_score_result(batch, score_result):
    lot_metrics = score_result.get("lot_metrics") or {}
    return CatalogBatchLotScore.objects.create(
        batch=batch,
        marketplace=score_result["marketplace"],
        scored_at=score_result["scored_at"],
        lot_score=score_result.get("lot_score"),
        composite_lot_score=lot_metrics.get("composite_lot_score"),
        total_items=score_result["total_items"],
        scorable_items=score_result["scorable_items"],
        skipped_items=score_result["skipped_items"],
        total_units=score_result.get("total_units") or 0,
        supplier_listing_id=score_result.get("supplier_listing_id"),
        lot_metrics=make_json_safe(lot_metrics),
        item_results=make_json_safe(score_result.get("items") or []),
    )


def latest_lot_score_result(batch, marketplace=Marketplace.EBAY):
    record = (
        CatalogBatchLotScore.objects.filter(
            batch=batch,
            marketplace=marketplace,
        )
        .order_by("-scored_at")
        .first()
    )
    if record is None:
        return None
    return score_result_from_record(record)
