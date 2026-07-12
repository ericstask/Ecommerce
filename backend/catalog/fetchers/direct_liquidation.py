import logging

import requests

from .base import CatalogFetcher

logger = logging.getLogger(__name__)


class DirectLiquidationCatalogFetcher(CatalogFetcher):
    """
    Fetches listings from Direct Liquidation's catalog API.

    Paginates via offset/size POST requests. Normalizes Elasticsearch-style
    hits into the common listing dict expected by CatalogFetchService.
    """

    API_URL = "https://www.directliquidation.com/api/catalog/product"
    MEDIA_BASE_URL = "https://www.directliquidation.com/media"
    SUPPLIER_KEY = "direct_liquidation"

    def iter_listings(self, page_size=40, max_pages=None):
        offset = 0
        pages_fetched = 0

        while True:
            if max_pages is not None and pages_fetched >= max_pages:
                break

            response = requests.post(
                self.API_URL,
                json={"size": page_size, "from": offset},
                headers={"Content-Type": "application/json"},
                timeout=30,
            )
            response.raise_for_status()
            payload = response.json()

            hits = payload.get("hits", {}).get("hits", [])
            if not hits:
                break

            listings = [self._normalize_listing(hit["_source"]) for hit in hits]
            logger.debug(
                "Fetched %s listings from Direct Liquidation (offset=%s)",
                len(listings),
                offset,
            )
            yield listings

            offset += page_size
            pages_fetched += 1

            if len(hits) < page_size:
                break

    def _normalize_listing(self, source):
        price = source.get("price") or {}
        msrp = source.get("msrp") or {}
        path = source.get("path") or {}
        manifest_path = source.get("manifest")

        listing_url = path.get("US", "")
        if not listing_url and source.get("slug"):
            listing_url = f"https://www.directliquidation.com/p/{source['slug']}/"

        manifest_url = ""
        if manifest_path:
            manifest_url = f"{self.MEDIA_BASE_URL}{manifest_path}"

        category_names = [
            category["name"]
            for category in source.get("category", [])
            if category.get("name")
        ]

        return {
            "supplier_key": self.SUPPLIER_KEY,
            "external_id": str(source["sku"]),
            "title": source.get("name", ""),
            "asking_price": price.get("US"),
            "msrp": msrp.get("US"),
            "units": source.get("units"),
            "condition": source.get("condition") or "",
            "vendor": self._extract_vendor(source),
            "location": self._extract_location(source),
            "listing_url": listing_url,
            "manifest_url": manifest_url,
            "category": category_names[-1] if category_names else "",  # leaf category
            "package_count": source.get("packages_count"),
            "package_type": source.get("packages_type") or "",
            "raw_data": source,
        }

    def _extract_vendor(self, source):
        brands = source.get("brands_collection") or []
        if brands:
            return brands[0].get("name") or ""

        # Fallback: vendor is often the suffix after " - " in the listing title.
        name = source.get("name", "")
        if " - " in name:
            return name.rsplit(" - ", 1)[-1].strip()

        return ""

    def _extract_location(self, source):
        packages = source.get("packages") or []
        if not packages:
            return ""

        package = packages[0]
        return package.get("state") or package.get("facility") or ""
