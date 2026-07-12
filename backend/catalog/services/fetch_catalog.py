"""
Sync active supplier listings from external catalog APIs.

Fetches paginated listings via registered fetchers, upserts them into
SupplierListing, then deactivates any previously-active listings that
were not seen in this run (i.e. removed from the supplier catalog).
"""
import logging
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from catalog.fetchers.registry import FETCHERS
from catalog.models import SupplierListing

logger = logging.getLogger(__name__)


class CatalogFetchService:

    def fetch_supplier(self, supplier_key, page_size=40, max_pages=None):
        if supplier_key not in FETCHERS:
            raise ValueError(
                f"Unknown supplier '{supplier_key}'. "
                f"Available suppliers: {', '.join(FETCHERS)}",
            )

        fetcher = FETCHERS[supplier_key]["fetcher"]()
        now = timezone.now()
        seen_external_ids = set()
        results = {
            "created": 0,
            "updated": 0,
            "total": 0,
            "deactivated": 0,
        }

        for listing_page in fetcher.iter_listings(
            page_size=page_size,
            max_pages=max_pages,
        ):
            for listing_data in listing_page:
                created = self._upsert_listing(listing_data, now)
                seen_external_ids.add(listing_data["external_id"])
                results["total"] += 1

                if created:
                    results["created"] += 1
                else:
                    results["updated"] += 1

        # Listings absent from this fetch are no longer offered — mark inactive
        # rather than deleting, so we retain history and linked import batches.
        results["deactivated"] = (
            SupplierListing.objects.filter(
                supplier_key=supplier_key,
                is_active=True,
            )
            .exclude(external_id__in=seen_external_ids)
            .update(is_active=False, last_fetched_at=now)
        )

        logger.info(
            "Catalog fetch complete for %s: created=%s updated=%s total=%s deactivated=%s",
            supplier_key,
            results["created"],
            results["updated"],
            results["total"],
            results["deactivated"],
            extra={
                "supplier_key": supplier_key,
                "listings_created": results["created"],
                "listings_updated": results["updated"],
                "listings_total": results["total"],
                "listings_deactivated": results["deactivated"],
            },
        )

        return results

    @transaction.atomic
    def _upsert_listing(self, listing_data, fetched_at):
        defaults = {
            "title": listing_data["title"],
            "asking_price": self._to_decimal(listing_data.get("asking_price")),
            "msrp": self._to_decimal(listing_data.get("msrp")),
            "units": listing_data.get("units"),
            "condition": listing_data.get("condition") or "",
            "vendor": listing_data.get("vendor") or "",
            "location": listing_data.get("location") or "",
            "listing_url": listing_data.get("listing_url") or "",
            "manifest_url": listing_data.get("manifest_url") or "",
            "category": listing_data.get("category") or "",
            "package_count": listing_data.get("package_count"),
            "package_type": listing_data.get("package_type") or "",
            "raw_data": listing_data.get("raw_data"),
            "is_active": True,
            "last_fetched_at": fetched_at,
        }

        _listing, created = SupplierListing.objects.update_or_create(
            supplier_key=listing_data["supplier_key"],
            external_id=listing_data["external_id"],
            defaults=defaults,
        )
        return created

    def _to_decimal(self, value):
        if value is None or value == "":
            return None

        try:
            return Decimal(str(value))
        except (InvalidOperation, TypeError, ValueError):
            return None
