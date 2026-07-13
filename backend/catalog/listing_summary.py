from decimal import Decimal


def supplier_listing_summary(listing):
    """
    Build display fields for a batch's linked SupplierListing.

    Supplier-specific extractors read normalized model fields plus raw_data
    for values that are not yet first-class columns.
    """
    if listing is None:
        return None

    extractors = {
        "direct_liquidation": _direct_liquidation_summary,
    }
    return extractors.get(listing.supplier_key, _generic_summary)(listing)


def _generic_summary(listing):
    return {
        "title": listing.title,
        "asking_price": listing.asking_price,
        "highest_offer": None,
        "lot_size": _format_lot_size(listing),
        "condition": listing.condition or None,
        "listing_url": listing.listing_url or None,
    }


def _direct_liquidation_summary(listing):
    return {
        "title": listing.title,
        "asking_price": listing.asking_price,
        "highest_offer": _direct_liquidation_highest_offer(listing.raw_data),
        "lot_size": _format_lot_size(listing),
        "condition": listing.condition or None,
        "listing_url": listing.listing_url or None,
    }


def _direct_liquidation_highest_offer(raw_data):
    if not raw_data:
        return None

    statistic = raw_data.get("statistic") or {}
    region = statistic.get("US") or statistic
    bid_max = ((region.get("bid") or {}).get("total") or {}).get("max")
    if not isinstance(bid_max, dict):
        return None

    price = bid_max.get("price")
    if price is None:
        return None

    return Decimal(str(price))


def _format_lot_size(listing):
    if listing.package_count is not None and listing.package_type:
        package_label = listing.package_type
        if listing.package_count != 1 and not package_label.endswith("s"):
            package_label = f"{package_label}s"
        return f"{listing.package_count} {package_label}"

    if listing.units is not None:
        unit_label = "unit" if listing.units == 1 else "units"
        return f"{listing.units} {unit_label}"

    return None
