from decimal import Decimal, ROUND_HALF_UP

from catalog.models import IdentifierType

DATA_INTEGRITY_MIN = Decimal("0.80")
DATA_INTEGRITY_MAX = Decimal("1.20")
CRITICAL_FIELD_BONUS_SPAN = Decimal("0.20")
SUPPLEMENTAL_BONUS = Decimal("0.05")


def assess_identifier_coverage(product, raw_item=None):
    """
    Check whether core multi-market identifiers are present on a product.

    GTIN is represented by the canonical UPC on ProductIdentifier.
    """
    product_upc = product.get_identifier_value(IdentifierType.UPC)
    manifest_upc = (
        raw_item.get_identifier_value(IdentifierType.UPC) if raw_item else None
    )
    product_mpn = product.get_identifier_value(IdentifierType.MPN)
    manifest_mpn = (
        raw_item.get_identifier_value(IdentifierType.MPN) if raw_item else None
    )

    return {
        "gtin": _present(product_upc),
        "mpn": _present(product_mpn) or _present(manifest_mpn),
        "brand": _present(product.brand),
        "manufacturer": _present(product.manufacturer),
        "model": _present(product.model),
        "manifest_upc_match": _present(product_upc)
        and _present(manifest_upc)
        and product_upc == manifest_upc,
    }


def data_integrity_multiplier(product, raw_item=None):
    """
    Data integrity multiplier from 0.80 (sparse identifiers) to 1.20 (fully mapped).

    Critical fields: GTIN/UPC, MPN, brand → 0.80–1.00
    Supplemental bonuses: manufacturer, model, manifest UPC match → up to 1.20
    """
    coverage = assess_identifier_coverage(product, raw_item)
    critical_count = sum(
        [
            coverage["gtin"],
            coverage["mpn"],
            coverage["brand"],
        ],
    )

    multiplier = (
        DATA_INTEGRITY_MIN
        + Decimal(critical_count) / Decimal("3") * CRITICAL_FIELD_BONUS_SPAN
    )

    if coverage["manufacturer"]:
        multiplier += SUPPLEMENTAL_BONUS
    if coverage["model"]:
        multiplier += SUPPLEMENTAL_BONUS
    if coverage["manifest_upc_match"]:
        multiplier += SUPPLEMENTAL_BONUS

    if multiplier > DATA_INTEGRITY_MAX:
        multiplier = DATA_INTEGRITY_MAX
    if multiplier < DATA_INTEGRITY_MIN:
        multiplier = DATA_INTEGRITY_MIN

    return multiplier.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _present(value):
    return bool(value and str(value).strip())
