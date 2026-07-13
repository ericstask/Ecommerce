import logging
import os

import requests

from catalog.ebay.app_auth import EbayAppAuth
from .base import LookupProvider

logger = logging.getLogger(__name__)


class EbayProvider(LookupProvider):
    """
    Looks up products by UPC via the eBay Catalog API or Browse API.

    Prefers the Catalog API when EBAY_USER_ACCESS_TOKEN is set (canonical product
    data). Falls back to the Browse API using an application access token from
    EBAY_APP_ID and EBAY_CERT_ID.
    """

    APP_OAUTH_SCOPE = "https://api.ebay.com/oauth/api_scope"
    MARKETPLACE_ID = "EBAY_US"

    def __init__(self):
        self._app_auth = EbayAppAuth()

    @property
    def _environment(self):
        return self._app_auth.environment

    @property
    def _api_root(self):
        return self._app_auth.api_root

    @property
    def _client_id(self):
        return self._app_auth.client_id

    @property
    def _client_secret(self):
        return self._app_auth.client_secret

    @property
    def _user_access_token(self):
        return (
            os.environ.get("EBAY_USER_ACCESS_TOKEN", "")
            or os.environ.get("EBAY_OAUTH_USER_TOKEN", "")
        )

    def lookup_upc(self, upc):
        if not self._user_access_token and (
            not self._client_id or not self._client_secret
        ):
            logger.warning(
                "eBay lookup skipped: set EBAY_USER_ACCESS_TOKEN or "
                "EBAY_APP_ID and EBAY_CERT_ID",
                extra={"provider": "ebay", "upc": upc},
            )
            return {
                "success": False,
                "provider": "ebay",
                "reason": "MISSING_CREDENTIALS",
                "message": (
                    "Set EBAY_USER_ACCESS_TOKEN or EBAY_APP_ID and EBAY_CERT_ID"
                ),
                "products": [],
            }

        if self._user_access_token:
            catalog_result = self._lookup_catalog(upc)
            if catalog_result.get("success"):
                return catalog_result

            if catalog_result.get("reason") not in {"NOT_FOUND"}:
                return catalog_result

            logger.debug(
                "eBay catalog lookup found no match for upc=%s; trying browse API",
                upc,
                extra={"provider": "ebay", "upc": upc},
            )

        if self._client_id and self._client_secret:
            return self._lookup_browse(upc)

        return catalog_result

    def lookup_keywords(self, title):
        logger.debug(
            "eBay keyword lookup is not implemented (title=%s)",
            title,
            extra={"provider": "ebay", "title": title},
        )

    def _lookup_catalog(self, upc):
        logger.debug(
            "eBay catalog UPC lookup: %s",
            upc,
            extra={"provider": "ebay", "upc": upc, "api": "catalog"},
        )

        try:
            response = requests.get(
                f"{self._api_root}/commerce/catalog/v1_beta/product_summary/search",
                params={"gtin": upc},
                headers={
                    "Authorization": f"Bearer {self._user_access_token}",
                    "Accept": "application/json",
                },
                timeout=10,
            )
        except requests.RequestException as exc:
            logger.warning(
                "eBay catalog request failed for upc=%s: %s",
                upc,
                exc,
                extra={"provider": "ebay", "upc": upc, "api": "catalog"},
            )
            return {
                "success": False,
                "provider": "ebay",
                "reason": "REQUEST_FAILED",
                "message": str(exc),
                "products": [],
            }

        if response.status_code == 404:
            return self._not_found_result(upc, api="catalog")

        try:
            response.raise_for_status()
        except requests.HTTPError as exc:
            logger.warning(
                "eBay catalog HTTP error for upc=%s: %s",
                upc,
                exc,
                extra={"provider": "ebay", "upc": upc, "api": "catalog"},
            )
            return {
                "success": False,
                "provider": "ebay",
                "reason": "HTTP_ERROR",
                "message": str(exc),
                "products": [],
            }

        data = response.json()
        product_summaries = data.get("productSummaries") or []

        if not product_summaries:
            return self._not_found_result(upc, api="catalog")

        product = self._normalize_catalog_product(product_summaries[0], upc)

        logger.debug(
            "eBay catalog matched product for upc=%s",
            upc,
            extra={"provider": "ebay", "upc": upc, "api": "catalog"},
        )

        return {
            "success": True,
            "provider": "ebay",
            "products": [product],
        }

    def _lookup_browse(self, upc):
        logger.debug(
            "eBay browse UPC lookup: %s",
            upc,
            extra={"provider": "ebay", "upc": upc, "api": "browse"},
        )

        try:
            access_token = self._app_auth.get_access_token()
            response = requests.get(
                f"{self._api_root}/buy/browse/v1/item_summary/search",
                params={"gtin": upc, "limit": 1},
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "X-EBAY-C-MARKETPLACE-ID": self.MARKETPLACE_ID,
                    "Accept": "application/json",
                },
                timeout=10,
            )
        except requests.RequestException as exc:
            logger.warning(
                "eBay browse request failed for upc=%s: %s",
                upc,
                exc,
                extra={"provider": "ebay", "upc": upc, "api": "browse"},
            )
            return {
                "success": False,
                "provider": "ebay",
                "reason": "REQUEST_FAILED",
                "message": str(exc),
                "products": [],
            }

        if response.status_code == 404:
            return self._not_found_result(upc, api="browse")

        try:
            response.raise_for_status()
        except requests.HTTPError as exc:
            logger.warning(
                "eBay browse HTTP error for upc=%s: %s",
                upc,
                exc,
                extra={"provider": "ebay", "upc": upc, "api": "browse"},
            )
            return {
                "success": False,
                "provider": "ebay",
                "reason": "HTTP_ERROR",
                "message": str(exc),
                "products": [],
            }

        data = response.json()
        item_summaries = data.get("itemSummaries") or []

        if not item_summaries:
            return self._not_found_result(upc, api="browse")

        product = self._normalize_browse_item(item_summaries[0], upc)

        logger.debug(
            "eBay browse matched product for upc=%s",
            upc,
            extra={"provider": "ebay", "upc": upc, "api": "browse"},
        )

        return {
            "success": True,
            "provider": "ebay",
            "products": [product],
        }

    def _get_app_access_token(self):
        return self._app_auth.get_access_token()

    def _normalize_catalog_product(self, product, upc):
        upc_values = product.get("upc") or product.get("gtin") or []
        upc_code = upc_values[0] if upc_values else upc
        mpn_values = product.get("mpn") or []

        images = []
        image = product.get("image") or {}
        if image.get("imageUrl"):
            images.append(image["imageUrl"])

        for additional_image in product.get("additionalImages") or []:
            image_url = additional_image.get("imageUrl")
            if image_url and image_url not in images:
                images.append(image_url)

        return {
            "upc_code": upc_code,
            "title": product.get("title"),
            "brand": product.get("brand") or self._aspect_value(product, "Brand"),
            "model": self._aspect_value(product, "Model") or (
                mpn_values[0] if mpn_values else None
            ),
            "category": None,
            "description": product.get("description") or product.get("title"),
            "images": images or None,
        }

    def _normalize_browse_item(self, item, upc):
        categories = item.get("categories") or []
        category = categories[-1]["categoryName"] if categories else None

        images = []
        image = item.get("image") or {}
        if image.get("imageUrl"):
            images.append(image["imageUrl"])

        for thumbnail in item.get("thumbnailImages") or []:
            image_url = thumbnail.get("imageUrl")
            if image_url and image_url not in images:
                images.append(image_url)

        return {
            "upc_code": upc,
            "title": item.get("title"),
            "brand": None,
            "model": None,
            "category": category,
            "description": item.get("shortDescription"),
            "images": images or None,
        }

    def _aspect_value(self, product, aspect_name):
        for aspect in product.get("aspects") or []:
            if aspect.get("localizedName") == aspect_name:
                values = aspect.get("localizedValues") or []
                if values:
                    return values[0]
        return None

    def _not_found_result(self, upc, api="ebay"):
        logger.info(
            "eBay %s found no products for upc=%s",
            api,
            upc,
            extra={"provider": "ebay", "upc": upc, "api": api},
        )
        return {
            "success": False,
            "provider": "ebay",
            "reason": "NOT_FOUND",
            "message": "No products found",
            "products": [],
        }
