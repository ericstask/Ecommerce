import pandas as pd
from .base import CatalogImporter
from .utils import clean_value


class DirectLiquidationImporter(CatalogImporter):

    def parse(self, file):

        df = pd.read_excel(file)

        for _, row in df.iterrows():

            raw = {
                key: clean_value(value)
                for key, value in row.to_dict().items()
            }

            yield {
                "supplier_sku": None,
                "mpn": raw["Model"],
                "upc_code": str(raw["UPC"]) if raw["UPC"] is not None else None,
                "raw_title": raw["Title"],
                "quantity": raw["Quantity"],
                'manufacturer': raw["Manufacturer"],
                "raw_data": raw,
            }
