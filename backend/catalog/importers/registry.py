"""Maps supplier_key → importer class. Add new suppliers here."""
from .direct_liquidation import DirectLiquidationImporter
from .liquidation_com import LiquidationComImporter 

IMPORTERS = {
    "direct_liquidation": {
        "name": "Direct Liquidation",
        "importer": DirectLiquidationImporter,
    },
    "liquidation_com": {
        "name": "Liquidation.com",
        "importer": LiquidationComImporter,
    },
}