from django.db import models


class EnrichmentStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    MATCHED = "MATCHED", "Matched"
    NOT_FOUND = "NOT_FOUND", "Not Found"
    ERROR = "ERROR", "Error"


# Store data for the specific RawCatalogItem import record
class CatalogBatch(models.Model):
    source_distributor = models.CharField(max_length=100)
    source_file = models.CharField(max_length=255)
    file_hash = models.CharField(max_length=64, db_index=True, blank=True)

    ingested_at = models.DateTimeField(
        auto_now_add=True
    )

    def __str__(self):
        return f"{self.source_distributor} - {self.source_file}"
    

# Model for holding known product data
class Product(models.Model):
    upc = models.CharField(max_length=20, null=True, blank=True, db_index=True)
    mpn = models.CharField(max_length=20, null=True, blank=True, db_index=True)
    asin = models.CharField(max_length=10, null=True, blank=True, db_index=True)
    manufacturer = models.CharField(max_length=100, null=True, blank=True)
    brand = models.CharField(max_length=100, null=True, blank=True)
    model = models.CharField(max_length=100, null=True, blank=True)
    title = models.TextField()
    category = models.CharField(max_length=255, null=True, blank=True)
    clean_title = models.TextField(null=True, blank=True)  # The idealized, keyword optimized title stripped of supplier code jargon
    # description_markdown = models.TextField(null=True, blank=True)  # The official technical specifications or bullet points
    # primary_image_url = models.URLField(null=True, blank=True)  # High-resolution white-background stock photo URL
    # category_path = models.TextField(null=True, blank=True)  # Universal category sorting
    # package_weight_lbs = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    # length_in = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    # width_in = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    # height_in = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    # is_hazmat = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        identifier = self.upc or self.mpn or "Unknown"
        return f"{identifier} - {self.title}"
    

# Model for storing supplier catalog data directly from the source (API, .csv, .pdf, etc...)
class RawCatalogItem(models.Model):
    product = models.ForeignKey(Product, null=True, blank=True, on_delete=models.SET_NULL, related_name="catalog_items")
    catalog_batch = models.ForeignKey(CatalogBatch, on_delete=models.CASCADE, related_name="items")
    supplier_sku = models.CharField(max_length=100, blank=True, null=True, db_index=True)
    upc_code = models.CharField(max_length=20, blank=True, null=True, db_index=True)
    mpn = models.CharField(max_length=100, blank=True, null=True, db_index=True)
    manufacturer = models.CharField(max_length=100, blank=True, null=True)
    raw_title = models.TextField()
    supplier_unit_cost = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    quantity = models.PositiveIntegerField(default=1)
    weight_lbs = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    enrichment_status = models.CharField(max_length=20, choices=EnrichmentStatus.choices, default=EnrichmentStatus.PENDING, db_index=True)
    last_enrichment_attempt = models.DateTimeField(null=True, blank=True)
    ingested_at = models.DateTimeField(auto_now_add=True)
    raw_data = models.JSONField(null=True, blank=True)

    class Meta:
        ordering = ["-ingested_at"]

    def __str__(self):
        identifier = self.supplier_sku or self.mpn or "Unknown"
        return f"{identifier} - {self.raw_title}"