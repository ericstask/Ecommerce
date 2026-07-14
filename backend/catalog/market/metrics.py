from datetime import datetime, timezone as dt_timezone

from django.utils import timezone

from decimal import Decimal, ROUND_HALF_UP


def competition_concentration_index(total_listings, unique_sellers):
    """
    CCI = total listings / unique sellers.

    Higher values indicate a consolidated market; values near 1.0 indicate
    fragmented competition.
    """
    if not unique_sellers:
        return None

    cci = Decimal(total_listings) / Decimal(unique_sellers)
    return cci.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def competition_penalty(cci):
    """
    Penalize fragmented markets (CCI near 1.0).

    Returns 0.0 (no penalty) through 1.0 (max penalty).
    """
    if cci is None:
        return None

    cci = Decimal(cci)
    if cci >= 10:
        return Decimal("0")

    penalty = (Decimal("10") - cci) / Decimal("9")
    if penalty < 0:
        return Decimal("0")
    if penalty > 1:
        return Decimal("1")

    return penalty.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def price_delta_percent(reference_retail_price, lowest_active_price):
    """
    Percent discount from reference retail to current lowest active price.

    Price Delta = (MSRP - lowest price) / MSRP * 100
    """
    if reference_retail_price is None or lowest_active_price is None:
        return None

    reference_retail_price = Decimal(reference_retail_price)
    lowest_active_price = Decimal(lowest_active_price)

    if reference_retail_price <= 0:
        return None

    delta = (
        (reference_retail_price - lowest_active_price)
        / reference_retail_price
        * Decimal("100")
    )
    return delta.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def wholesale_pricing_cushion(reference_retail_price, wholesale_cost, lowest_active_price):
    """
    Compare how far below MSRP the wholesale cost sits vs the eBay floor.

    Returns (wholesale_delta_pct, ebay_delta_pct, cushion_pct).
    """
    wholesale_delta = price_delta_percent(reference_retail_price, wholesale_cost)
    ebay_delta = price_delta_percent(reference_retail_price, lowest_active_price)

    if wholesale_delta is None or ebay_delta is None:
        return None, None, None

    cushion = wholesale_delta - ebay_delta
    return (
        wholesale_delta,
        ebay_delta,
        cushion.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
    )


DEMAND_DENSITY_THRESHOLD = Decimal("5")


def demand_density_boost(
    top_listings_watch_count,
    total_listings_count,
    threshold=DEMAND_DENSITY_THRESHOLD,
):
    """
    Boost from watch interest normalized by active supply (watchers per listing).

    Unlike the raw pooled watch boost, this measures demand *intensity* relative
    to how many listings compete for it. Needs only eBay snapshot fields, so it
    works for suppliers (like Direct Liquidation) that omit cost/weight.

    Returns 0.0 through 1.0, or None when inputs are missing.
    """
    if top_listings_watch_count is None or not total_listings_count:
        return None

    density = Decimal(top_listings_watch_count) / Decimal(total_listings_count)
    if density <= 0:
        return Decimal("0")

    threshold = Decimal(threshold)
    if density >= threshold:
        return Decimal("1.0000")

    return (density / threshold).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


PRICE_RETENTION_FULL_MARKDOWN_PERCENT = Decimal("80")


def price_retention_boost(
    ebay_price_delta_percent,
    full_markdown_percent=PRICE_RETENTION_FULL_MARKDOWN_PERCENT,
):
    """
    Boost when the eBay floor holds close to reference retail (strong price
    retention / predictable resale value).

    ``ebay_price_delta_percent`` is how far the lowest active price sits below
    reference retail. A small delta means the market defends price; a large
    markdown means value erodes fast. Derived purely from stored snapshot
    fields, so it is DL-safe.

    Returns 0.0 through 1.0, or None when the delta is unavailable.
    """
    if ebay_price_delta_percent is None:
        return None

    delta = Decimal(ebay_price_delta_percent)
    if delta <= 0:
        return Decimal("1.0000")

    full_markdown_percent = Decimal(full_markdown_percent)
    if full_markdown_percent <= 0 or delta >= full_markdown_percent:
        return Decimal("0")

    retention = (full_markdown_percent - delta) / full_markdown_percent
    return retention.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


MARKET_LIQUIDITY_FLOOR = Decimal("3")
MARKET_LIQUIDITY_FULL = Decimal("25")


def market_liquidity_boost(
    total_listings_count,
    floor=MARKET_LIQUIDITY_FLOOR,
    full=MARKET_LIQUIDITY_FULL,
):
    """
    Boost for a healthy amount of comparable supply on eBay.

    Enough active listings means the demand/price signals can be trusted;
    oversupply risk is handled separately by liquidation saturation. Returns
    None when there is no market at all (nothing to gauge), otherwise ramps
    from ``floor`` listings up to full confidence at ``full`` listings.
    """
    if not total_listings_count:
        return None

    count = Decimal(total_listings_count)
    floor = Decimal(floor)
    full = Decimal(full)

    if count <= floor:
        return Decimal("0")
    if count >= full:
        return Decimal("1.0000")

    return ((count - floor) / (full - floor)).quantize(
        Decimal("0.0001"),
        rounding=ROUND_HALF_UP,
    )


def fresh_market_boost(fresh_listing_percent):
    """
    Boost when a healthy share of listings are freshly created, signalling an
    active, turning-over category rather than stale inventory.

    Returns 0.0 through 1.0, or None when the percentage is unavailable.
    """
    if fresh_listing_percent is None:
        return None

    fresh = Decimal(fresh_listing_percent) / Decimal("100")
    if fresh < 0:
        return Decimal("0")
    if fresh > 1:
        return Decimal("1.0000")

    return fresh.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


WATCH_ATTENTION_THRESHOLD = 25


def watch_attention_boost(pooled_watch_count, threshold=WATCH_ATTENTION_THRESHOLD):
    """
    Boost score from pooled watch count on top lowest-priced listings.

    Returns 0.0 (no boost) through 1.0 (max boost). At threshold (default 25+)
    watchers, returns 1.0 — strongest leading indicator of imminent velocity.
    """
    if pooled_watch_count is None:
        return None

    pooled_watch_count = int(pooled_watch_count)
    if pooled_watch_count <= 0:
        return Decimal("0")

    threshold = Decimal(threshold)
    if pooled_watch_count >= threshold:
        return Decimal("1.0000")

    boost = Decimal(pooled_watch_count) / threshold
    return boost.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


HEAVY_ITEM_LBS = Decimal("15")


def shipping_competitive_edge(competitor_paid_shipping_percent):
    """
    Boost when competitors force buyers to pay shipping.

    Returns 0.0 (all free shipping) through 1.0 (all paid shipping).
    """
    if competitor_paid_shipping_percent is None:
        return None

    edge = Decimal(competitor_paid_shipping_percent) / Decimal("100")
    if edge < 0:
        return Decimal("0")
    if edge > 1:
        return Decimal("1.0000")

    return edge.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def shipping_margin_pressure(weight_lbs, competitor_free_shipping_percent):
    """
    Penalty when competitors subsidize free shipping on heavy items.

    Pair with manifest weight_lbs at item score time. Returns 0.0 (no squeeze)
    through 1.0 (max margin pressure).

    Weight is required to size the penalty. When weight_lbs is unknown (e.g.
    Direct Liquidation manifests omit it), return None so the signal is excluded
    rather than applying a phantom penalty we cannot substantiate.
    """
    if competitor_free_shipping_percent is None or weight_lbs is None:
        return None

    free_ratio = Decimal(competitor_free_shipping_percent) / Decimal("100")
    if free_ratio <= 0:
        return Decimal("0")

    weight_lbs = Decimal(weight_lbs)
    if weight_lbs >= HEAVY_ITEM_LBS:
        multiplier = Decimal("1.25")
    elif weight_lbs >= Decimal("10"):
        multiplier = Decimal("1.0")
    else:
        multiplier = Decimal("0.5")

    pressure = min(free_ratio * multiplier, Decimal("1"))
    return pressure.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


AUCTION_INSTABILITY_THRESHOLD = Decimal("50")


def listing_type_stability(fixed_price_listing_percent):
    """
    Boost when the market is mostly Buy It Now (stable retail index).

    Returns 0.0 through 1.0.
    """
    if fixed_price_listing_percent is None:
        return None

    stability = Decimal(fixed_price_listing_percent) / Decimal("100")
    if stability < 0:
        return Decimal("0")
    if stability > 1:
        return Decimal("1.0000")

    return stability.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def auction_instability_penalty(
    auction_listing_percent,
    threshold=AUCTION_INSTABILITY_THRESHOLD,
):
    """
    Penalize auction-heavy markets where sellers may be dumping inventory.

    Returns 0.0 (no penalty) through 1.0 (max penalty at threshold+).
    """
    if auction_listing_percent is None:
        return None

    auction_listing_percent = Decimal(auction_listing_percent)
    threshold = Decimal(threshold)
    if auction_listing_percent <= 0:
        return Decimal("0")

    if auction_listing_percent >= threshold:
        return Decimal("1.0000")

    penalty = auction_listing_percent / threshold
    return penalty.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


POWER_SELLER_FEEDBACK_THRESHOLD = 50000
CASUAL_SELLER_FEEDBACK_THRESHOLD = 1000


def power_seller_dominance_penalty(power_seller_listing_percent):
    """
    Penalize markets where mega-merchants hold the price floor.

    Returns 0.0 (no power sellers) through 1.0 (all top slots are power sellers).
    """
    if power_seller_listing_percent is None:
        return None

    penalty = Decimal(power_seller_listing_percent) / Decimal("100")
    if penalty < 0:
        return Decimal("0")
    if penalty > 1:
        return Decimal("1.0000")

    return penalty.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def casual_seller_opportunity(casual_seller_listing_percent):
    """
    Boost when casual sellers (low feedback) hold top floor listings.

    Returns 0.0 through 1.0.
    """
    if casual_seller_listing_percent is None:
        return None

    opportunity = Decimal(casual_seller_listing_percent) / Decimal("100")
    if opportunity < 0:
        return Decimal("0")
    if opportunity > 1:
        return Decimal("1.0000")

    return opportunity.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def population_std_dev(values):
    """Population standard deviation (requires at least two values)."""
    if len(values) < 2:
        return None

    decimal_values = [Decimal(value) for value in values]
    mean = sum(decimal_values) / Decimal(len(decimal_values))
    variance = sum((value - mean) ** 2 for value in decimal_values) / Decimal(
        len(decimal_values),
    )
    return variance.sqrt().quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def price_cluster_mean(values):
    if not values:
        return None

    mean = sum(Decimal(value) for value in values) / Decimal(len(values))
    return mean.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def price_coefficient_of_variation(std_dev, mean_price):
    """Scale-invariant dispersion: (std dev / mean) * 100."""
    if std_dev is None or mean_price is None:
        return None

    mean_price = Decimal(mean_price)
    if mean_price <= 0:
        return None

    coefficient = Decimal(std_dev) / mean_price * Decimal("100")
    return coefficient.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


CV_TIGHT_PERCENT = Decimal("5")
CV_CHAOTIC_PERCENT = Decimal("25")


def price_cluster_tightness(coefficient_of_variation_percent):
    """
    How predictable/tight the price floor cluster is.

    Returns 1.0 (tight stable cluster) through 0.0 (chaotic dispersion).
    Interpretation at composite score time — tight can mean stable comps or
    less margin room; chaotic can mean listing friction or mispriced opportunity.
    """
    if coefficient_of_variation_percent is None:
        return None

    coefficient = Decimal(coefficient_of_variation_percent)
    if coefficient <= CV_TIGHT_PERCENT:
        return Decimal("1.0000")
    if coefficient >= CV_CHAOTIC_PERCENT:
        return Decimal("0")

    span = CV_CHAOTIC_PERCENT - CV_TIGHT_PERCENT
    tightness = (CV_CHAOTIC_PERCENT - coefficient) / span
    return tightness.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def price_dispersion_penalty(coefficient_of_variation_percent):
    """
    Inverse of cluster tightness — rises as pricing becomes more chaotic.
    """
    tightness = price_cluster_tightness(coefficient_of_variation_percent)
    if tightness is None:
        return None

    penalty = Decimal("1") - tightness
    return penalty.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


GENEROUS_RETURN_MIN_DAYS = 30
RETURN_CATEGORY_RISK_THRESHOLD = Decimal("50")


def return_period_days(return_period):
    if not return_period:
        return None

    unit = (return_period.get("unit") or "").upper()
    try:
        value = int(return_period.get("value") or 0)
    except (TypeError, ValueError):
        return None

    if value <= 0:
        return None

    if unit == "DAY":
        return value
    if unit == "MONTH":
        return value * 30
    if unit == "YEAR":
        return value * 365

    return None


def classify_return_terms(return_terms):
    """
    Classify a listing's return policy.

    generous_free: returns accepted, seller pays return shipping, 30+ day window
    no_returns: seller does not accept returns
    returns_not_free: returns accepted but buyer pays return shipping
    short_window: seller-paid returns with < 30 day window
    unknown: missing or incomplete returnTerms
    """
    if not return_terms:
        return "unknown"

    if not return_terms.get("returnsAccepted"):
        return "no_returns"

    payer = (return_terms.get("returnShippingCostPayer") or "").upper()
    if payer != "SELLER":
        return "returns_not_free"

    days = return_period_days(return_terms.get("returnPeriod"))
    if days is None:
        return "unknown"
    if days >= GENEROUS_RETURN_MIN_DAYS:
        return "generous_free"

    return "short_window"


def return_policy_percentages(classifications):
    """
    Summarize return policy classifications into percentages.

    classifications: iterable of classify_return_terms() outputs
    """
    generous = 0
    no_returns = 0
    sampled = 0

    for classification in classifications:
        if classification == "unknown":
            continue

        sampled += 1
        if classification == "generous_free":
            generous += 1
        elif classification == "no_returns":
            no_returns += 1

    if sampled == 0:
        return None, None, 0

    generous_percent = (
        Decimal(generous) / Decimal(sampled) * Decimal("100")
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    no_returns_percent = (
        Decimal(no_returns) / Decimal(sampled) * Decimal("100")
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    return generous_percent, no_returns_percent, sampled


def return_match_pressure(generous_free_return_percent):
    """
    Competitive pressure to match generous free-return policies.

    High when most floor listings offer 30+ day seller-paid returns.
    """
    if generous_free_return_percent is None:
        return None

    pressure = Decimal(generous_free_return_percent) / Decimal("100")
    if pressure < 0:
        return Decimal("0")
    if pressure > 1:
        return Decimal("1.0000")

    return pressure.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def return_category_risk_penalty(
    no_returns_percent,
    threshold=RETURN_CATEGORY_RISK_THRESHOLD,
):
    """
    Penalty when few sellers accept returns — high-defect category signal.
    """
    if no_returns_percent is None:
        return None

    no_returns_percent = Decimal(no_returns_percent)
    threshold = Decimal(threshold)
    if no_returns_percent <= 0:
        return Decimal("0")

    if no_returns_percent >= threshold:
        return Decimal("1.0000")

    penalty = no_returns_percent / threshold
    return penalty.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


STALE_LISTING_AGE_DAYS = 60
STAGNATION_THRESHOLD_PERCENT = Decimal("80")
RAPID_TURNOVER_AVG_AGE_DAYS = Decimal("14")


def parse_listing_timestamp(value):
    """Parse eBay UTC timestamps (yyyy-MM-ddThh:mm:ss.sssZ)."""
    if not value:
        return None

    try:
        normalized = value
        if normalized.endswith("Z"):
            normalized = normalized[:-1] + "+00:00"

        parsed = datetime.fromisoformat(normalized)
        if timezone.is_naive(parsed):
            parsed = timezone.make_aware(parsed, timezone=dt_timezone.utc)
        return parsed
    except (TypeError, ValueError):
        return None


def listing_origin_timestamp(item):
    """
    Prefer itemOriginDate (retained on relist) over itemCreationDate.
    """
    for field in ("itemOriginDate", "itemCreationDate"):
        timestamp = parse_listing_timestamp(item.get(field))
        if timestamp is not None:
            return timestamp
    return None


def listing_age_days(origin_timestamp, reference_now=None):
    """Whole-day age of an active listing."""
    if origin_timestamp is None:
        return None

    reference_now = reference_now or timezone.now()
    delta = reference_now - origin_timestamp
    age_days = Decimal(delta.total_seconds()) / Decimal("86400")
    if age_days < 0:
        return Decimal("0")

    return age_days.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def listing_age_stats(age_days_list):
    """
    Summarize listing ages into average age and stale share.

    Returns (avg_age_days, stale_percent, sampled).
    """
    ages = [age for age in age_days_list if age is not None]
    if not ages:
        return None, None, 0

    decimal_ages = [Decimal(age) for age in ages]
    avg_age = sum(decimal_ages) / Decimal(len(decimal_ages))
    stale_count = sum(
        1 for age in decimal_ages if age >= STALE_LISTING_AGE_DAYS
    )
    stale_percent = (
        Decimal(stale_count) / Decimal(len(decimal_ages)) * Decimal("100")
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    return (
        avg_age.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        stale_percent,
        len(decimal_ages),
    )


def listing_stagnation_penalty(
    stale_listing_percent,
    threshold=STAGNATION_THRESHOLD_PERCENT,
):
    """
    Penalize markets where most floor listings have sat unsold 60+ days.

    Returns 0.0 (fresh market) through 1.0 (80%+ stale listings).
    """
    if stale_listing_percent is None:
        return None

    stale_listing_percent = Decimal(stale_listing_percent)
    threshold = Decimal(threshold)
    if stale_listing_percent <= 0:
        return Decimal("0")

    if stale_listing_percent >= threshold:
        return Decimal("1.0000")

    penalty = stale_listing_percent / threshold
    return penalty.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def listing_turnover_boost(
    avg_listing_age_days,
    rapid_threshold=RAPID_TURNOVER_AVG_AGE_DAYS,
    stale_threshold=STALE_LISTING_AGE_DAYS,
):
    """
    Boost when inventory turns over quickly (avg age under 14 days).

    Returns 0.0 through 1.0.
    """
    if avg_listing_age_days is None:
        return None

    avg_listing_age_days = Decimal(avg_listing_age_days)
    rapid_threshold = Decimal(rapid_threshold)
    stale_threshold = Decimal(stale_threshold)

    if avg_listing_age_days <= rapid_threshold:
        return Decimal("1.0000")
    if avg_listing_age_days >= stale_threshold:
        return Decimal("0")

    span = stale_threshold - rapid_threshold
    boost = (stale_threshold - avg_listing_age_days) / span
    return boost.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


FRESH_LISTING_AGE_DAYS = 7
RECENT_LISTING_AGE_DAYS = 14
LEGACY_LISTING_AGE_DAYS = 90
VELOCITY_CHURN_THRESHOLD_PERCENT = Decimal("80")
LEGACY_HOARD_THRESHOLD_PERCENT = Decimal("80")


def listing_creation_timestamp(item):
    """Listing creation time — reflects seller renewal burn, not relist origin."""
    return parse_listing_timestamp(item.get("itemCreationDate"))


def fresh_to_legacy_ratio(fresh_count, legacy_count):
    """
    Ratio of brand-new listings (≤ 7 days) to legacy listings (> 90 days).
    """
    if fresh_count == 0 and legacy_count == 0:
        return None

    if legacy_count == 0:
        return Decimal(fresh_count).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

    ratio = Decimal(fresh_count) / Decimal(legacy_count)
    return ratio.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def listing_velocity_stats(age_days_list):
    """
    Summarize creation-age buckets for the Title Age Index.

    Returns (fresh_percent, recent_percent, legacy_percent,
             fresh_to_legacy_ratio, sampled).
    """
    ages = [age for age in age_days_list if age is not None]
    if not ages:
        return None, None, None, None, 0

    decimal_ages = [Decimal(age) for age in ages]
    sampled = len(decimal_ages)
    fresh_count = sum(
        1 for age in decimal_ages if age <= FRESH_LISTING_AGE_DAYS
    )
    recent_count = sum(
        1 for age in decimal_ages if age <= RECENT_LISTING_AGE_DAYS
    )
    legacy_count = sum(
        1 for age in decimal_ages if age > LEGACY_LISTING_AGE_DAYS
    )

    fresh_percent = (
        Decimal(fresh_count) / Decimal(sampled) * Decimal("100")
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    recent_percent = (
        Decimal(recent_count) / Decimal(sampled) * Decimal("100")
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    legacy_percent = (
        Decimal(legacy_count) / Decimal(sampled) * Decimal("100")
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    ratio = fresh_to_legacy_ratio(fresh_count, legacy_count)

    return fresh_percent, recent_percent, legacy_percent, ratio, sampled


def listing_velocity_boost(
    recent_listing_percent,
    threshold=VELOCITY_CHURN_THRESHOLD_PERCENT,
):
    """
    Heavy boost when inventory is churning (80%+ listings created ≤ 14 days).
    """
    if recent_listing_percent is None:
        return None

    recent_listing_percent = Decimal(recent_listing_percent)
    threshold = Decimal(threshold)
    if recent_listing_percent <= 0:
        return Decimal("0")

    if recent_listing_percent >= threshold:
        return Decimal("1.0000")

    boost = recent_listing_percent / threshold
    return boost.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def legacy_inventory_penalty(
    legacy_listing_percent,
    threshold=LEGACY_HOARD_THRESHOLD_PERCENT,
):
    """
    Penalize markets where sellers hoard ancient listings (80%+ legacy).
    """
    if legacy_listing_percent is None:
        return None

    legacy_listing_percent = Decimal(legacy_listing_percent)
    threshold = Decimal(threshold)
    if legacy_listing_percent <= 0:
        return Decimal("0")

    if legacy_listing_percent >= threshold:
        return Decimal("1.0000")

    penalty = legacy_listing_percent / threshold
    return penalty.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


EBAY_TITLE_MAX_CHARS = 80
SHORT_TITLE_CHAR_THRESHOLD = 45
LAZY_TITLE_AVG_CHARS = Decimal("40")
OPTIMIZED_TITLE_AVG_CHARS = Decimal("70")
TITLE_OPTIMIZATION_MAX_BONUS = Decimal("15")


def competitor_title_length(title):
    if not title:
        return None

    return len(str(title).strip())


def title_length_stats(titles):
    """
    Summarize competitor title lengths from the top floor cohort.

    Returns (avg_length, short_title_percent, sampled).
    """
    lengths = []
    for title in titles:
        length = competitor_title_length(title)
        if length is not None and length > 0:
            lengths.append(length)

    if not lengths:
        return None, None, 0

    avg_length = (
        Decimal(sum(lengths)) / Decimal(len(lengths))
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    short_count = sum(
        1 for length in lengths if length < SHORT_TITLE_CHAR_THRESHOLD
    )
    short_percent = (
        Decimal(short_count) / Decimal(len(lengths)) * Decimal("100")
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    return avg_length, short_percent, len(lengths)


def title_optimization_boost(
    avg_title_length,
    lazy_avg=LAZY_TITLE_AVG_CHARS,
    optimized_avg=OPTIMIZED_TITLE_AVG_CHARS,
):
    """
    Opportunity boost when competitors use short, lazy titles.

    Returns 0.0 (skilled competitors) through 1.0 (amateur floor).
    """
    if avg_title_length is None:
        return None

    avg_title_length = Decimal(avg_title_length)
    lazy_avg = Decimal(lazy_avg)
    optimized_avg = Decimal(optimized_avg)

    if avg_title_length <= lazy_avg:
        return Decimal("1.0000")
    if avg_title_length >= optimized_avg:
        return Decimal("0")

    span = optimized_avg - lazy_avg
    boost = (optimized_avg - avg_title_length) / span
    return boost.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def title_optimization_bonus_points(boost):
    """Scale a 0-1 boost to the documented +15 point bonus."""
    if boost is None:
        return None

    points = Decimal(boost) * TITLE_OPTIMIZATION_MAX_BONUS
    return points.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


PIPELINE_TARGET_IMAGE_COUNT = 5
POOR_AVG_IMAGE_COUNT = Decimal("1.5")
SATURATED_AVG_IMAGE_COUNT = Decimal("4")
VISUAL_TRUST_MAX_BONUS = Decimal("10")


def listing_image_count(item):
    """
    Count product photos on a listing (primary image + additionalImages).
    """
    count = 0
    image = item.get("image") or {}
    if image.get("imageUrl"):
        count += 1

    for additional_image in item.get("additionalImages") or []:
        if (additional_image or {}).get("imageUrl"):
            count += 1

    return count


def image_satiation_stats(items):
    """
    Summarize competitor image counts from the top floor cohort.

    Returns (avg_image_count, single_image_percent, sampled).
    """
    if not items:
        return None, None, 0

    counts = [listing_image_count(item) for item in items]
    sampled = len(counts)
    avg_count = (
        Decimal(sum(counts)) / Decimal(sampled)
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    single_count = sum(1 for count in counts if count <= 1)
    single_percent = (
        Decimal(single_count) / Decimal(sampled) * Decimal("100")
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    return avg_count, single_percent, sampled


def visual_trust_gap_boost(
    avg_image_count,
    poor_avg=POOR_AVG_IMAGE_COUNT,
    saturated_avg=SATURATED_AVG_IMAGE_COUNT,
):
    """
    Opportunity boost when competitors under-saturate listings with photos.

    Returns 0.0 (rich imagery) through 1.0 (single-photo floor).
    """
    if avg_image_count is None:
        return None

    avg_image_count = Decimal(avg_image_count)
    poor_avg = Decimal(poor_avg)
    saturated_avg = Decimal(saturated_avg)

    if avg_image_count <= poor_avg:
        return Decimal("1.0000")
    if avg_image_count >= saturated_avg:
        return Decimal("0")

    span = saturated_avg - poor_avg
    boost = (saturated_avg - avg_image_count) / span
    return boost.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def visual_trust_bonus_points(boost):
    """Scale a 0-1 boost to the documented +10 point bonus."""
    if boost is None:
        return None

    points = Decimal(boost) * VISUAL_TRUST_MAX_BONUS
    return points.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


FAST_HANDLING_LEAD_HOURS = 96
SLOW_SHIPPING_LEAD_HOURS = 168
SLOW_SHIPPING_MARKET_THRESHOLD_PERCENT = Decimal("80")
SHIPPING_WINDOW_MAX_BONUS = Decimal("12")


def listing_delivery_timestamps(item):
    """
    Earliest min and latest max delivery timestamps across shipping options.
    """
    min_timestamp = None
    max_timestamp = None

    for option in item.get("shippingOptions") or []:
        option_min = parse_listing_timestamp(option.get("minEstimatedDeliveryDate"))
        option_max = parse_listing_timestamp(option.get("maxEstimatedDeliveryDate"))

        if option_min is not None and (
            min_timestamp is None or option_min < min_timestamp
        ):
            min_timestamp = option_min
        if option_max is not None and (
            max_timestamp is None or option_max > max_timestamp
        ):
            max_timestamp = option_max

    return min_timestamp, max_timestamp


def delivery_lead_hours(delivery_timestamp, reference_now=None):
    if delivery_timestamp is None:
        return None

    reference_now = reference_now or timezone.now()
    delta = delivery_timestamp - reference_now
    lead_hours = Decimal(delta.total_seconds()) / Decimal("3600")
    if lead_hours < 0:
        return Decimal("0")

    return lead_hours.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def shipping_window_stats(items, reference_now=None):
    """
    Summarize competitor delivery windows from shippingOptions.

    fast_handling_percent uses min-delivery lead <= 96 hours as a proxy for
    sub-48-hour handling plus quick domestic transit (Browse has no raw
    handling-time field).

    Returns (avg_min_delivery_days, fast_handling_percent,
             slow_shipping_percent, sampled).
    """
    reference_now = reference_now or timezone.now()
    min_lead_hours = []

    for item in items:
        min_timestamp, _ = listing_delivery_timestamps(item)
        lead_hours = delivery_lead_hours(min_timestamp, reference_now=reference_now)
        if lead_hours is not None:
            min_lead_hours.append(lead_hours)

    if not min_lead_hours:
        return None, None, None, 0

    sampled = len(min_lead_hours)
    avg_min_days = (
        sum(min_lead_hours) / Decimal(sampled) / Decimal("24")
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    fast_count = sum(
        1 for lead_hours in min_lead_hours if lead_hours <= FAST_HANDLING_LEAD_HOURS
    )
    slow_count = sum(
        1 for lead_hours in min_lead_hours if lead_hours >= SLOW_SHIPPING_LEAD_HOURS
    )
    fast_percent = (
        Decimal(fast_count) / Decimal(sampled) * Decimal("100")
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    slow_percent = (
        Decimal(slow_count) / Decimal(sampled) * Decimal("100")
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    return avg_min_days, fast_percent, slow_percent, sampled


def shipping_window_opportunity_boost(
    slow_shipping_percent,
    threshold=SLOW_SHIPPING_MARKET_THRESHOLD_PERCENT,
):
    """
    Boost when competitors ship slowly (80%+ with 7+ day delivery windows).
    """
    if slow_shipping_percent is None:
        return None

    slow_shipping_percent = Decimal(slow_shipping_percent)
    threshold = Decimal(threshold)
    if slow_shipping_percent <= 0:
        return Decimal("0")

    if slow_shipping_percent >= threshold:
        return Decimal("1.0000")

    boost = slow_shipping_percent / threshold
    return boost.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def shipping_window_bonus_points(boost):
    """Scale a 0-1 boost to the documented +12 point bonus."""
    if boost is None:
        return None

    points = Decimal(boost) * SHIPPING_WINDOW_MAX_BONUS
    return points.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


BULK_LISTING_QUANTITY_THRESHOLD = 10
SATURATION_AVG_STOCK_PER_SELLER = Decimal("10")
SATURATION_BULK_LISTING_PERCENT = Decimal("40")


def resolve_listing_quantity(estimated_availabilities, quantity_limit_per_buyer=None):
    """
    Resolve a listing's available quantity from getItems availability data.

    MORE_THAN threshold (eBay's "10+ available" display) uses threshold + 1.
    """
    entry = (estimated_availabilities or [None])[0]
    if entry:
        threshold_type = (entry.get("availabilityThresholdType") or "").upper()
        if threshold_type == "MORE_THAN":
            threshold = entry.get("availabilityThreshold")
            try:
                return int(threshold) + 1
            except (TypeError, ValueError):
                return BULK_LISTING_QUANTITY_THRESHOLD + 1

        quantity = entry.get("estimatedAvailableQuantity")
        if quantity is not None:
            try:
                return int(quantity)
            except (TypeError, ValueError):
                pass

    if quantity_limit_per_buyer is not None:
        try:
            limit = int(quantity_limit_per_buyer)
        except (TypeError, ValueError):
            limit = None
        if limit is not None and limit > 0:
            return limit

    return 1


def listing_depth_stats(listings, details_by_item_id):
    """
    Summarize multi-unit listing depth across the floor cohort.

    listings: search summaries with seller + itemId
    details_by_item_id: output of EbayItemDetailsClient.fetch_listing_details()

    Returns (avg_stock_per_seller, avg_listing_quantity, bulk_listing_percent,
             single_unit_listing_percent, sampled).
    """
    listing_quantities = []
    seller_totals = {}

    for item in listings:
        item_id = item.get("itemId")
        if not item_id:
            continue

        details = details_by_item_id.get(item_id) or {}
        quantity = resolve_listing_quantity(
            details.get("estimatedAvailabilities"),
            details.get("quantityLimitPerBuyer"),
        )
        listing_quantities.append(quantity)

        seller = item.get("seller") or {}
        seller_key = seller.get("username") or seller.get("sellerAccountType")
        if seller_key:
            seller_totals[seller_key] = seller_totals.get(seller_key, 0) + quantity

    if not listing_quantities:
        return None, None, None, None, 0

    sampled = len(listing_quantities)
    avg_listing_quantity = (
        Decimal(sum(listing_quantities)) / Decimal(sampled)
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    seller_volumes = list(seller_totals.values()) or listing_quantities
    avg_stock_per_seller = (
        Decimal(sum(seller_volumes)) / Decimal(len(seller_volumes))
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    bulk_count = sum(
        1
        for quantity in listing_quantities
        if quantity > BULK_LISTING_QUANTITY_THRESHOLD
    )
    single_unit_count = sum(1 for quantity in listing_quantities if quantity <= 1)
    bulk_percent = (
        Decimal(bulk_count) / Decimal(sampled) * Decimal("100")
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    single_unit_percent = (
        Decimal(single_unit_count) / Decimal(sampled) * Decimal("100")
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    return (
        avg_stock_per_seller,
        avg_listing_quantity,
        bulk_percent,
        single_unit_percent,
        sampled,
    )


def liquidation_saturation_penalty(
    avg_stock_per_seller,
    bulk_listing_percent,
    saturation_avg=SATURATION_AVG_STOCK_PER_SELLER,
    saturation_bulk=SATURATION_BULK_LISTING_PERCENT,
):
    """
    Penalize markets flooded with bulk liquidator inventory.

    Returns 0.0 (casual one-off sellers) through 1.0 (deep bulk saturation).
    """
    penalties = []

    if avg_stock_per_seller is not None:
        avg_stock_per_seller = Decimal(avg_stock_per_seller)
        saturation_avg = Decimal(saturation_avg)
        if avg_stock_per_seller <= 1:
            penalties.append(Decimal("0"))
        elif avg_stock_per_seller >= saturation_avg:
            penalties.append(Decimal("1.0000"))
        else:
            span = saturation_avg - Decimal("1")
            penalties.append((avg_stock_per_seller - 1) / span)

    if bulk_listing_percent is not None:
        bulk_listing_percent = Decimal(bulk_listing_percent)
        saturation_bulk = Decimal(saturation_bulk)
        if bulk_listing_percent <= 0:
            penalties.append(Decimal("0"))
        elif bulk_listing_percent >= saturation_bulk:
            penalties.append(Decimal("1.0000"))
        else:
            penalties.append(bulk_listing_percent / saturation_bulk)

    if not penalties:
        return None

    penalty = max(penalties)
    return penalty.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
