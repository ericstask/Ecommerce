from abc import ABC, abstractmethod


class LookupProvider(ABC):
    """Looks up product data by UPC. Returns a normalized result dict."""

    @abstractmethod
    def lookup_upc(self, upc):
        pass