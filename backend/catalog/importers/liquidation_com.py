import pandas as pd

from .base import CatalogImporter
from .utils import clean_value


class LiquidationComImporter(CatalogImporter):

    def parse(self, file):

        df = pd.read_csv(file)

        for _, row in df.iterrows():

            raw = {
                key: clean_value(value)
                for key, value in row.to_dict().items()
            }

            # Skip summary rows
            if not raw["UPC"]:
                continue

            yield {
                "supplier_sku": raw["UPC"],
                "upc_code": None,
                "mpn": None,
                "raw_title": raw["Description"],
                "quantity": raw["Qty"],
                "manufacturer": None,
                "raw_data": raw,
            }