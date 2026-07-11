from django.contrib import admin
from .models import CatalogBatch, RawCatalogItem


@admin.register(CatalogBatch)
class CatalogBatchAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "source_distributor",
        "wholesale_cost",
        "source_file",
        "ingested_at",
    )


@admin.register(RawCatalogItem)
class RawCatalogItemAdmin(admin.ModelAdmin):
    readonly_fields = (
        "ingested_at",
    )
    
    list_display = (
        "raw_title",
        "manufacturer",
        "mpn",
        "upc_code",
        "quantity",
        "ingested_at",
    )

    search_fields = (
        "raw_title",
        "manufacturer",
        "mpn",
        "upc_code",
    )

    list_filter = (
        "manufacturer",
        "ingested_at",
    )