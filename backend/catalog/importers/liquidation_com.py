import logging

import pandas as pd

from catalog.models import IdentifierType

from .base import CatalogImporter
from .utils import clean_value

logger = logging.getLogger(__name__)


class LiquidationComImporter(CatalogImporter):
    """
    Parses Liquidation.com CSV manifests.

    Expects columns: Description, Qty, UPC (column name is misleading — values
    are LPNs, not UPCs).
    """

    def parse(self, file):
        logger.info(
            "Parsing Liquidation.com manifest: %s",
            file,
            extra={"supplier": "liquidation_com", "file": file},
        )

        df = pd.read_csv(file)
        row_count = 0
        skipped_rows = 0

        for _, row in df.iterrows():

            raw = {
                key: clean_value(value)
                for key, value in row.to_dict().items()
            }

            # "UPC" column holds LPN values; skip rows with no identifier.
            if not raw["UPC"]:
                skipped_rows += 1
                logger.debug(
                    "Skipping row without LPN in Liquidation.com manifest: %s",
                    file,
                    extra={"supplier": "liquidation_com", "file": file},
                )
                continue

            yield {
                "raw_title": raw["Description"],
                "quantity": raw["Qty"],
                "manufacturer": None,
                "raw_data": raw,
                # Liquidation.com's "UPC" column actually contains LPN values.
                "identifiers": [
                    {
                        "type": IdentifierType.LPN,
                        "value": raw["UPC"],
                    }
                ],
            }
            row_count += 1

        logger.info(
            "Parsed %s rows from Liquidation.com manifest: %s (skipped=%s)",
            row_count,
            file,
            skipped_rows,
            extra={
                "supplier": "liquidation_com",
                "file": file,
                "row_count": row_count,
                "skipped_rows": skipped_rows,
            },
        )
