from decimal import Decimal, ROUND_HALF_UP

from catalog.market.metrics import (
    competition_penalty,
    demand_density_boost,
    fresh_market_boost,
    market_liquidity_boost,
    price_retention_boost,
    shipping_margin_pressure,
    title_optimization_bonus_points,
    visual_trust_bonus_points,
    wholesale_pricing_cushion,
    shipping_window_bonus_points,
)
from catalog.scoring.data_integrity import data_integrity_multiplier

BASE_SCORE = Decimal("50")
MAX_OPPORTUNITY_POINTS = Decimal("75")
MAX_PENALTY_POINTS = Decimal("45")
MAX_MARGIN_POINTS = Decimal("20")
MIN_MARGIN_POINTS = Decimal("-25")
SCORE_MIN = Decimal("0")
SCORE_MAX = Decimal("100")

WATCH_ATTENTION_WEIGHT = Decimal("10")
SHIPPING_EDGE_WEIGHT = Decimal("8")
CASUAL_SELLER_WEIGHT = Decimal("8")
LISTING_STABILITY_WEIGHT = Decimal("5")
TURNOVER_WEIGHT = Decimal("8")
VELOCITY_WEIGHT = Decimal("8")
CLUSTER_TIGHTNESS_WEIGHT = Decimal("5")
DEMAND_DENSITY_WEIGHT = Decimal("10")
PRICE_RETENTION_WEIGHT = Decimal("6")
MARKET_LIQUIDITY_WEIGHT = Decimal("5")
FRESH_MARKET_WEIGHT = Decimal("5")


def _decimal(value):
    if value is None:
        return None
    return Decimal(value)


def _boost_points(boost, weight):
    if boost is None:
        return Decimal("0")
    return Decimal(boost) * weight


def market_demand_boosts(snapshot):
    """
    Compute DL-safe opportunity boosts derived purely from stored eBay snapshot
    fields (no manifest cost/weight required).
    """
    return {
        "demand_density_boost": demand_density_boost(
            snapshot.top_listings_watch_count,
            snapshot.total_listings_count,
        ),
        "price_retention_boost": price_retention_boost(
            snapshot.ebay_price_delta_percent,
        ),
        "market_liquidity_boost": market_liquidity_boost(
            snapshot.total_listings_count,
        ),
        "fresh_market_boost": fresh_market_boost(
            snapshot.fresh_listing_percent,
        ),
    }


def margin_points_from_cushion(cushion_percent):
    """
    Translate wholesale vs eBay pricing cushion into a margin component.

    Positive cushion means wholesale sits further below MSRP than the eBay floor.
    """
    if cushion_percent is None:
        return Decimal("0")

    cushion_percent = Decimal(cushion_percent)
    if cushion_percent >= Decimal("30"):
        return MAX_MARGIN_POINTS
    if cushion_percent >= Decimal("15"):
        return Decimal("10")
    if cushion_percent >= Decimal("0"):
        return Decimal("0")
    if cushion_percent >= Decimal("-15"):
        return Decimal("-10")
    return MIN_MARGIN_POINTS


def opportunity_points(snapshot):
    """Sum additive opportunity signals from a market snapshot."""
    points = Decimal("0")
    points += _boost_points(snapshot.watch_attention_boost, WATCH_ATTENTION_WEIGHT)
    points += _boost_points(snapshot.shipping_competitive_edge, SHIPPING_EDGE_WEIGHT)
    points += _boost_points(snapshot.casual_seller_opportunity, CASUAL_SELLER_WEIGHT)
    points += _boost_points(snapshot.listing_type_stability, LISTING_STABILITY_WEIGHT)
    points += _boost_points(snapshot.listing_turnover_boost, TURNOVER_WEIGHT)
    points += _boost_points(snapshot.listing_velocity_boost, VELOCITY_WEIGHT)
    points += _boost_points(snapshot.price_cluster_tightness, CLUSTER_TIGHTNESS_WEIGHT)
    points += title_optimization_bonus_points(snapshot.title_optimization_boost) or Decimal(
        "0",
    )
    points += visual_trust_bonus_points(snapshot.visual_trust_gap_boost) or Decimal("0")
    points += shipping_window_bonus_points(
        snapshot.shipping_window_opportunity_boost,
    ) or Decimal("0")

    demand_boosts = market_demand_boosts(snapshot)
    points += _boost_points(demand_boosts["demand_density_boost"], DEMAND_DENSITY_WEIGHT)
    points += _boost_points(demand_boosts["price_retention_boost"], PRICE_RETENTION_WEIGHT)
    points += _boost_points(demand_boosts["market_liquidity_boost"], MARKET_LIQUIDITY_WEIGHT)
    points += _boost_points(demand_boosts["fresh_market_boost"], FRESH_MARKET_WEIGHT)

    if points > MAX_OPPORTUNITY_POINTS:
        return MAX_OPPORTUNITY_POINTS
    return points.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def penalty_points(snapshot, shipping_margin):
    """Sum downside signals into a single penalty bucket (0–MAX_PENALTY_POINTS)."""
    penalties = []

    cci_penalty = competition_penalty(snapshot.competition_concentration_index)
    if cci_penalty is not None:
        penalties.append(Decimal(cci_penalty))

    for field in (
        snapshot.auction_instability_penalty,
        snapshot.power_seller_dominance_penalty,
        snapshot.listing_stagnation_penalty,
        snapshot.legacy_inventory_penalty,
        snapshot.liquidation_saturation_penalty,
        snapshot.return_category_risk_penalty,
        snapshot.return_match_pressure,
        snapshot.price_dispersion_penalty,
    ):
        if field is not None:
            penalties.append(Decimal(field))

    if shipping_margin is not None:
        penalties.append(Decimal(shipping_margin))

    if not penalties:
        return Decimal("0")

    combined = sum(penalties) / Decimal(len(penalties))
    deduction = min(combined * MAX_PENALTY_POINTS, MAX_PENALTY_POINTS)
    return deduction.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def score_catalog_item(catalog_item, snapshot, product=None):
    """
    Compute an on-demand item score from manifest row + latest market snapshot.

    Returns a dict with raw_score, adjusted_score, and a component breakdown.
    """
    product = product or catalog_item.product
    if product is None:
        raise ValueError("Catalog item has no linked Product")

    if snapshot is None:
        raise ValueError("Market snapshot is required for scoring")

    _, _, cushion_percent = wholesale_pricing_cushion(
        snapshot.reference_retail_price,
        catalog_item.supplier_unit_cost,
        snapshot.lowest_active_price,
    )
    shipping_margin = shipping_margin_pressure(
        catalog_item.weight_lbs,
        snapshot.competitor_free_shipping_percent,
    )

    opp = opportunity_points(snapshot)
    margin = margin_points_from_cushion(cushion_percent)
    penalty = penalty_points(snapshot, shipping_margin)

    raw_score = BASE_SCORE + opp + margin - penalty
    raw_score = max(SCORE_MIN, min(SCORE_MAX, raw_score))
    raw_score = raw_score.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    integrity = product.data_integrity_multiplier
    if integrity is None:
        integrity = data_integrity_multiplier(product, catalog_item)
    integrity = Decimal(integrity)

    adjusted_score = (raw_score * integrity).quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP,
    )
    adjusted_score = max(SCORE_MIN, min(SCORE_MAX, adjusted_score))

    demand_boosts = market_demand_boosts(snapshot)

    return {
        "raw_score": raw_score,
        "adjusted_score": adjusted_score,
        "data_integrity_multiplier": integrity,
        "components": {
            "base_score": BASE_SCORE,
            "opportunity_points": opp,
            "margin_points": margin,
            "penalty_points": penalty,
            "wholesale_cushion_percent": cushion_percent,
            "shipping_margin_pressure": shipping_margin,
            "competition_penalty": competition_penalty(
                snapshot.competition_concentration_index,
            ),
            "demand_density_boost": demand_boosts["demand_density_boost"],
            "price_retention_boost": demand_boosts["price_retention_boost"],
            "market_liquidity_boost": demand_boosts["market_liquidity_boost"],
            "fresh_market_boost": demand_boosts["fresh_market_boost"],
        },
        "snapshot_id": snapshot.id,
        "product_id": product.id,
        "catalog_item_id": catalog_item.id,
    }
