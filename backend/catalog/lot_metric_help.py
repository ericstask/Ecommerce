"""
Plain-language explanations for lot score metrics shown in the batch UI.
"""

LOT_METRIC_HELP = {
    "composite_lot_score": {
        "title": "Composite lot score",
        "summary": "Overall 0–100 ranking that blends item opportunity, financial upside, and market risk.",
        "details": (
            "This is the headline score for the lot. It starts with the quantity-weighted "
            "item lot score, then blends in financial metrics (margin, resale multiple, ask "
            "vs. retail, MSRP discount) and market risk signals (coverage, competition, "
            "saturation, data integrity, category concentration).\n\n"
            "Weights: 50% item opportunity, 30% financial opportunity (when available), "
            "20% market risk (when available). If supplier financial inputs are missing, "
            "the score falls back to item-level opportunity alone."
        ),
        "interpretation": (
            "70+ suggests a strong opportunity; 50–69 is mixed; below 50 warrants caution. "
            "Compare lots using the same score version and snapshot freshness."
        ),
    },
    "lot_score": {
        "title": "Item lot score",
        "summary": "Quantity-weighted average of per-item eBay opportunity scores.",
        "details": (
            "Each matched manifest row with a cached eBay snapshot gets an item score based "
            "on competition, pricing cushion, listing quality signals, and penalties. This "
            "metric averages those item scores across the lot, weighted by manifest quantity.\n\n"
            "A line with quantity 10 counts ten times more than a line with quantity 1."
        ),
        "interpretation": (
            "Higher means the individual SKUs look better on eBay. It ignores supplier ask "
            "price and lot-level financials — use composite lot score for the full picture."
        ),
    },
    "scorable_items": {
        "title": "Scorable items",
        "summary": "How many manifest lines could be scored vs. the total line count.",
        "details": (
            "A line is scorable when it is enrichment-matched to a product and has a cached "
            "eBay market snapshot for that product's UPC. Lines that are pending, not found, "
            "missing snapshots, or errored are skipped.\n\n"
            "This is shown as matched scorable lines over total manifest lines."
        ),
        "interpretation": (
            "More coverage is better. If scorable items are low, enrich pending rows and "
            "fetch eBay snapshots before trusting the lot score."
        ),
    },
    "total_units": {
        "title": "Scored units",
        "summary": "Total manifest quantity represented by scorable lines.",
        "details": (
            "This sums quantity across manifest rows that were successfully scored. It reflects "
            "how much of the physical lot volume is backed by market data, not just how many "
            "unique SKUs were scored."
        ),
        "interpretation": (
            "A lot can have few lines but many units, or many lines with low quantities. "
            "Use this alongside scorable line coverage to understand data completeness."
        ),
    },
    "scorable_unit_coverage_percent": {
        "title": "Scorable unit coverage",
        "summary": "Percent of manifest units that have item-level eBay scores.",
        "details": (
            "Calculated as scored units divided by total manifest units. Unlike line coverage, "
            "this weights the lot by quantity so high-qty SKUs dominate the percentage."
        ),
        "interpretation": (
            "100% means every unit in the manifest is represented by a scored item. Low "
            "percentages mean a large share of the lot is unscored and the headline scores "
            "may not represent the full pallet."
        ),
    },
    "scorable_line_coverage_percent": {
        "title": "Scorable line coverage",
        "summary": "Percent of manifest rows that produced an item score.",
        "details": (
            "Each manifest row counts equally regardless of quantity. If 8 of 10 rows are "
            "scorable, line coverage is 80% even when most units sit on the two unscored rows."
        ),
        "interpretation": (
            "Use with unit coverage. High line coverage with low unit coverage means a few "
            "high-quantity SKUs are missing market data."
        ),
    },
    "manifest_retail_total": {
        "title": "Manifest retail total",
        "summary": "Sum of supplier-reported retail value across manifest rows.",
        "details": (
            "Pulled from manifest raw data, preferring Extended RetailPrice per line and "
            "falling back to RetailPrice × quantity. This is the supplier's stated MSRP/"
            "retail basis for the lot, not a live market appraisal."
        ),
        "interpretation": (
            "Useful for comparing supplier ask price to stated retail. Missing or unreliable "
            "manifest retail fields will reduce financial metric quality."
        ),
    },
    "market_retail_total": {
        "title": "Market retail total",
        "summary": "Sum of eBay reference retail across scorable items, quantity-weighted.",
        "details": (
            "For each scorable item, the eBay reference retail price is multiplied by manifest "
            "quantity and summed. This is a manifest-independent retail anchor built from live "
            "eBay data, so it works for suppliers (like Direct Liquidation) that omit per-line "
            "retail values.\n\n"
            "When manifest retail is missing, this value backs the ask-vs-retail ratio."
        ),
        "interpretation": (
            "Use as a market-based stand-in for supplier retail. Compare to ask price the same "
            "way you would manifest retail; missing reference retail on snapshots lowers coverage."
        ),
    },
    "estimated_ebay_resale_total": {
        "title": "Estimated eBay resale total",
        "summary": "Projected resale value using eBay floor prices and manifest quantities.",
        "details": (
            "For each scorable item, lowest active eBay price is multiplied by manifest "
            "quantity and summed. This is a conservative quick estimate — it uses the "
            "current market floor, not average or aspirational pricing."
        ),
        "interpretation": (
            "Compare to supplier ask price and manifest retail. A resale total well above "
            "ask suggests margin room; near or below ask suggests thin or negative economics "
            "before fees and labor."
        ),
    },
    "asking_price_to_retail_ratio": {
        "title": "Ask price / retail ratio",
        "summary": "Supplier ask price divided by total manifest retail.",
        "details": (
            "Shows how much you are paying relative to retail value. For example, 0.20 means "
            "the ask is 20% of retail.\n\n"
            "Uses manifest retail when available and falls back to the eBay-derived market "
            "retail total (so Direct Liquidation lots still get this signal). Requires a linked "
            "supplier listing with an ask price."
        ),
        "interpretation": (
            "Lower is generally better for buyers. Very low ratios can indicate strong "
            "discounting; very high ratios mean you are paying a large fraction of stated retail."
        ),
    },
    "supplier_msrp_discount_percent": {
        "title": "Supplier MSRP discount",
        "summary": "How far the supplier ask price sits below the listing MSRP.",
        "details": (
            "Computed from the supplier listing MSRP and asking price. This is lot-level "
            "supplier marketing context, not per-SKU verified MSRP from enrichment."
        ),
        "interpretation": (
            "Higher discount percentages mean the supplier is advertising a larger markdown "
            "from MSRP. Cross-check against manifest retail and eBay resale before bidding."
        ),
    },
    "highest_offer_gap_percent": {
        "title": "Highest offer gap",
        "summary": "Distance between current ask price and the highest existing offer.",
        "details": (
            "When bid data is available on the supplier listing, this measures how much room "
            "exists between the ask and the top offer. It helps gauge auction competitiveness "
            "and whether the lot is already bid up."
        ),
        "interpretation": (
            "A small gap means offers are close to the ask; a large gap means more distance "
            "to the current high bid. None means bid stats were not available."
        ),
    },
    "estimated_gross_profit": {
        "title": "Estimated gross profit",
        "summary": "Estimated eBay resale total minus supplier ask price.",
        "details": (
            "Simple lot-level gross profit before platform fees, shipping, refurbishment, "
            "storage, and labor. Uses conservative eBay floor pricing from snapshots."
        ),
        "interpretation": (
            "Positive profit is necessary but not sufficient — fees and handling can erode "
            "thin margins quickly. Treat this as a screening metric, not net income."
        ),
    },
    "estimated_gross_margin_percent": {
        "title": "Estimated gross margin",
        "summary": "Estimated gross profit as a percent of estimated resale.",
        "details": (
            "Margin percent = (estimated resale total − ask price) / estimated resale total. "
            "It normalizes profit against projected revenue so lots of different sizes are "
            "easier to compare."
        ),
        "interpretation": (
            "Higher margins absorb fees and unsold inventory better. Very low or negative "
            "margins usually mean the lot is only viable with selective picking or repricing."
        ),
    },
    "cost_per_manifest_unit": {
        "title": "Cost per manifest unit",
        "summary": "Supplier ask price divided by total manifest units.",
        "details": (
            "Your all-in lot acquisition cost spread across every unit on the manifest, "
            "whether or not each unit is scorable. Useful for quick per-unit economics."
        ),
        "interpretation": (
            "Compare this to per-unit eBay floor prices on the best SKUs. If average cost "
            "per unit exceeds typical resale on most lines, the lot needs strong outliers."
        ),
    },
    "estimated_resale_multiple": {
        "title": "Estimated resale multiple",
        "summary": "Estimated eBay resale total divided by supplier ask price.",
        "details": (
            "A multiple of 1.5× means projected floor resale is 1.5 times the ask price. "
            "This is a headline capital-efficiency metric for liquidation buying."
        ),
        "interpretation": (
            "Multiples above 1.0 are required for gross profit. Higher multiples provide "
            "more buffer for fees, returns, and unsellable units."
        ),
    },
    "weighted_avg_wholesale_cushion_percent": {
        "title": "Avg wholesale cushion",
        "summary": "Quantity-weighted average pricing cushion vs. reference retail on eBay.",
        "details": (
            "Comes from item-level scoring. It measures how far below reference retail the "
            "eBay floor sits — more cushion can mean safer resale pricing room relative to "
            "manifest or catalog retail anchors."
        ),
        "interpretation": (
            "Higher average cushion is generally better. Negative cushion means eBay pricing "
            "is at or above the reference retail anchor for many units."
        ),
    },
    "weighted_avg_competition_penalty": {
        "title": "Avg competition penalty",
        "summary": "Quantity-weighted average competition intensity penalty from eBay snapshots.",
        "details": (
            "Derived from seller count and listing concentration on each item snapshot. "
            "More sellers and tighter competition increase the penalty applied to item scores."
        ),
        "interpretation": (
            "Lower is better. High average penalties mean many SKUs face crowded markets "
            "where price compression and sell-through risk are elevated."
        ),
    },
    "weighted_avg_data_integrity_multiplier": {
        "title": "Avg data integrity multiplier",
        "summary": "Quantity-weighted confidence adjustment from product enrichment quality.",
        "details": (
            "Each product can carry a data integrity multiplier based on how trustworthy the "
            "matched product record is. Item scores are scaled by this factor before lot "
            "aggregation."
        ),
        "interpretation": (
            "Values near 1.0 are best. Lower multipliers mean more catalog uncertainty and "
            "the opportunity scores should be treated with more skepticism."
        ),
    },
    "weighted_avg_liquidation_saturation_penalty": {
        "title": "Avg liquidation saturation penalty",
        "summary": "Quantity-weighted average bulk-listing saturation signal from eBay.",
        "details": (
            "Snapshots estimate how saturated the market looks with bulk/liquidation-style "
            "inventory — high stock per seller, multi-unit listings, and similar signals "
            "increase this penalty."
        ),
        "interpretation": (
            "Lower is better. High saturation suggests many sellers are already dumping "
            "similar inventory, which can pressure prices and velocity."
        ),
    },
    "category_concentration_index": {
        "title": "Category concentration index",
        "summary": "How concentrated manifest retail is across product categories.",
        "details": (
            "Uses manifest retail by category to compute a Herfindahl-style concentration "
            "index. A lot dominated by one category scores higher on concentration."
        ),
        "interpretation": (
            "Lower concentration means more category diversity, which can reduce risk if one "
            "category softens. High concentration means the lot outcome depends on fewer "
            "category trends."
        ),
    },
    "unique_product_count": {
        "title": "Unique product count",
        "summary": "Number of distinct matched products represented in scorable items.",
        "details": (
            "Counts unique product IDs among scored lines. Multiple manifest rows can point "
            "to the same product; this metric measures SKU breadth, not line count."
        ),
        "interpretation": (
            "More unique products can mean broader resale optionality, but also more listing "
            "and handling work. Pair with coverage and margin metrics when judging fit."
        ),
    },
}


def get_lot_metric_help(field):
    return LOT_METRIC_HELP.get(field)
