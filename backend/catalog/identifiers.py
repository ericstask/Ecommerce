import math


def normalize_upc(value):
    """
    Normalize a UPC/GTIN value to a canonical digit string.

    Excel manifests often store UPCs as numeric cells, which strips leading
    zeros (e.g. 044376296513 becomes 44376296513). UPC-A values with fewer
    than 12 digits are zero-padded on import.
    """
    if value is None:
        return None

    if isinstance(value, float):
        if math.isnan(value):
            return None
        if value.is_integer():
            value = int(value)

    text = str(value).strip()
    if not text:
        return None

    if "." in text:
        whole, fractional = text.split(".", 1)
        if fractional.strip("0") == "":
            text = whole

    digits = "".join(character for character in text if character.isdigit())
    if not digits:
        return None

    if len(digits) <= 12:
        return digits.zfill(12)

    return digits
