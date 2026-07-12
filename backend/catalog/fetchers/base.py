from abc import ABC, abstractmethod


class CatalogFetcher(ABC):
    """Yields pages of normalized listing dicts from a supplier catalog API."""

    @abstractmethod
    def iter_listings(self, page_size=40, max_pages=None):
        pass
