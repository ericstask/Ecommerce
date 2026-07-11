from abc import ABC, abstractmethod


class CatalogImporter(ABC):

    @abstractmethod
    def parse(self, file):
        pass