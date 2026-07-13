from catalog.models import EnrichmentStatus, IdentifierType

ENRICHMENT_BADGE_CLASSES = {
    EnrichmentStatus.MATCHED: "text-bg-success",
    EnrichmentStatus.PENDING: "text-bg-warning",
    EnrichmentStatus.NOT_FOUND: "text-bg-secondary",
    EnrichmentStatus.ERROR: "text-bg-danger",
}


def enrichment_badge_class(status):
    return ENRICHMENT_BADGE_CLASSES.get(status, "text-bg-secondary")


def serialize_catalog_item(item):
    return {
        "id": item.id,
        "raw_title": item.raw_title,
        "manufacturer": item.manufacturer or "",
        "upc": item.get_identifier_value(IdentifierType.UPC) or "",
        "quantity": item.quantity,
        "supplier_unit_cost": (
            str(item.supplier_unit_cost) if item.supplier_unit_cost is not None else None
        ),
        "weight_lbs": str(item.weight_lbs) if item.weight_lbs is not None else None,
        "enrichment_status": item.enrichment_status,
        "enrichment_label": item.get_enrichment_status_display(),
        "badge_class": enrichment_badge_class(item.enrichment_status),
        "product_title": item.product.title if item.product_id else None,
        "product_brand": item.product.brand if item.product_id else None,
        "has_raw_data": bool(item.raw_data),
        "enrichment_error": item.enrichment_error,
    }


def serialize_batch_counts(batch):
    return {
        "item_count": batch.item_count,
        "matched_count": batch.matched_count,
        "pending_count": batch.pending_count,
        "not_found_count": batch.not_found_count,
        "error_count": batch.error_count,
    }
