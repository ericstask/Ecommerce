import logging

import requests

logger = logging.getLogger(__name__)


class EbayItemDetailsClient:
    """Bulk item detail fetches from the eBay Browse API."""

    MAX_ITEM_IDS = 20
    MARKETPLACE_ID = "EBAY_US"

    def __init__(self, api_root, auth):
        self.api_root = api_root
        self.auth = auth

    def fetch_listing_details(self, item_ids):
        """
        Bulk getItems fetch for fields not present in item_summary/search.

        Returns {item_id: {returnTerms, estimatedAvailabilities, quantityLimitPerBuyer}}.
        """
        if not item_ids:
            return {}

        details_by_item_id = {}
        for chunk_start in range(0, len(item_ids), self.MAX_ITEM_IDS):
            chunk = item_ids[chunk_start : chunk_start + self.MAX_ITEM_IDS]
            details_by_item_id.update(self._fetch_listing_details_chunk(chunk))

        return details_by_item_id

    def fetch_return_terms(self, item_ids):
        if not item_ids:
            return {}

        return {
            item_id: details.get("returnTerms")
            for item_id, details in self.fetch_listing_details(item_ids).items()
        }

    def _fetch_listing_details_chunk(self, item_ids):
        access_token = self.auth.get_access_token()
        response = requests.get(
            f"{self.api_root}/buy/browse/v1/item/",
            params={"item_ids": ",".join(item_ids)},
            headers={
                "Authorization": f"Bearer {access_token}",
                "X-EBAY-C-MARKETPLACE-ID": self.MARKETPLACE_ID,
                "Accept": "application/json",
            },
            timeout=15,
        )
        response.raise_for_status()

        details_by_item_id = {}
        for item in response.json().get("items") or []:
            item_id = item.get("itemId")
            if item_id:
                details_by_item_id[item_id] = {
                    "returnTerms": item.get("returnTerms"),
                    "estimatedAvailabilities": item.get("estimatedAvailabilities"),
                    "quantityLimitPerBuyer": item.get("quantityLimitPerBuyer"),
                }

        return details_by_item_id
