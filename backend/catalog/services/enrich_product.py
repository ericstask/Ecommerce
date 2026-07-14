"""
Match RawCatalogItem rows to canonical Product records via UPC lookup.

Tries each registered lookup provider in order until one returns a match,
then upserts a Product and links it back to the catalog item. Items without
a UPC are marked NOT_FOUND; unexpected failures are marked ERROR.
"""
import logging

from django.db import transaction
from django.utils import timezone

from catalog.identifiers import normalize_upc
from catalog.lookup.registry import LOOKUP_PROVIDERS
from catalog.models import (
    EnrichmentStatus,
    IdentifierType,
    Product,
    ProductIdentifier,
    RawCatalogItem,
)
from catalog.presentation import serialize_catalog_item
from catalog.scoring.data_integrity import data_integrity_multiplier

logger = logging.getLogger(__name__)


class ProductEnrichmentService:

    def lookup_by_upc(self, upc):
        upc = normalize_upc(upc)
        if not upc:
            return {
                "success": False,
                "provider": None,
                "products": [],
            }

        # Providers are tried in registry order; first match wins.
        for provider in LOOKUP_PROVIDERS:
            provider_name = provider.__class__.__name__
            result = provider.lookup_upc(upc)

            if result and result.get("success") and result.get("products"):
                logger.debug(
                    "UPC %s matched via %s",
                    upc,
                    provider_name,
                    extra={"upc": upc, "provider": provider_name},
                )
                return result

            logger.debug(
                "UPC %s: no match from %s",
                upc,
                provider_name,
                extra={"upc": upc, "provider": provider_name},
            )

        logger.info(
            "No lookup providers returned a match for upc=%s",
            upc,
            extra={"upc": upc},
        )

        return {
            "success": False,
            "provider": None,
            "products": [],
        }

    @transaction.atomic
    def enrich_item(self, item):
        now = timezone.now()
        upc = normalize_upc(item.get_identifier_value(IdentifierType.UPC))

        if upc and upc != item.get_identifier_value(IdentifierType.UPC):
            item.identifiers.filter(identifier_type=IdentifierType.UPC).update(
                value=upc,
            )

        if not upc:
            logger.info(
                "Skipping enrichment for catalog item %s: no UPC identifier",
                item.id,
                extra=self._log_context(item),
            )
            item.enrichment_status = EnrichmentStatus.NOT_FOUND
            item.enrichment_error = None
            item.last_enrichment_attempt = now
            item.save(
                update_fields=[
                    "enrichment_status",
                    "enrichment_error",
                    "last_enrichment_attempt",
                ],
            )
            return item

        existing_product = self._find_product_by_upc(upc)
        if existing_product:
            logger.info(
                "Linked catalog item %s to existing product %s (upc=%s)",
                item.id,
                existing_product.id,
                upc,
                extra={
                    **self._log_context(item),
                    "upc": upc,
                    "product_id": existing_product.id,
                },
            )
            return self._link_item_to_product(item, existing_product, now)

        try:
            result = self.lookup_by_upc(upc)

            if not result.get("success") or not result.get("products"):
                logger.info(
                    "No product match for catalog item %s (upc=%s)",
                    item.id,
                    upc,
                    extra={
                        **self._log_context(item),
                        "upc": upc,
                        "provider": result.get("provider"),
                    },
                )
                item.enrichment_status = EnrichmentStatus.NOT_FOUND
                item.enrichment_error = None
                item.last_enrichment_attempt = now
                item.save(
                    update_fields=[
                        "enrichment_status",
                        "enrichment_error",
                        "last_enrichment_attempt",
                    ],
                )
                return item

            product = self._upsert_product(
                result["products"][0],
                raw_item=item,
                source=result.get("provider") or "",
            )

            item.product = product
            item.enrichment_status = EnrichmentStatus.MATCHED
            item.enrichment_error = None
            item.last_enrichment_attempt = now
            item.save(
                update_fields=[
                    "product",
                    "enrichment_status",
                    "enrichment_error",
                    "last_enrichment_attempt",
                ],
            )
            logger.info(
                "Enriched catalog item %s to product %s (upc=%s, provider=%s)",
                item.id,
                product.id,
                upc,
                result.get("provider"),
                extra={
                    **self._log_context(item),
                    "upc": upc,
                    "product_id": product.id,
                    "provider": result.get("provider"),
                },
            )
            return item

        except Exception as exc:
            logger.exception(
                "Enrichment failed for catalog item %s (upc=%s)",
                item.id,
                upc,
                extra={
                    **self._log_context(item),
                    "upc": upc,
                },
            )
            item.enrichment_status = EnrichmentStatus.ERROR
            item.enrichment_error = self._format_enrichment_error(exc)
            item.last_enrichment_attempt = now
            item.save(
                update_fields=[
                    "enrichment_status",
                    "enrichment_error",
                    "last_enrichment_attempt",
                ],
            )
            return item

    def enrich_items(self, items):
        results = {
            "matched": 0,
            "not_found": 0,
            "error": 0,
            "skipped": 0,
            "items": [],
        }

        for item in items:
            if item.enrichment_status == EnrichmentStatus.MATCHED:
                results["skipped"] += 1
                results["items"].append(serialize_catalog_item(item))
                continue

            self.enrich_item(item)
            item.refresh_from_db()

            if item.enrichment_status == EnrichmentStatus.MATCHED:
                results["matched"] += 1
            elif item.enrichment_status == EnrichmentStatus.NOT_FOUND:
                results["not_found"] += 1
            elif item.enrichment_status == EnrichmentStatus.ERROR:
                results["error"] += 1

            results["items"].append(serialize_catalog_item(item))

        logger.info(
            "Enrichment batch complete: matched=%s not_found=%s error=%s skipped=%s total=%s",
            results["matched"],
            results["not_found"],
            results["error"],
            results["skipped"],
            len(items),
            extra={**results, "total": len(items)},
        )

        return results

    def enrich_items_force(self, items):
        """Re-run enrichment for explicit item selection, including matched rows."""
        results = {
            "matched": 0,
            "not_found": 0,
            "error": 0,
            "skipped": 0,
            "items": [],
        }

        for item in items:
            self.enrich_item(item)
            item.refresh_from_db()

            if item.enrichment_status == EnrichmentStatus.MATCHED:
                results["matched"] += 1
            elif item.enrichment_status == EnrichmentStatus.NOT_FOUND:
                results["not_found"] += 1
            elif item.enrichment_status == EnrichmentStatus.ERROR:
                results["error"] += 1

            results["items"].append(serialize_catalog_item(item))

        logger.info(
            "Forced enrichment complete: matched=%s not_found=%s error=%s total=%s",
            results["matched"],
            results["not_found"],
            results["error"],
            len(items),
            extra={**results, "total": len(items)},
        )

        return results

    def _upsert_product(self, product_data, raw_item=None, source=""):
        upc = normalize_upc(product_data.get("upc_code"))
        product = None

        # Deduplicate products by UPC identifier, not by title.
        if upc:
            product_identifier = (
                ProductIdentifier.objects.select_related("product")
                .filter(identifier_type=IdentifierType.UPC, value=upc)
                .first()
            )
            if product_identifier:
                product = product_identifier.product

        fields = self._product_fields(product_data, raw_item)

        if not fields.get("title"):
            if raw_item:
                fields["title"] = raw_item.raw_title
            else:
                raise ValueError("Product title is required")

        if product:
            for field, value in fields.items():
                setattr(product, field, value)
            product.save()
        else:
            product = Product.objects.create(**fields)

        self._sync_product_identifiers(product, product_data, raw_item, source)
        product.data_integrity_multiplier = data_integrity_multiplier(
            product,
            raw_item=raw_item,
        )
        product.save(update_fields=["data_integrity_multiplier"])
        return product

    def _sync_product_identifiers(self, product, product_data, raw_item=None, source=""):
        identifiers = []

        if product_data.get("upc_code"):
            identifiers.append(
                (IdentifierType.UPC, normalize_upc(product_data["upc_code"]), source),
            )

        # MPNs come from the manifest import, not the lookup API.
        if raw_item:
            for catalog_identifier in raw_item.identifiers.filter(
                identifier_type=IdentifierType.MPN,
            ):
                identifiers.append(
                    (IdentifierType.MPN, catalog_identifier.value, "import"),
                )

        for identifier_type, value, identifier_source in identifiers:
            ProductIdentifier.objects.update_or_create(
                identifier_type=identifier_type,
                value=value,
                defaults={
                    "product": product,
                    "source": identifier_source,
                },
            )

    def _product_fields(self, product_data, raw_item=None):
        fields = {
            "title": product_data.get("title"),
            "brand": product_data.get("brand"),
            "model": product_data.get("model"),
            "category": product_data.get("category"),
            # Prefer supplier manifest manufacturer; fall back to lookup brand.
            "manufacturer": (
                raw_item.manufacturer
                if raw_item and raw_item.manufacturer
                else product_data.get("brand")
            ),
        }

        return {key: value for key, value in fields.items() if value is not None}

    def _find_product_by_upc(self, upc):
        upc = normalize_upc(upc)
        if not upc:
            return None

        product_identifier = (
            ProductIdentifier.objects.select_related("product")
            .filter(identifier_type=IdentifierType.UPC, value=upc)
            .first()
        )
        return product_identifier.product if product_identifier else None

    def _link_item_to_product(self, item, product, now):
        product.data_integrity_multiplier = data_integrity_multiplier(
            product,
            raw_item=item,
        )
        product.save(update_fields=["data_integrity_multiplier"])

        item.product = product
        item.enrichment_status = EnrichmentStatus.MATCHED
        item.enrichment_error = None
        item.last_enrichment_attempt = now
        item.save(
            update_fields=[
                "product",
                "enrichment_status",
                "enrichment_error",
                "last_enrichment_attempt",
            ],
        )
        return item

    def _log_context(self, item):
        return {
            "catalog_item_id": item.id,
            "catalog_batch_id": item.catalog_batch_id,
        }

    def _format_enrichment_error(self, exc):
        message = str(exc).strip() or repr(exc)
        return f"{exc.__class__.__name__}: {message}"
