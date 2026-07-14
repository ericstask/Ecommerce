from django.db import models


class EnrichmentStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    MATCHED = "MATCHED", "Matched"
    NOT_FOUND = "NOT_FOUND", "Not Found"
    ERROR = "ERROR", "Error"


class IdentifierType(models.TextChoices):
    UPC = "UPC", "UPC"
    MPN = "MPN", "MPN"
    ASIN = "ASIN", "ASIN"
    LPN = "LPN", "LPN"
    SUPPLIER_SKU = "SUPPLIER_SKU", "Supplier SKU"


class Marketplace(models.TextChoices):
    EBAY = "ebay", "eBay"


class CatalogBatch(models.Model):
    """
    One manifest import run. Optionally linked to the SupplierListing
    that the manifest came from.
    """
    supplier_listing = models.ForeignKey(
        "SupplierListing",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="batches",
    )
    source_distributor = models.CharField(max_length=100)
    source_file = models.CharField(max_length=255)
    file_hash = models.CharField(max_length=64, db_index=True, blank=True)
    ingested_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.source_distributor} - {self.source_file}"


class SupplierListing(models.Model):
    """
    A lot/package offered by a supplier (e.g. a Direct Liquidation auction).

    Populated by catalog fetchers. Each listing may have a manifest_url
    pointing to the item-level spreadsheet used for import.
    """
    supplier_key = models.CharField(max_length=50, db_index=True)
    external_id = models.CharField(max_length=100)
    title = models.TextField()
    asking_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
    )
    msrp = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
    )
    units = models.PositiveIntegerField(null=True, blank=True)
    condition = models.CharField(max_length=100, blank=True)
    vendor = models.CharField(max_length=100, blank=True)
    location = models.CharField(max_length=100, blank=True)
    category = models.CharField(max_length=255, blank=True)
    package_count = models.PositiveIntegerField(null=True, blank=True)
    package_type = models.CharField(max_length=50, blank=True)
    listing_url = models.URLField(max_length=500, blank=True)
    manifest_url = models.URLField(max_length=500, blank=True)
    local_manifest_path = models.CharField(max_length=500, blank=True)
    manifest_hash = models.CharField(max_length=64, blank=True)
    last_downloaded_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    first_seen_at = models.DateTimeField(auto_now_add=True)
    last_fetched_at = models.DateTimeField()
    raw_data = models.JSONField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["supplier_key", "external_id"],
                name="unique_supplier_listing",
            ),
        ]
        ordering = ["-last_fetched_at"]
        indexes = [
            models.Index(fields=["supplier_key", "is_active"]),
        ]

    @property
    def price_to_msrp_ratio(self):
        if self.asking_price and self.msrp and self.msrp > 0:
            return self.asking_price / self.msrp
        return None

    def __str__(self):
        return f"{self.supplier_key}:{self.external_id} - {self.title}"


class Product(models.Model):
    """
    Canonical product record, shared across catalog items and suppliers.

    Identifiers (UPC, MPN, etc.) live in ProductIdentifier, not on this model.
    """
    manufacturer = models.CharField(max_length=100, null=True, blank=True)
    brand = models.CharField(max_length=100, null=True, blank=True)
    model = models.CharField(max_length=100, null=True, blank=True)
    title = models.TextField()
    category = models.CharField(max_length=255, null=True, blank=True)
    clean_title = models.TextField(null=True, blank=True)
    data_integrity_multiplier = models.DecimalField(
        max_digits=4,
        decimal_places=2,
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def get_identifier_value(self, identifier_type):
        return (
            self.identifiers.filter(identifier_type=identifier_type)
            .values_list("value", flat=True)
            .first()
        )

    def __str__(self):
        identifier = (
            self.get_identifier_value(IdentifierType.UPC)
            or self.get_identifier_value(IdentifierType.MPN)
            or "Unknown"
        )
        return f"{identifier} - {self.title}"


class ProductIdentifier(models.Model):
    """
    A typed identifier for a Product (UPC, MPN, ASIN, etc.).

    Globally unique per (identifier_type, value) — one UPC maps to one Product.
    """
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="identifiers",
    )
    identifier_type = models.CharField(max_length=20, choices=IdentifierType.choices)
    value = models.CharField(max_length=100)
    source = models.CharField(max_length=50, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["identifier_type", "value"],
                name="unique_product_identifier",
            ),
        ]
        indexes = [
            models.Index(fields=["identifier_type", "value"]),
        ]

    def __str__(self):
        return f"{self.identifier_type}: {self.value}"


class ProductMarketSnapshot(models.Model):
    """
    Point-in-time active listing metrics for a product on a marketplace.

    Metrics are marketplace-specific (eBay today; Amazon, etc. later). Multiple
    snapshots per product are expected over time and across marketplaces.
    """
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="market_snapshots",
    )
    marketplace = models.CharField(max_length=20, choices=Marketplace.choices)
    fetched_at = models.DateTimeField()
    total_listings_count = models.PositiveIntegerField(default=0)
    unique_sellers_count = models.PositiveIntegerField(default=0)
    listings_sampled = models.PositiveIntegerField(default=0)
    competition_concentration_index = models.DecimalField(
        max_digits=10,
        decimal_places=4,
        null=True,
        blank=True,
    )
    lowest_active_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
    )
    reference_retail_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
    )
    reference_retail_source = models.CharField(max_length=50, blank=True)
    ebay_price_delta_percent = models.DecimalField(
        max_digits=7,
        decimal_places=2,
        null=True,
        blank=True,
    )
    top_listings_watch_count = models.PositiveIntegerField(null=True, blank=True)
    watch_listings_sampled = models.PositiveSmallIntegerField(default=0)
    watch_attention_boost = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        null=True,
        blank=True,
    )
    competitor_paid_shipping_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )
    competitor_free_shipping_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )
    shipping_listings_sampled = models.PositiveSmallIntegerField(default=0)
    shipping_competitive_edge = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        null=True,
        blank=True,
    )
    fixed_price_listing_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )
    auction_listing_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )
    listing_type_sampled = models.PositiveSmallIntegerField(default=0)
    listing_type_stability = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        null=True,
        blank=True,
    )
    auction_instability_penalty = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        null=True,
        blank=True,
    )
    power_seller_listing_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )
    casual_seller_listing_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )
    power_seller_listings_sampled = models.PositiveSmallIntegerField(default=0)
    power_seller_dominance_penalty = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        null=True,
        blank=True,
    )
    casual_seller_opportunity = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        null=True,
        blank=True,
    )
    top_listings_price_std_dev = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
    )
    top_listings_price_mean = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
    )
    top_listings_price_cluster_sampled = models.PositiveSmallIntegerField(default=0)
    price_coefficient_of_variation = models.DecimalField(
        max_digits=7,
        decimal_places=2,
        null=True,
        blank=True,
    )
    price_cluster_tightness = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        null=True,
        blank=True,
    )
    price_dispersion_penalty = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        null=True,
        blank=True,
    )
    generous_free_return_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )
    no_returns_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )
    return_policy_sampled = models.PositiveSmallIntegerField(default=0)
    return_match_pressure = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        null=True,
        blank=True,
    )
    return_category_risk_penalty = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        null=True,
        blank=True,
    )
    avg_listing_age_days = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
    )
    stale_listing_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )
    availability_listings_sampled = models.PositiveSmallIntegerField(default=0)
    listing_stagnation_penalty = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        null=True,
        blank=True,
    )
    listing_turnover_boost = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        null=True,
        blank=True,
    )
    fresh_listing_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )
    recent_listing_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )
    legacy_listing_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )
    fresh_to_legacy_ratio = models.DecimalField(
        max_digits=10,
        decimal_places=4,
        null=True,
        blank=True,
    )
    velocity_listings_sampled = models.PositiveSmallIntegerField(default=0)
    listing_velocity_boost = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        null=True,
        blank=True,
    )
    legacy_inventory_penalty = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        null=True,
        blank=True,
    )
    avg_competitor_title_length = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )
    short_title_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )
    title_optimization_sampled = models.PositiveSmallIntegerField(default=0)
    title_optimization_boost = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        null=True,
        blank=True,
    )
    avg_competitor_image_count = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )
    single_image_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )
    image_satiation_sampled = models.PositiveSmallIntegerField(default=0)
    visual_trust_gap_boost = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        null=True,
        blank=True,
    )
    avg_min_delivery_days = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        null=True,
        blank=True,
    )
    fast_handling_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )
    slow_shipping_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )
    shipping_window_sampled = models.PositiveSmallIntegerField(default=0)
    shipping_window_opportunity_boost = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        null=True,
        blank=True,
    )
    avg_stock_per_seller = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
    )
    avg_listing_quantity = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
    )
    bulk_listing_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )
    single_unit_listing_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )
    listing_depth_sampled = models.PositiveSmallIntegerField(default=0)
    liquidation_saturation_penalty = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        null=True,
        blank=True,
    )
    filters_hash = models.CharField(max_length=64, blank=True)

    class Meta:
        ordering = ["-fetched_at"]
        indexes = [
            models.Index(fields=["product", "marketplace", "-fetched_at"]),
        ]

    def __str__(self):
        return (
            f"{self.marketplace}:{self.product_id} "
            f"cci={self.competition_concentration_index} "
            f"@{self.fetched_at:%Y-%m-%d}"
        )


class RawCatalogItem(models.Model):
    """
    A single row from an imported manifest, before enrichment.

    Starts as enrichment_status=PENDING. Enrichment links a matching
    Product via UPC lookup.
    """
    product = models.ForeignKey(
        Product,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="catalog_items",
    )
    catalog_batch = models.ForeignKey(
        CatalogBatch,
        on_delete=models.CASCADE,
        related_name="items",
    )
    manufacturer = models.CharField(max_length=100, blank=True, null=True)
    raw_title = models.TextField()
    supplier_unit_cost = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
    )
    quantity = models.PositiveIntegerField(default=1)
    weight_lbs = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
    )
    enrichment_status = models.CharField(
        max_length=20,
        choices=EnrichmentStatus.choices,
        default=EnrichmentStatus.PENDING,
        db_index=True,
    )
    last_enrichment_attempt = models.DateTimeField(null=True, blank=True)
    enrichment_error = models.TextField(null=True, blank=True)
    ingested_at = models.DateTimeField(auto_now_add=True)
    raw_data = models.JSONField(null=True, blank=True)

    class Meta:
        ordering = ["-ingested_at"]

    def get_identifier_value(self, identifier_type):
        return (
            self.identifiers.filter(identifier_type=identifier_type)
            .values_list("value", flat=True)
            .first()
        )

    def __str__(self):
        identifier = (
            self.get_identifier_value(IdentifierType.SUPPLIER_SKU)
            or self.get_identifier_value(IdentifierType.LPN)
            or self.get_identifier_value(IdentifierType.MPN)
            or self.get_identifier_value(IdentifierType.UPC)
            or "Unknown"
        )
        return f"{identifier} - {self.raw_title}"


class CatalogItemIdentifier(models.Model):
    """A typed identifier from a supplier manifest row (UPC, MPN, LPN, etc.)."""
    catalog_item = models.ForeignKey(
        RawCatalogItem,
        on_delete=models.CASCADE,
        related_name="identifiers",
    )
    identifier_type = models.CharField(max_length=20, choices=IdentifierType.choices)
    value = models.CharField(max_length=100)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["catalog_item", "identifier_type", "value"],
                name="unique_catalog_item_identifier",
            ),
        ]
        indexes = [
            models.Index(fields=["identifier_type", "value"]),
        ]

    def __str__(self):
        return f"{self.identifier_type}: {self.value}"


class CatalogBatchLotScore(models.Model):
    """
    Persisted result of scoring a catalog batch against cached market snapshots.

    New rows are appended on each score run so automated pipelines and the UI
    can read the latest result without recomputing on every page load.
    """
    batch = models.ForeignKey(
        CatalogBatch,
        on_delete=models.CASCADE,
        related_name="lot_scores",
    )
    marketplace = models.CharField(max_length=20, choices=Marketplace.choices)
    scored_at = models.DateTimeField()
    lot_score = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        null=True,
        blank=True,
    )
    composite_lot_score = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        null=True,
        blank=True,
    )
    total_items = models.PositiveIntegerField()
    scorable_items = models.PositiveIntegerField()
    skipped_items = models.PositiveIntegerField()
    total_units = models.PositiveIntegerField(default=0)
    supplier_listing_id = models.PositiveIntegerField(null=True, blank=True)
    lot_metrics = models.JSONField()
    item_results = models.JSONField()

    class Meta:
        ordering = ["-scored_at"]
        indexes = [
            models.Index(fields=["batch", "marketplace", "-scored_at"]),
        ]

    def __str__(self):
        return (
            f"batch={self.batch_id} marketplace={self.marketplace} "
            f"composite={self.composite_lot_score} @{self.scored_at:%Y-%m-%d %H:%M}"
        )


class LotFilterPreference(models.Model):
    """
    Single global buyer-policy layer applied on top of lot scoring.

    Scoring stays pure measurement; these preferences decide which scored lots
    pass or get rejected. Each threshold is optional -- a null value disables
    that rule. Stored as a singleton row (pk=1).
    """
    require_positive_profit = models.BooleanField(
        default=False,
        help_text="Reject lots whose estimated gross profit is not positive.",
    )
    min_composite_lot_score = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Reject lots with a composite lot score below this value (0-100).",
    )
    min_gross_margin_percent = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Reject lots with estimated gross margin below this percent.",
    )
    min_estimated_gross_profit = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Reject lots with estimated gross profit below this dollar amount.",
    )
    min_scorable_unit_coverage_percent = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Reject lots where fewer than this percent of units are scorable.",
    )
    max_asking_price_to_retail_ratio = models.DecimalField(
        max_digits=8,
        decimal_places=4,
        null=True,
        blank=True,
        help_text="Reject lots whose ask/retail ratio exceeds this value.",
    )
    min_estimated_resale_multiple = models.DecimalField(
        max_digits=8,
        decimal_places=4,
        null=True,
        blank=True,
        help_text="Reject lots with an estimated resale multiple below this value.",
    )
    max_category_concentration_index = models.DecimalField(
        max_digits=6,
        decimal_places=4,
        null=True,
        blank=True,
        help_text="Reject lots with a category concentration index above this value (0-1).",
    )
    hide_rejected_batches = models.BooleanField(
        default=False,
        help_text="Hide rejected lots from the batch list by default.",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Lot filter preference"

    def __str__(self):
        return "Lot filter preferences"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj
