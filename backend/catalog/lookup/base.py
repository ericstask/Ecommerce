from abc import ABC, abstractmethod


class LookupProvider(ABC):

    @abstractmethod
    def lookup_upc(self, upc):
        pass