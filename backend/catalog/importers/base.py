from abc import ABC, abstractmethod


class CatalogImporter(ABC):
    """Parses a manifest file and yields dicts for RawCatalogItem creation."""

    @abstractmethod
    def parse(self, file):
        pass