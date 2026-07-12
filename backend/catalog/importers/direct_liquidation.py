import logging

import pandas as pd

from catalog.models import IdentifierType

from .base import CatalogImporter
from .utils import clean_value

logger = logging.getLogger(__name__)


class DirectLiquidationImporter(CatalogImporter):
    """
    Parses Direct Liquidation Excel manifests (.xlsx).

    Expects columns: Title, Quantity, Manufacturer, Model, UPC.
    """

    def parse(self, file):
        logger.info(
            "Parsing Direct Liquidation manifest: %s",
            file,
            extra={"supplier": "direct_liquidation", "file": file},
        )

        df = pd.read_excel(file)
        row_count = 0

        for _, row in df.iterrows():

            raw = {
                key: clean_value(value)
                for key, value in row.to_dict().items()
            }

            identifiers = []

            if raw["Model"] is not None:
                identifiers.append({
                    "type": IdentifierType.MPN,
                    "value": raw["Model"],
                })

            if raw["UPC"] is not None:
                identifiers.append({
                    "type": IdentifierType.UPC,
                    # Excel may store UPCs as floats; normalize to string.
                    "value": str(raw["UPC"]),
                })

            yield {
                "raw_title": raw["Title"],
                "quantity": raw["Quantity"],
                "manufacturer": raw["Manufacturer"],
                "raw_data": raw,
                "identifiers": identifiers,
            }
            row_count += 1

        logger.info(
            "Parsed %s rows from Direct Liquidation manifest: %s",
            row_count,
            file,
            extra={
                "supplier": "direct_liquidation",
                "file": file,
                "row_count": row_count,
            },
        )
