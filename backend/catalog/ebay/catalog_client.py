import logging
import os

import requests

logger = logging.getLogger(__name__)

MSRP_ASPECT_NAMES = {
    "msrp",
    "manufacturer suggested retail price",
    "list price",
    "retail price",
    "suggested retail price",
}


class EbayCatalogClient:
    """Read-only Catalog API client for product reference pricing."""

    def __init__(self, api_root):
        self.api_root = api_root

    @property
    def _user_access_token(self):
        return (
            os.environ.get("EBAY_USER_ACCESS_TOKEN", "")
            or os.environ.get("EBAY_OAUTH_USER_TOKEN", "")
        )

    def has_credentials(self):
        return bool(self._user_access_token)

    def fetch_reference_retail_price(self, upc):
        if not self.has_credentials():
            return None, ""

        try:
            epid = self._search_epid(upc)
            if not epid:
                return None, ""

            return self._reference_retail_from_product(epid)
        except requests.RequestException as exc:
            logger.warning(
                "eBay catalog reference price fetch failed for upc=%s: %s",
                upc,
                exc,
                extra={"upc": upc, "api": "catalog"},
            )
            return None, ""

    def _search_epid(self, upc):
        response = requests.get(
            f"{self.api_root}/commerce/catalog/v1_beta/product_summary/search",
            params={"gtin": upc},
            headers={
                "Authorization": f"Bearer {self._user_access_token}",
                "Accept": "application/json",
            },
            timeout=10,
        )
        response.raise_for_status()
        summaries = response.json().get("productSummaries") or []
        if not summaries:
            return None

        return summaries[0].get("epid")

    def _reference_retail_from_product(self, epid):
        response = requests.get(
            f"{self.api_root}/commerce/catalog/v1_beta/product/{epid}",
            headers={
                "Authorization": f"Bearer {self._user_access_token}",
                "Accept": "application/json",
            },
            timeout=10,
        )
        response.raise_for_status()
        product = response.json()

        for aspect in product.get("aspects") or []:
            aspect_name = (aspect.get("localizedName") or "").strip().lower()
            if aspect_name not in MSRP_ASPECT_NAMES:
                continue

            values = aspect.get("localizedValues") or []
            if not values:
                continue

            price = self._parse_price(values[0])
            if price is not None:
                return price, "catalog_aspect"

        return None, ""

    def _parse_price(self, value):
        if value is None:
            return None

        cleaned = str(value).replace("$", "").replace(",", "").strip()
        if not cleaned:
            return None

        try:
            from decimal import Decimal, InvalidOperation

            amount = Decimal(cleaned)
        except (InvalidOperation, TypeError, ValueError):
            return None

        return amount if amount > 0 else None
