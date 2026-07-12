import logging

import requests

from .base import LookupProvider

logger = logging.getLogger(__name__)


class EbayProvider(LookupProvider):
    # Placeholder; not yet implemented.

    def lookup_upc(self, upc):
        logger.debug(
            "eBay UPC lookup is not implemented (upc=%s)",
            upc,
            extra={"provider": "ebay", "upc": upc},
        )

    def lookup_keywords(self, title):
        logger.debug(
            "eBay keyword lookup is not implemented (title=%s)",
            title,
            extra={"provider": "ebay", "title": title},
        )