"""
Plain-language explanations for item-level score metrics shown in the item detail UI.
"""

ITEM_SCORE_HELP = {
    "adjusted_score": {
        "title": "Adjusted score",
        "summary": "Final 0–100 item score after applying the data integrity multiplier.",
        "details": (
            "Adjusted score = raw score × data integrity multiplier, capped between 0 and 100.\n\n"
            "This is the number rolled into lot scoring (quantity-weighted across manifest "
            "rows). It reflects both eBay market opportunity and confidence in the matched "
            "product data."
        ),
        "interpretation": (
            "70+ is strong, 50–69 is mixed, below 50 warrants caution. Compare items using "
            "snapshots fetched around the same time."
        ),
    },
    "raw_score": {
        "title": "Raw score",
        "summary": "Market opportunity score before data integrity adjustment.",
        "details": (
            "Raw score = base score (50) + opportunity points + margin points − penalty points, "
            "capped between 0 and 100.\n\n"
            "Opportunity points come from eBay snapshot boosts (watch attention, shipping edge, "
            "casual sellers, listing turnover, title/image gaps, etc.). Margin points come from "
            "wholesale pricing cushion vs. reference retail. Penalty points aggregate competition, "
            "saturation, returns risk, shipping pressure, and related downside signals."
        ),
        "interpretation": (
            "Shows eBay opportunity before product-data confidence is applied. If raw and "
            "adjusted diverge, check the data integrity multiplier."
        ),
    },
    "data_integrity_multiplier": {
        "title": "Data integrity multiplier",
        "summary": "Confidence scaler applied to the raw score based on product match quality.",
        "details": (
            "Ranges roughly from 0 to 1. A value near 1.0 means the linked product record is "
            "trusted. Lower values reduce the adjusted score to reflect uncertainty in the "
            "enrichment match or product metadata."
        ),
        "interpretation": (
            "Values below 1.0 dampen the score. Investigate enrichment quality or missing "
            "product fields when this is low."
        ),
    },
    "estimated_line_resale": {
        "title": "Estimated line resale",
        "summary": "Conservative resale estimate for this manifest line.",
        "details": (
            "Calculated as lowest active eBay price × manifest quantity. Uses the current "
            "market floor from the cached snapshot, not average or aspirational pricing."
        ),
        "interpretation": (
            "Compare to line retail and unit cost. This is a quick screening estimate before "
            "fees, shipping, and refurbishment."
        ),
    },
    "base_score": {
        "title": "Base score",
        "summary": "Neutral starting point before opportunity and penalties.",
        "details": (
            "Every scorable item starts at 50. Opportunity points add to this; penalty points "
            "subtract. The base keeps scores centered so positive and negative signals move "
            "the result in a predictable direction."
        ),
        "interpretation": "Fixed at 50 for all items. It is not a quality judgment by itself.",
    },
    "opportunity_points": {
        "title": "Opportunity points",
        "summary": "Additive points from positive eBay market signals.",
        "details": (
            "Summed from snapshot boosts: watch attention, shipping competitive edge, casual "
            "seller share, listing type stability, turnover, velocity, price cluster tightness, "
            "title optimization gaps, visual trust gaps, and shipping window opportunity.\n\n"
            "Capped at 75 points maximum."
        ),
        "interpretation": "Higher is better. More points mean more ways the market looks favorable.",
    },
    "margin_points": {
        "title": "Margin points",
        "summary": "Points from wholesale pricing cushion vs. reference retail and eBay floor.",
        "details": (
            "Derived from wholesale cushion: how manifest unit cost compares to reference "
            "retail and the lowest active eBay price. Positive cushion (cost well below anchors) "
            "can add up to +20 points; negative cushion can subtract up to −25."
        ),
        "interpretation": (
            "Positive margin points suggest pricing room relative to cost. Negative values "
            "mean cost sits close to or above market anchors."
        ),
    },
    "penalty_points": {
        "title": "Penalty points",
        "summary": "Subtracted points from market downside and friction signals.",
        "details": (
            "Averaged from competition concentration, auction share, power-seller dominance, "
            "listing stagnation, legacy inventory, liquidation saturation, return-policy risk, "
            "price dispersion, and shipping margin pressure. Scaled to a maximum deduction of 45 "
            "points."
        ),
        "interpretation": "Higher penalties pull the raw score down. Zero means few downside signals fired.",
    },
    "wholesale_cushion_percent": {
        "title": "Wholesale cushion",
        "summary": "How far below reference retail the cost and eBay floor sit.",
        "details": (
            "Compares manifest unit cost and lowest active eBay price against reference retail "
            "from the snapshot. Positive cushion means more room between cost and market anchors."
        ),
        "interpretation": (
            "Higher percentages are generally better for resale margin. Negative cushion means "
            "tight or inverted economics at the SKU level."
        ),
    },
    "shipping_margin_pressure": {
        "title": "Shipping margin pressure",
        "summary": "Penalty signal when item weight meets mostly paid competitor shipping.",
        "details": (
            "Heavier items in markets where competitors charge shipping can erode margin. This "
            "feeds into the overall penalty bucket rather than displaying as a separate point "
            "line on the scorecard."
        ),
        "interpretation": (
            "Higher values increase penalty pressure. Light items or free-shipping-heavy markets "
            "see less impact."
        ),
    },
    "demand_density_boost": {
        "title": "Demand density",
        "summary": "Watch interest per active listing (demand intensity vs. supply).",
        "details": (
            "Pooled watch count on the top listings divided by the number of active "
            "listings. Unlike raw watch attention, this normalizes demand by how much "
            "supply competes for it, so a heavily watched but thin market scores high.\n\n"
            "Derived only from eBay snapshot fields, so it works for Direct Liquidation "
            "lots that omit unit cost and weight."
        ),
        "interpretation": (
            "Higher means strong buyer interest relative to available listings. Near zero "
            "means little watch activity or a flooded market."
        ),
    },
    "price_retention_boost": {
        "title": "Price retention",
        "summary": "How well the eBay floor holds near reference retail.",
        "details": (
            "Based on the eBay price delta (how far the lowest active price sits below "
            "reference retail). A small markdown means the market defends price and resale "
            "value is predictable; a deep markdown means value erodes quickly.\n\n"
            "Uses only stored snapshot fields, so it does not depend on manifest cost."
        ),
        "interpretation": (
            "Higher is better: the item retains value on eBay. Low values flag categories "
            "that discount hard below retail."
        ),
    },
    "market_liquidity_boost": {
        "title": "Market liquidity",
        "summary": "Whether there is enough comparable supply to trust the signal.",
        "details": (
            "Ramps up with the number of active listings so items with a healthy pool of "
            "comparables score higher. Too little supply means demand and price signals "
            "cannot be trusted; oversupply risk is handled separately by liquidation "
            "saturation."
        ),
        "interpretation": (
            "Higher means a well-populated market. Very low values mean thin data; a value "
            "of none means no market was found at all."
        ),
    },
    "fresh_market_boost": {
        "title": "Fresh market",
        "summary": "Share of listings that were created recently.",
        "details": (
            "A healthy percentage of freshly created listings signals an active, turning-"
            "over category rather than stale inventory that has sat unsold."
        ),
        "interpretation": (
            "Higher means sellers are actively entering the market. Low values can indicate "
            "a stagnant category."
        ),
    },
    "competition_penalty": {
        "title": "Competition penalty",
        "summary": "Downside signal from seller concentration on eBay.",
        "details": (
            "Derived from the competition concentration index (CCI) on the snapshot. More sellers "
            "and less concentrated markets produce lower penalties; concentrated or thin markets "
            "can increase it."
        ),
        "interpretation": "Lower is better. High competition penalty means crowded or risky market structure.",
    },
    "total_listings_count": {
        "title": "Active listings",
        "summary": "Count of fixed-price eBay listings found for this UPC.",
        "details": (
            "From the cached Browse API snapshot. Sandbox environments often return zero even "
            "when the API call succeeded."
        ),
        "interpretation": (
            "Zero listings means market metrics may be empty. Use production snapshots or seeded "
            "demo data for realistic scoring."
        ),
    },
    "unique_sellers_count": {
        "title": "Unique sellers",
        "summary": "Number of distinct sellers behind sampled fixed-price listings.",
        "details": (
            "More sellers usually means more competition but also more market validation that "
            "the product trades on eBay."
        ),
        "interpretation": "Very low counts can mean thin markets; very high counts can mean price pressure.",
    },
    "lowest_active_price": {
        "title": "Lowest active price",
        "summary": "Current floor price among sampled fixed-price eBay listings.",
        "details": (
            "Used for margin/cushion calculations and estimated line resale. This is the "
            "conservative price anchor, not median or average."
        ),
        "interpretation": (
            "Compare to unit cost and reference retail. The floor sets a realistic quick-sale "
            "expectation."
        ),
    },
    "reference_retail_price": {
        "title": "Reference retail",
        "summary": "Retail anchor used for cushion and pricing context.",
        "details": (
            "Resolved from eBay catalog/aspect data when available. Feeds wholesale cushion "
            "calculations alongside manifest unit cost and lowest active price."
        ),
        "interpretation": (
            "Missing reference retail reduces margin context. When present, compare how far "
            "eBay floor sits below it."
        ),
    },
    "competition_concentration_index": {
        "title": "Competition concentration",
        "summary": "Herfindahl-style index of seller concentration among listings.",
        "details": (
            "Lower values imply more sellers sharing the market; higher values imply listings "
            "are concentrated among fewer sellers. Feeds the competition penalty in item scoring."
        ),
        "interpretation": (
            "Moderate competition is common. Extreme values suggest either domination by a few "
            "sellers or a very thin market."
        ),
    },
}


def get_item_score_help(field):
    return ITEM_SCORE_HELP.get(field)
