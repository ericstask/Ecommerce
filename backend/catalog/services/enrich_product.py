from catalog.lookup.registry import LOOKUP_PROVIDERS


class ProductEnrichmentService:

    def lookup_by_upc(self, upc):

        for provider in LOOKUP_PROVIDERS:

            result = provider.lookup_upc(upc)

            if result:
                return result

        return {
            "confidence": 0,
            "provider": None,
            "product": None
        }