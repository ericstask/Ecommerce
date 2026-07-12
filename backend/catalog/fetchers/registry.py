"""Maps supplier_key → fetcher class. Add new suppliers here."""
from .direct_liquidation import DirectLiquidationCatalogFetcher

FETCHERS = {
    "direct_liquidation": {
        "name": "Direct Liquidation",
        "fetcher": DirectLiquidationCatalogFetcher,
    },
}
