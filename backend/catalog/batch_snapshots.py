from catalog.ebay_environment import sandbox_empty_snapshot_warning
from catalog.models import EnrichmentStatus, IdentifierType, Marketplace, ProductMarketSnapshot


def matched_products_with_upc(batch):
    products = []
    seen_product_ids = set()

    for item in batch.items.filter(
        enrichment_status=EnrichmentStatus.MATCHED,
        product_id__isnull=False,
    ).select_related("product"):
        if item.product_id in seen_product_ids:
            continue

        upc = item.product.get_identifier_value(IdentifierType.UPC)
        if not upc:
            continue

        seen_product_ids.add(item.product_id)
        products.append(item.product)

    return products


def empty_snapshot_count(product_ids, marketplace=Marketplace.EBAY):
    if not product_ids:
        return 0

    empty_count = 0
    for product_id in product_ids:
        latest = (
            ProductMarketSnapshot.objects.filter(
                product_id=product_id,
                marketplace=marketplace,
            )
            .order_by("-fetched_at")
            .first()
        )
        if latest is not None and latest.total_listings_count == 0:
            empty_count += 1

    return empty_count


def batch_snapshot_status(batch, marketplace=Marketplace.EBAY):
    products = matched_products_with_upc(batch)
    product_ids = [product.id for product in products]

    if not product_ids:
        return {
            "enabled": False,
            "button_label": "Fetch eBay snapshots",
            "refresh": False,
            "matched_products": 0,
            "snapshotted_products": 0,
            "empty_snapshots": 0,
            "warning": None,
            "summary": "Enrich matched manifest rows before fetching eBay market data.",
        }

    snapshotted_product_ids = set(
        ProductMarketSnapshot.objects.filter(
            product_id__in=product_ids,
            marketplace=marketplace,
        )
        .values_list("product_id", flat=True)
        .distinct(),
    )
    snapshotted_count = len(snapshotted_product_ids)

    if snapshotted_count == 0:
        button_label = "Fetch eBay snapshots"
        refresh = False
        summary = (
            f"No eBay snapshots yet for {len(product_ids)} matched product"
            f"{'' if len(product_ids) == 1 else 's'}."
        )
    elif snapshotted_count == len(product_ids):
        button_label = "Refresh eBay snapshots"
        refresh = True
        summary = (
            f"eBay snapshots exist for all {len(product_ids)} matched product"
            f"{'' if len(product_ids) == 1 else 's'}."
        )
    else:
        button_label = "Fetch missing eBay snapshots"
        refresh = False
        missing = len(product_ids) - snapshotted_count
        summary = (
            f"{snapshotted_count} of {len(product_ids)} matched products have eBay "
            f"snapshots ({missing} missing)."
        )

    empty_snapshots = empty_snapshot_count(
        list(snapshotted_product_ids),
        marketplace=marketplace,
    )

    return {
        "enabled": True,
        "button_label": button_label,
        "refresh": refresh,
        "matched_products": len(product_ids),
        "snapshotted_products": snapshotted_count,
        "empty_snapshots": empty_snapshots,
        "warning": sandbox_empty_snapshot_warning(empty_snapshots),
        "summary": summary,
    }
