from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

from catalog.listing_summary import supplier_listing_summary


def compute_lot_metrics(
    *,
    catalog_items,
    item_results,
    supplier_listing=None,
):
    """
    Aggregate lot-level metrics from manifest rows, supplier listing data,
    per-item scores, and eBay snapshot fields.

    Returns a dict of metrics suitable for ranking Direct Liquidation lots.
    Values are Decimal where numeric; None when inputs are insufficient.
    """
    items_by_id = {item.id: item for item in catalog_items}
    listing_summary = supplier_listing_summary(supplier_listing)

    total_manifest_units = _total_manifest_units(catalog_items)
    scorable_units = _scorable_units(item_results)
    scorable_lines = sum(1 for result in item_results if result.get("scorable"))

    manifest_retail_total = _manifest_retail_total(catalog_items)
    market_retail_total = _market_retail_total(item_results)
    estimated_resale_total = _estimated_ebay_resale_total(item_results)

    # DL manifests omit per-line retail; fall back to eBay reference retail so the
    # ask-vs-retail signal still feeds the financial pillar.
    retail_total_for_ratio = (
        manifest_retail_total
        if manifest_retail_total is not None
        else market_retail_total
    )

    asking_price = (
        listing_summary["asking_price"]
        if listing_summary
        else None
    )
    msrp = supplier_listing.msrp if supplier_listing else None
    highest_offer = (
        listing_summary["highest_offer"]
        if listing_summary
        else None
    )

    weighted = _weighted_item_aggregates(item_results)

    metrics = {
        "scorable_line_coverage_percent": _coverage_percent(
            scorable_lines,
            len(catalog_items),
        ),
        "scorable_unit_coverage_percent": _coverage_percent(
            scorable_units,
            total_manifest_units,
        ),
        "manifest_retail_total": _money(manifest_retail_total),
        "market_retail_total": _money(market_retail_total),
        "estimated_ebay_resale_total": _money(estimated_resale_total),
        "asking_price_to_retail_ratio": _ratio(asking_price, retail_total_for_ratio),
        "supplier_msrp_discount_percent": _discount_percent(msrp, asking_price),
        "highest_offer_gap_percent": _discount_percent(asking_price, highest_offer),
        "estimated_gross_profit": _gross_profit(
            estimated_resale_total,
            asking_price,
        ),
        "estimated_gross_margin_percent": _margin_percent(
            estimated_resale_total,
            asking_price,
        ),
        "cost_per_manifest_unit": _ratio(asking_price, total_manifest_units),
        "estimated_resale_multiple": _ratio(estimated_resale_total, asking_price),
        "weighted_avg_wholesale_cushion_percent": weighted["wholesale_cushion_percent"],
        "weighted_avg_competition_penalty": weighted["competition_penalty"],
        "weighted_avg_data_integrity_multiplier": weighted["data_integrity_multiplier"],
        "weighted_avg_liquidation_saturation_penalty": weighted[
            "liquidation_saturation_penalty"
        ],
        "category_concentration_index": _category_concentration_index(catalog_items),
        "unique_product_count": weighted["unique_product_count"],
        "composite_lot_score": None,
    }

    metrics["composite_lot_score"] = composite_lot_score(
        item_lot_score=weighted.get("item_lot_score"),
        metrics=metrics,
    )

    return metrics


def composite_lot_score(*, item_lot_score, metrics):
    """
    Blend item-level opportunity score with lot financial and risk metrics.

    When financial inputs are missing, falls back to the item lot score alone.
    """
    if item_lot_score is None:
        return None

    item_lot_score = Decimal(item_lot_score)
    financial_score = _financial_opportunity_score(metrics)
    risk_score = _market_risk_score(metrics)

    if financial_score is None and risk_score is None:
        return _quantize(item_lot_score)

    components = [item_lot_score]
    weights = [Decimal("0.50")]

    if financial_score is not None:
        components.append(financial_score)
        weights.append(Decimal("0.30"))

    if risk_score is not None:
        components.append(risk_score)
        weights.append(Decimal("0.20"))

    weight_total = sum(weights)
    blended = sum(
        component * (weight / weight_total)
        for component, weight in zip(components, weights)
    )
    return _quantize(min(Decimal("100"), max(Decimal("0"), blended)))


def _financial_opportunity_score(metrics):
    scores = []

    margin = metrics.get("estimated_gross_margin_percent")
    if margin is not None:
        margin = Decimal(margin)
        if margin >= Decimal("50"):
            scores.append(Decimal("90"))
        elif margin >= Decimal("25"):
            scores.append(Decimal("75"))
        elif margin >= Decimal("10"):
            scores.append(Decimal("60"))
        elif margin >= Decimal("0"):
            scores.append(Decimal("45"))
        else:
            scores.append(Decimal("20"))

    resale_multiple = metrics.get("estimated_resale_multiple")
    if resale_multiple is not None:
        resale_multiple = Decimal(resale_multiple)
        if resale_multiple >= Decimal("2.0"):
            scores.append(Decimal("90"))
        elif resale_multiple >= Decimal("1.5"):
            scores.append(Decimal("75"))
        elif resale_multiple >= Decimal("1.2"):
            scores.append(Decimal("60"))
        elif resale_multiple >= Decimal("1.0"):
            scores.append(Decimal("45"))
        else:
            scores.append(Decimal("25"))

    ask_to_retail = metrics.get("asking_price_to_retail_ratio")
    if ask_to_retail is not None:
        ask_to_retail = Decimal(ask_to_retail)
        if ask_to_retail <= Decimal("0.10"):
            scores.append(Decimal("90"))
        elif ask_to_retail <= Decimal("0.20"):
            scores.append(Decimal("75"))
        elif ask_to_retail <= Decimal("0.35"):
            scores.append(Decimal("60"))
        elif ask_to_retail <= Decimal("0.50"):
            scores.append(Decimal("45"))
        else:
            scores.append(Decimal("25"))

    msrp_discount = metrics.get("supplier_msrp_discount_percent")
    if msrp_discount is not None:
        msrp_discount = Decimal(msrp_discount)
        if msrp_discount >= Decimal("90"):
            scores.append(Decimal("85"))
        elif msrp_discount >= Decimal("75"):
            scores.append(Decimal("70"))
        elif msrp_discount >= Decimal("50"):
            scores.append(Decimal("55"))
        else:
            scores.append(Decimal("35"))

    if not scores:
        return None

    return _quantize(sum(scores) / Decimal(len(scores)))


def _market_risk_score(metrics):
    scores = []

    coverage = metrics.get("scorable_unit_coverage_percent")
    if coverage is not None:
        coverage = Decimal(coverage)
        scores.append(min(Decimal("100"), max(Decimal("0"), coverage)))

    competition = metrics.get("weighted_avg_competition_penalty")
    if competition is not None:
        competition = Decimal(competition)
        scores.append((Decimal("1") - competition) * Decimal("100"))

    saturation = metrics.get("weighted_avg_liquidation_saturation_penalty")
    if saturation is not None:
        saturation = Decimal(saturation)
        scores.append((Decimal("1") - saturation) * Decimal("100"))

    integrity = metrics.get("weighted_avg_data_integrity_multiplier")
    if integrity is not None:
        scores.append(Decimal(integrity) * Decimal("100"))

    concentration = metrics.get("category_concentration_index")
    if concentration is not None:
        concentration = Decimal(concentration)
        scores.append((Decimal("1") - concentration) * Decimal("100"))

    if not scores:
        return None

    return _quantize(sum(scores) / Decimal(len(scores)))


def _weighted_item_aggregates(item_results):
    weighted_total = Decimal("0")
    weight_sum = 0
    unique_products = set()

    cushion_total = Decimal("0")
    competition_total = Decimal("0")
    integrity_total = Decimal("0")
    saturation_total = Decimal("0")

    cushion_weights = 0
    competition_weights = 0
    integrity_weights = 0
    saturation_weights = 0

    for result in item_results:
        if not result.get("scorable"):
            continue

        quantity = max(int(result.get("quantity") or 1), 1)
        weighted_total += Decimal(result["adjusted_score"]) * Decimal(quantity)
        weight_sum += quantity

        product_id = result.get("product_id")
        if product_id is not None:
            unique_products.add(product_id)

        components = result.get("components") or {}
        snapshot_metrics = result.get("snapshot_metrics") or {}

        cushion = components.get("wholesale_cushion_percent")
        if cushion is not None:
            cushion_total += Decimal(cushion) * Decimal(quantity)
            cushion_weights += quantity

        competition = components.get("competition_penalty")
        if competition is not None:
            competition_total += Decimal(competition) * Decimal(quantity)
            competition_weights += quantity

        integrity = result.get("data_integrity_multiplier")
        if integrity is not None:
            integrity_total += Decimal(integrity) * Decimal(quantity)
            integrity_weights += quantity

        saturation = snapshot_metrics.get("liquidation_saturation_penalty")
        if saturation is not None:
            saturation_total += Decimal(saturation) * Decimal(quantity)
            saturation_weights += quantity

    item_lot_score = None
    if weight_sum > 0:
        item_lot_score = _quantize(weighted_total / Decimal(weight_sum))

    return {
        "item_lot_score": item_lot_score,
        "wholesale_cushion_percent": _weighted_mean(cushion_total, cushion_weights),
        "competition_penalty": _weighted_mean(competition_total, competition_weights),
        "data_integrity_multiplier": _weighted_mean(integrity_total, integrity_weights),
        "liquidation_saturation_penalty": _weighted_mean(
            saturation_total,
            saturation_weights,
        ),
        "unique_product_count": len(unique_products),
    }


def _manifest_retail_total(catalog_items):
    total = Decimal("0")
    found = False

    for item in catalog_items:
        line_total = manifest_line_retail_total(item)
        if line_total is None:
            continue
        total += line_total
        found = True

    return total if found else None


def manifest_line_retail_total(item):
    raw_data = item.raw_data or {}
    quantity = max(int(item.quantity or 1), 1)

    extended = raw_data.get("Extended RetailPrice")
    if extended is not None:
        return Decimal(str(extended))

    retail = raw_data.get("RetailPrice")
    if retail is not None:
        return Decimal(str(retail)) * Decimal(quantity)

    return None


def _estimated_ebay_resale_total(item_results):
    total = Decimal("0")
    found = False

    for result in item_results:
        if not result.get("scorable"):
            continue

        snapshot_metrics = result.get("snapshot_metrics") or {}
        lowest_price = snapshot_metrics.get("lowest_active_price")
        if lowest_price is None:
            continue

        quantity = max(int(result.get("quantity") or 1), 1)
        total += Decimal(lowest_price) * Decimal(quantity)
        found = True

    return total if found else None


def _market_retail_total(item_results):
    """
    Sum eBay reference retail across scorable items, quantity-weighted.

    A manifest-independent retail anchor so suppliers (like Direct Liquidation)
    that omit per-line retail still get an ask-vs-retail signal.
    """
    total = Decimal("0")
    found = False

    for result in item_results:
        if not result.get("scorable"):
            continue

        snapshot_metrics = result.get("snapshot_metrics") or {}
        reference_retail = snapshot_metrics.get("reference_retail_price")
        if reference_retail is None:
            continue

        quantity = max(int(result.get("quantity") or 1), 1)
        total += Decimal(reference_retail) * Decimal(quantity)
        found = True

    return total if found else None


def _category_concentration_index(catalog_items):
    category_units = defaultdict(int)
    total_units = 0

    for item in catalog_items:
        raw_data = item.raw_data or {}
        category = raw_data.get("Category") or "Unknown"
        quantity = max(int(item.quantity or 1), 1)
        category_units[str(category)] += quantity
        total_units += quantity

    if total_units == 0:
        return None

    shares = [
        Decimal(units) / Decimal(total_units)
        for units in category_units.values()
    ]
    hhi = sum(share * share for share in shares)
    return hhi.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _total_manifest_units(catalog_items):
    return sum(max(int(item.quantity or 1), 1) for item in catalog_items)


def _scorable_units(item_results):
    return sum(
        max(int(result.get("quantity") or 1), 1)
        for result in item_results
        if result.get("scorable")
    )


def _coverage_percent(numerator, denominator):
    if not denominator:
        return None
    return _quantize(Decimal(numerator) / Decimal(denominator) * Decimal("100"))


def _ratio(numerator, denominator):
    if numerator is None or not denominator:
        return None
    return _quantize(Decimal(numerator) / Decimal(denominator), places=4)


def _discount_percent(base, value):
    if base is None or value is None:
        return None

    base = Decimal(base)
    value = Decimal(value)
    if base <= 0:
        return None

    return _quantize((base - value) / base * Decimal("100"))


def _gross_profit(estimated_resale_total, asking_price):
    if estimated_resale_total is None or asking_price is None:
        return None
    return _money(Decimal(estimated_resale_total) - Decimal(asking_price))


def _margin_percent(estimated_resale_total, asking_price):
    if estimated_resale_total is None or asking_price is None:
        return None

    asking_price = Decimal(asking_price)
    if asking_price <= 0:
        return None

    profit = Decimal(estimated_resale_total) - asking_price
    return _quantize(profit / asking_price * Decimal("100"))


def _weighted_mean(total, weight):
    if not weight:
        return None
    return _quantize(total / Decimal(weight))


def _money(value):
    if value is None:
        return None
    return _quantize(Decimal(value), places=2)


def _quantize(value, places=2):
    if value is None:
        return None
    quantizer = Decimal("1").scaleb(-places)
    return Decimal(value).quantize(quantizer, rounding=ROUND_HALF_UP)
