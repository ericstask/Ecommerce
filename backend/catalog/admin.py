from django.contrib import admin

from .models import (
    CatalogBatch,
    CatalogItemIdentifier,
    IdentifierType,
    LotFilterPreference,
    Product,
    ProductIdentifier,
    RawCatalogItem,
    SupplierListing,
)


class CatalogItemIdentifierInline(admin.TabularInline):
    model = CatalogItemIdentifier
    extra = 0


class ProductIdentifierInline(admin.TabularInline):
    model = ProductIdentifier
    extra = 0


@admin.register(CatalogBatch)
class CatalogBatchAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "supplier_listing",
        "source_distributor",
        "source_file",
        "ingested_at",
    )


@admin.register(SupplierListing)
class SupplierListingAdmin(admin.ModelAdmin):
    readonly_fields = (
        "first_seen_at",
        "last_fetched_at",
        "last_downloaded_at",
        "manifest_hash",
    )

    list_display = (
        "external_id",
        "supplier_key",
        "title",
        "asking_price",
        "msrp",
        "units",
        "condition",
        "vendor",
        "is_active",
        "last_fetched_at",
        "last_downloaded_at",
    )

    search_fields = (
        "external_id",
        "title",
        "vendor",
        "condition",
    )

    list_filter = (
        "supplier_key",
        "is_active",
        "condition",
        "vendor",
    )


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    readonly_fields = (
        "created_at",
    )
    inlines = (ProductIdentifierInline,)

    list_display = (
        "display_upc",
        "display_mpn",
        "brand",
        "title",
        "manufacturer",
        "category",
        "created_at",
    )

    search_fields = (
        "title",
        "brand",
        "manufacturer",
        "model",
        "identifiers__value",
    )

    list_filter = (
        "brand",
        "manufacturer",
        "category",
    )

    @admin.display(description="UPC")
    def display_upc(self, obj):
        return obj.get_identifier_value(IdentifierType.UPC)

    @admin.display(description="MPN")
    def display_mpn(self, obj):
        return obj.get_identifier_value(IdentifierType.MPN)


@admin.register(LotFilterPreference)
class LotFilterPreferenceAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "require_positive_profit",
        "min_composite_lot_score",
        "min_gross_margin_percent",
        "hide_rejected_batches",
        "updated_at",
    )
    readonly_fields = ("updated_at",)


@admin.register(RawCatalogItem)
class RawCatalogItemAdmin(admin.ModelAdmin):
    readonly_fields = (
        "ingested_at",
        "last_enrichment_attempt",
        "enrichment_error",
    )
    inlines = (CatalogItemIdentifierInline,)

    list_display = (
        "raw_title",
        "product",
        "enrichment_status",
        "display_enrichment_error",
        "display_identifiers",
        "manufacturer",
        "quantity",
        "ingested_at",
    )

    search_fields = (
        "raw_title",
        "manufacturer",
        "identifiers__value",
    )

    list_filter = (
        "enrichment_status",
        "manufacturer",
        "ingested_at",
    )

    @admin.display(description="Identifiers")
    def display_identifiers(self, obj):
        return ", ".join(
            f"{identifier.identifier_type}:{identifier.value}"
            for identifier in obj.identifiers.all()
        )

    @admin.display(description="Error")
    def display_enrichment_error(self, obj):
        if not obj.enrichment_error:
            return "—"
        return obj.enrichment_error[:80]
