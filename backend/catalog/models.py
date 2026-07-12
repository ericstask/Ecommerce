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
