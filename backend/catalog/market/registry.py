"""Maps marketplace key → market data provider class."""
from catalog.models import Marketplace

from .ebay_browse import EbayBrowseMarketProvider

MARKET_PROVIDERS = {
    Marketplace.EBAY: EbayBrowseMarketProvider,
}
