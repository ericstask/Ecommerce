import logging

import requests

from .base import LookupProvider

logger = logging.getLogger(__name__)


class UPCItemDBProvider(LookupProvider):

    BASE_URL = "https://api.upcitemdb.com/prod/trial/lookup"
    MAX_BATCH_SIZE = 2  # Trial API limit; increase when on a paid plan

    def _chunks(self, items):
        for i in range(0, len(items), self.MAX_BATCH_SIZE):
            yield items[i:i + self.MAX_BATCH_SIZE]

    def lookup_upc(self, upc):
        return self.lookup_upcs([upc])

    def lookup_upcs(self, upcs):

        all_products = []
        last_rate_limit = None

        success = False

        for batch in self._chunks(upcs):
            logger.debug("Looking up UPC batch: %s", batch)

            result = self._lookup_batch(batch)

            last_rate_limit = result.get("rate_limit")

            if result["success"]:
                success = True
                all_products.extend(result["products"])

        return {
            "success": success,
            "provider": "upcitemdb",
            "products": all_products,
            "rate_limit": last_rate_limit,
        }

    def _lookup_batch(self, upcs):
        logger.debug("UPCItemDB lookup (%s): %s", len(upcs), upcs)

        try:
            response = requests.get(
                self.BASE_URL,
                params={
                    "upc": ",".join(upcs)
                },
                headers={
                    "Accept": "application/json",
                    "Accept-Encoding": "gzip,deflate",
                },
                timeout=10,
            )

        except requests.RequestException as e:
            logger.warning(
                "UPCItemDB request failed for upcs=%s: %s",
                upcs,
                e,
                extra={"provider": "upcitemdb", "upcs": upcs},
            )
            return {
                "success": False,
                "provider": "upcitemdb",
                "reason": "REQUEST_FAILED",
                "message": str(e),
                "products": [],
            }


        rate_limit = {
            "limit": response.headers.get("X-RateLimit-Limit"),
            "remaining": response.headers.get("X-RateLimit-Remaining"),
            "reset": response.headers.get("X-RateLimit-Reset"),
        }


        if response.status_code == 404:
            logger.info(
                "UPCItemDB found no products for upcs=%s",
                upcs,
                extra={"provider": "upcitemdb", "upcs": upcs},
            )
            return {
                "success": False,
                "provider": "upcitemdb",
                "reason": "NOT_FOUND",
                "message": "No products found",
                "products": [],
                "rate_limit": rate_limit,
            }


        response.raise_for_status()

        data = response.json()


        products = []

        for item in data.get("items", []):

            products.append({
                "upc_code": item.get("upc"),
                "title": item.get("title"),
                "brand": item.get("brand"),
                "model": item.get("model"),
                "category": item.get("category"),
                "description": item.get("description"),
                "images": item.get("images"),
            })

        logger.debug(
            "UPCItemDB matched %s products for upcs=%s",
            len(products),
            upcs,
            extra={"provider": "upcitemdb", "upcs": upcs, "match_count": len(products)},
        )

        return {
            "success": True,
            "provider": "upcitemdb",
            "products": products,
            "rate_limit": rate_limit,
        }