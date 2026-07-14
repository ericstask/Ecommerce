from decimal import Decimal

from django.utils import timezone

from catalog.models import (
    CatalogBatch,
    CatalogItemIdentifier,
    EnrichmentStatus,
    IdentifierType,
    Marketplace,
    Product,
    ProductIdentifier,
    ProductMarketSnapshot,
    RawCatalogItem,
    SupplierListing,
)

# Clearly fake IDs — never overlap with real fetched Direct Liquidation lots.
DEMO_EXTERNAL_ID = "100000"
DEMO_SOURCE_FILE = "100000.xlsx"
DEMO_FILE_HASH = "seed_demo_batch_100000"
DEMO_SUPPLIER_KEY = "direct_liquidation"
DEMO_DISTRIBUTOR = "Direct Liquidation"
DEMO_IDENTIFIER_SOURCE = "seed_demo_batch"
DEMO_UPCS = tuple(f"10000000000{i}" for i in range(1, 7))


def seed_demo_batch(*, force=False):
    """
    Create a demo batch with supplier listing, mixed enrichment states,
    and synthetic eBay snapshots for local UI and scoring design.

    Uses fake lot id 100000 so it does not collide with real catalog fetches.
    """
    existing_batch = _demo_batch_queryset().first()
    existing_listing = _demo_listing_queryset().first()

    if not force:
        if existing_batch or existing_listing:
            raise DemoBatchExistsError(existing_batch or existing_listing)
        if _demo_product_ids():
            raise DemoBatchExistsError(
                message="Orphan demo products exist. Use --force to recreate.",
            )

    if force:
        _clear_demo_data()

    now = timezone.now()
    listing = SupplierListing.objects.create(
        supplier_key=DEMO_SUPPLIER_KEY,
        external_id=DEMO_EXTERNAL_ID,
        title="[DEMO] Liquidation lot — mixed electronics",
        asking_price=Decimal("4250.00"),
        msrp=Decimal("12800.00"),
        units=48,
        condition="Customer Returns",
        vendor="Demo Vendor",
        location="Hebron, KY",
        category="Electronics",
        package_count=2,
        package_type="pallet",
        listing_url="https://example.com/demo-lot-100000",
        manifest_url="https://example.com/demo-lot-100000/manifest.xlsx",
        local_manifest_path=f"/data/manifests/direct_liquidation/{DEMO_EXTERNAL_ID}.xlsx",
        last_fetched_at=now,
        raw_data={
            "statistic": {
                "US": {
                    "bid": {
                        "total": {
                            "max": {"price": 3899.00},
                        },
                    },
                },
            },
        },
    )

    batch = CatalogBatch.objects.create(
        supplier_listing=listing,
        source_distributor=DEMO_DISTRIBUTOR,
        source_file=DEMO_SOURCE_FILE,
        file_hash=DEMO_FILE_HASH,
    )

    demo_products = [
        {
            "title": "Wyze Cam OG 1080p Security Camera",
            "brand": "Wyze",
            "upc": "100000000001",
            "snapshot": "rich",
            "retail_price": Decimal("35.98"),
            "quantity": 12,
            "supplier_unit_cost": Decimal("8.50"),
        },
        {
            "title": "Ring Video Doorbell Wired",
            "brand": "Ring",
            "upc": "100000000002",
            "snapshot": "rich",
            "retail_price": Decimal("99.99"),
            "quantity": 6,
            "supplier_unit_cost": Decimal("22.00"),
        },
        {
            "title": "Amazon Echo Dot (5th Gen)",
            "brand": "Amazon",
            "upc": "100000000003",
            "snapshot": "rich",
            "retail_price": Decimal("49.99"),
            "quantity": 10,
            "supplier_unit_cost": Decimal("12.75"),
        },
        {
            "title": "Obscure liquidation SKU with empty market data",
            "brand": "Generic",
            "upc": "100000000004",
            "snapshot": "empty",
            "retail_price": Decimal("19.99"),
            "quantity": 4,
            "supplier_unit_cost": Decimal("4.00"),
        },
    ]

    for spec in demo_products:
        product = Product.objects.create(
            title=spec["title"],
            brand=spec["brand"],
            manufacturer=spec["brand"],
            data_integrity_multiplier=Decimal("1.00"),
        )
        ProductIdentifier.objects.create(
            product=product,
            identifier_type=IdentifierType.UPC,
            value=spec["upc"],
            source=DEMO_IDENTIFIER_SOURCE,
        )
        item = RawCatalogItem.objects.create(
            catalog_batch=batch,
            product=product,
            raw_title=spec["title"],
            manufacturer=spec["brand"],
            enrichment_status=EnrichmentStatus.MATCHED,
            quantity=spec["quantity"],
            supplier_unit_cost=spec["supplier_unit_cost"],
            weight_lbs=Decimal("1.25"),
            raw_data={
                "RetailPrice": float(spec["retail_price"]),
                "Extended RetailPrice": float(spec["retail_price"] * spec["quantity"]),
            },
        )
        CatalogItemIdentifier.objects.create(
            catalog_item=item,
            identifier_type=IdentifierType.UPC,
            value=spec["upc"],
        )
        _create_snapshot(product, spec["snapshot"], fetched_at=now)

    pending_specs = [
        ("Pending Bluetooth speaker", "100000000005"),
        ("Pending USB-C hub", "100000000006"),
    ]
    for title, upc in pending_specs:
        item = RawCatalogItem.objects.create(
            catalog_batch=batch,
            raw_title=title,
            enrichment_status=EnrichmentStatus.PENDING,
            quantity=3,
            supplier_unit_cost=Decimal("6.00"),
            raw_data={"RetailPrice": 24.99},
        )
        CatalogItemIdentifier.objects.create(
            catalog_item=item,
            identifier_type=IdentifierType.UPC,
            value=upc,
        )

    RawCatalogItem.objects.create(
        catalog_batch=batch,
        raw_title="Unknown liquidation item",
        enrichment_status=EnrichmentStatus.NOT_FOUND,
        quantity=2,
        raw_data={"RetailPrice": 15.00},
    )

    RawCatalogItem.objects.create(
        catalog_batch=batch,
        raw_title="Lookup failed item",
        enrichment_status=EnrichmentStatus.ERROR,
        enrichment_error="UPC lookup timed out after 30s",
        quantity=1,
        raw_data={"RetailPrice": 12.00},
    )

    return batch


class DemoBatchExistsError(Exception):

    def __init__(self, record=None, *, message=None):
        if message:
            super().__init__(message)
            return

        label = (
            f"batch id={record.id}"
            if isinstance(record, CatalogBatch)
            else f"listing {record.supplier_key}:{record.external_id}"
        )
        super().__init__(f"Demo data already exists ({label})")


def _demo_batch_queryset():
    return CatalogBatch.objects.filter(file_hash=DEMO_FILE_HASH)


def _demo_listing_queryset():
    return SupplierListing.objects.filter(
        supplier_key=DEMO_SUPPLIER_KEY,
        external_id=DEMO_EXTERNAL_ID,
    )


def _clear_demo_data():
    product_ids = _demo_product_ids()

    for batch in list(_demo_batch_queryset()):
        batch.delete()

    _demo_listing_queryset().delete()

    if product_ids:
        ProductMarketSnapshot.objects.filter(product_id__in=product_ids).delete()
        Product.objects.filter(id__in=product_ids).delete()


def _demo_product_ids():
    return set(
        ProductIdentifier.objects.filter(
            identifier_type=IdentifierType.UPC,
            value__in=DEMO_UPCS,
        ).values_list("product_id", flat=True),
    )


def _create_snapshot(product, snapshot_kind, *, fetched_at):
    if snapshot_kind == "empty":
        ProductMarketSnapshot.objects.create(
            product=product,
            marketplace=Marketplace.EBAY,
            fetched_at=fetched_at,
            total_listings_count=0,
            unique_sellers_count=0,
            listings_sampled=0,
        )
        return

    ProductMarketSnapshot.objects.create(
        product=product,
        marketplace=Marketplace.EBAY,
        fetched_at=fetched_at,
        total_listings_count=50,
        unique_sellers_count=12,
        listings_sampled=50,
        competition_concentration_index=Decimal("4.1667"),
        lowest_active_price=Decimal("30.00"),
        reference_retail_price=Decimal("100.00"),
        reference_retail_source=DEMO_IDENTIFIER_SOURCE,
        ebay_price_delta_percent=Decimal("70.00"),
        top_listings_watch_count=30,
        watch_listings_sampled=3,
        watch_attention_boost=Decimal("1.0000"),
        competitor_paid_shipping_percent=Decimal("80.00"),
        competitor_free_shipping_percent=Decimal("20.00"),
        shipping_listings_sampled=5,
        shipping_competitive_edge=Decimal("0.8000"),
        fixed_price_listing_percent=Decimal("90.00"),
        auction_listing_percent=Decimal("10.00"),
        listing_type_sampled=10,
        listing_type_stability=Decimal("0.9000"),
        auction_instability_penalty=Decimal("0.2000"),
        power_seller_listing_percent=Decimal("20.00"),
        casual_seller_listing_percent=Decimal("60.00"),
        power_seller_listings_sampled=10,
        power_seller_dominance_penalty=Decimal("0.2000"),
        casual_seller_opportunity=Decimal("0.6000"),
        top_listings_price_std_dev=Decimal("2.50"),
        top_listings_price_mean=Decimal("50.00"),
        top_listings_price_cluster_sampled=15,
        price_coefficient_of_variation=Decimal("5.00"),
        price_cluster_tightness=Decimal("1.0000"),
        price_dispersion_penalty=Decimal("0"),
        generous_free_return_percent=Decimal("40.00"),
        no_returns_percent=Decimal("20.00"),
        return_policy_sampled=10,
        return_match_pressure=Decimal("0.4000"),
        return_category_risk_penalty=Decimal("0.4000"),
        avg_listing_age_days=Decimal("20.00"),
        stale_listing_percent=Decimal("40.00"),
        availability_listings_sampled=15,
        listing_stagnation_penalty=Decimal("0.5000"),
        listing_turnover_boost=Decimal("0.8696"),
        fresh_listing_percent=Decimal("30.00"),
        recent_listing_percent=Decimal("80.00"),
        legacy_listing_percent=Decimal("90.00"),
        fresh_to_legacy_ratio=Decimal("0.3333"),
        velocity_listings_sampled=20,
        listing_velocity_boost=Decimal("1.0000"),
        legacy_inventory_penalty=Decimal("1.0000"),
        avg_competitor_title_length=Decimal("35.00"),
        short_title_percent=Decimal("80.00"),
        title_optimization_sampled=10,
        title_optimization_boost=Decimal("1.0000"),
        avg_competitor_image_count=Decimal("1.20"),
        single_image_percent=Decimal("90.00"),
        image_satiation_sampled=10,
        visual_trust_gap_boost=Decimal("1.0000"),
        avg_min_delivery_days=Decimal("8.50"),
        fast_handling_percent=Decimal("10.00"),
        slow_shipping_percent=Decimal("90.00"),
        shipping_window_sampled=10,
        shipping_window_opportunity_boost=Decimal("1.0000"),
        avg_stock_per_seller=Decimal("40.00"),
        avg_listing_quantity=Decimal("40.00"),
        bulk_listing_percent=Decimal("50.00"),
        single_unit_listing_percent=Decimal("20.00"),
        listing_depth_sampled=10,
        liquidation_saturation_penalty=Decimal("0.5000"),
        filters_hash=DEMO_IDENTIFIER_SOURCE,
    )
