from .upcitemdb import UPCItemDBProvider
from .ebay import EbayProvider

LOOKUP_PROVIDERS = [
    UPCItemDBProvider(),
    EbayProvider(),
]