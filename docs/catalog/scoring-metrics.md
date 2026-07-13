# Scoring Metrics

Metrics for evaluating liquidation manifest items and lots using data available without Marketplace Insights. Each metric documents required inputs, formula, score interpretation, and data source.

Metrics are computed at **evaluation time** from Browse API snapshots (and manifest/enrichment data). See [eBay compliance](../ebay/compliance.md) for retention rules.

---

## 1. Competition Concentration Index (CCI)

Measures how **fragmented** the active listing market is for a UPC. High fragmentation implies many independent sellers competing on price — a destructive price war is more likely than in a consolidated market.

This does **not** measure sales velocity. It measures **crowding and seller dispersion**.

### Accessible data (Browse API)

| Field | Source | Notes |
|---|---|---|
| `total_listings_count` | `total` in `item_summary/search?gtin={upc}` | Active listings matching UPC (Buy It Now bias by default) |
| `seller_id` | `itemSummaries[].seller.username` per listing | Immutable user IDs rolling out for US sellers; treat as opaque seller key |

Fetch listings with pagination (`limit` max 200 per page) to collect unique sellers. Cap fetches for rate limits — see **Sampling** below.

### Formula

```
unique_sellers = count(distinct seller_id from fetched listings)

CCI = total_listings_count / unique_sellers
```

**Examples:**

| Listings | Unique sellers | CCI | Interpretation |
|---|---|---|---|
| 50 | 2 | 25.0 | Consolidated — few mega-sellers dominate |
| 50 | 50 | 1.0 | Fully fragmented — one listing per seller |
| 20 | 5 | 4.0 | Moderately concentrated |

**Fragmentation** (inverse, useful for penalties):

```
fragmentation = unique_sellers / total_listings_count   # = 1 / CCI
```

### Score logic

Penalize **high fragmentation** (CCI near 1.0), not high CCI.

Suggested approach (tune thresholds with real data):

| CCI | Fragmentation | Competition signal |
|---|---|---|
| ≥ 10 | ≤ 0.10 | Low penalty — stable, consolidated market |
| 3 – 10 | 0.10 – 0.33 | Moderate — watch pricing |
| 1 – 3 | 0.33 – 1.00 | High penalty — fragmented, price-war risk |
| N/A (0 listings) | — | No market / skip metric |

Example penalty function (0 = no penalty, 1 = max penalty):

```
competition_penalty = clamp(1 - (CCI - 1) / 9, 0, 1)
# CCI 1  → 1.0 (max penalty)
# CCI 10 → 0.0 (no penalty)
# CCI 25 → 0.0 (capped)
```

Adjust thresholds per category as you gather production data.

### Sampling and API constraints

Browse API limits:

- `limit` max **200** per request
- Result set max **10,000** items
- `total` is available on the first request even with `limit=1`

**Recommended fetch strategy:**

1. First request: `gtin={upc}&limit=1` → read `total`
2. If `total == 0` → no active market; skip CCI
3. If `total <= 200` → one request with `limit=total` → exact unique sellers
4. If `total > 200` → fetch first 200 listings → **sampled** unique sellers

When sampling, document confidence:

```
# Sampled CCI (conservative): use total for numerator, sellers from sample for denominator
CCI_sampled = total_listings_count / unique_sellers_in_sample
```

A sampled CCI **overstates** concentration (fewer unique sellers in first 200 than globally) — err toward caution, which fits a margin cushion strategy.

Optional: paginate up to `min(total, 600)` for better seller coverage on high-volume UPCs (3 requests). Balance against rate limits.

### Filters (keep consistent)

Apply the same filters on every fetch for a UPC:

- `filter=buyingOptions:{FIXED_PRICE}` — used only for the BIN total call; CCI and floor-price metrics use the BIN subset of the unfiltered sample
- Optionally `conditions:{NEW}` if scoring new liquidation only

Document `filters_hash` on snapshots so CCI values are comparable over time.

### Storage (when implemented)

```
ProductMarketSnapshot
  - product_id
  - marketplace          # "ebay" today; "amazon", etc. later
  - fetched_at
  - total_listings_count
  - unique_sellers_count
  - listings_sampled
  - competition_concentration_index
  - lowest_active_price
  - reference_retail_price
  - reference_retail_source
  - ebay_price_delta_percent
  - filters_hash
```

Each snapshot is **marketplace-specific**. The same `Product` may have parallel snapshots from eBay, Amazon, or other sources. Scoring logic should select metrics by marketplace or combine them explicitly — never assume eBay.

Purge per [retention policy](../ebay/compliance.md) when lot evaluation closes.

### Companion metrics (same Browse fetch)

Collect in the same API pass — no extra calls:

| Metric | Source |
|---|---|
| **Active floor price** | `min(itemSummaries[].price.value)` |
| **Listing count** | `total` |
| **Seller count** | distinct sellers in sample |

These feed margin filters separately from CCI.

---

## 2. Multi-Channel Price Arbitrage Delta

Measures how far the **active eBay floor** sits below a **reference retail price**, and whether your wholesale cost has even more headroom below that reference. A large gap between eBay discount and wholesale discount implies a resilient pricing cushion that can absorb shipping, fees, and returns.

This does **not** require Marketplace Insights. It uses Catalog API product details (when available) plus the same Browse fetch as CCI.

### Accessible data

| Field | Source | Notes |
|---|---|---|
| `reference_retail_price` | Catalog API `getProduct` aspects | eBay does **not** expose MSRP as a first-class field. We scan aspects named `MSRP`, `List Price`, `Retail Price`, etc. |
| `reference_retail_price` (fallback) | Browse `itemSummaries[].marketingPrice.originalPrice` | Seller-stated strikethrough "was" price — use `max()` across sample as conservative retail anchor |
| `lowest_active_price` | Browse `min(itemSummaries[].price.value)` | Same as CCI companion metric |
| `supplier_unit_cost` | `RawCatalogItem.supplier_unit_cost` | Manifest wholesale cost; used at item score time, not stored on snapshot |

**Reference retail priority:**

1. Catalog aspect MSRP (`reference_retail_source = catalog_aspect`) — requires `EBAY_USER_ACCESS_TOKEN`
2. Browse `marketingPrice.originalPrice` max (`browse_original_price`)
3. Manifest MSRP (future: pass at score time when catalog/browse lack data)

### Formula

```
ebay_price_delta_percent = (reference_retail_price - lowest_active_price)
                           / reference_retail_price * 100
```

**Example:** MSRP $100, eBay floor $30 → **70%** below reference retail.

### Wholesale cushion (item-level score)

Compare how deep your cost sits vs how deep eBay already sells:

```
wholesale_delta = (reference_retail_price - supplier_unit_cost)
                  / reference_retail_price * 100

cushion = wholesale_delta - ebay_price_delta_percent
```

**Example:** MSRP $100, wholesale $10 (90% below), eBay floor $30 (70% below) → **cushion = 20 points**. You can undercut the current floor and still clear cost + fees.

| Cushion | Signal |
|---|---|
| ≥ 15 pts | Strong — room for fees, shipping, returns |
| 5 – 15 pts | Moderate — margin depends on category fees |
| < 5 pts | Thin — sensitive to price wars or return rate |
| Negative | eBay floor is at/below your cost basis vs MSRP anchor |

Helper: `wholesale_pricing_cushion()` in `catalog/market/metrics.py`.

### Score logic

Favor items where:

1. `ebay_price_delta_percent` is **high** (market already prices well below retail — decoupled from MSRP)
2. `cushion` is **positive and large** (your liquidation cost is even deeper below retail)

Penalize items where eBay is near MSRP (no arbitrage signal) or cushion is negative.

Tune thresholds per category; luxury vs commodity have different fee and return profiles.

### API constraints

- Catalog MSRP lookup adds **2 calls** per UPC (`product_summary/search` + `getProduct`) when user token is set
- Browse original prices come from the **same listing sample** as CCI — no extra Browse calls
- Sandbox catalog data is sparse; production + known UPCs yield better aspect MSRP hits

### Storage

```
ProductMarketSnapshot
  - reference_retail_price
  - reference_retail_source     # catalog_aspect | browse_original_price
  - ebay_price_delta_percent
  - lowest_active_price         # (already stored)
```

Wholesale cushion is computed at **item score time** from `supplier_unit_cost` + snapshot fields — not persisted on the snapshot.

Purge per [retention policy](../ebay/compliance.md) when lot evaluation closes.

---

## 3. Watch Count Attention (Views Velocity Proxy)

Measures **active buyer intent** on the cheapest comparable listings. Watchers are buyers who saved the listing — a leading indicator of imminent sales velocity when historical sold data is unavailable.

**Note:** eBay page-view counters are **seller-only** (Seller Hub). They are not exposed in the Browse API. This metric uses `watchCount` only.

### Accessible data

| Field | Source | Notes |
|---|---|---|
| `watchCount` | Browse `itemSummaries[].watchCount` | Integer; **restricted field** — requires eBay App Check approval for watch-count access |
| `top_listings_watch_count` | Pooled sum across top 5 lowest-priced listings | Computed locally from search sample |
| `watch_listings_sampled` | Count of top-5 listings that returned `watchCount` | Confidence indicator (0–5) |

### Formula

```
top_listings = sort(itemSummaries by price asc)[:5]

top_listings_watch_count = sum(watchCount for listing in top_listings
                               where watchCount is present)
```

**Example:** Top 5 floors at $8, $9.50, $10, $11, $12 with watchers 30, 5, 15, 8, 12 → **70 pooled watchers**.

### Score logic

High watch count on the **cheapest** listings signals buyers waiting on the price floor — strongest velocity proxy without Marketplace Insights.

```
watch_attention_boost = min(top_listings_watch_count / 25, 1.0)
```

| Pooled watchers | Boost | Signal |
|---|---|---|
| ≥ 25 | 1.0 | Instant rank boost — strong imminent demand |
| 10 – 24 | 0.40 – 0.96 | Moderate attention — worth monitoring |
| 1 – 9 | 0.04 – 0.36 | Low signal |
| 0 / unavailable | 0.0 | No watch data (field restricted or no watchers) |

Helper: `watch_attention_boost()` in `catalog/market/metrics.py`.

Apply boost as a multiplier or additive bonus in the composite lot score. Items with low historical data but 25+ pooled watchers should rank sharply higher.

### API constraints

- `watchCount` is returned by `item_summary/search` — **no extra API calls** beyond the CCI fetch
- Field is omitted unless your app has Browse watch-count access (submit App Check ticket)
- Sandbox may omit `watchCount` even with credentials — production + App Check required for live data
- Page views are **not available** via Browse API (seller Hub only)

### Storage

```
ProductMarketSnapshot
  - top_listings_watch_count
  - watch_listings_sampled
  - watch_attention_boost
```

Purge per [retention policy](../ebay/compliance.md) when lot evaluation closes.

---

## 4. Shipping Friction Coefficient

Measures how competitors on the **price floor** handle shipping — free vs buyer-paid. When everyone offers free shipping on a heavy item, competitors are subsidizing fulfillment and your margins get squeezed. When competitors charge flat-rate or calculated shipping, you can enter with a competitive edge.

### What we can and cannot get from eBay

| Data | Source | Available? |
|---|---|---|
| `shippingOptions[].shippingCost` | Browse `item_summary/search` | Yes — per listing in search sample |
| `shippingOptions[].shippingCostType` | Browse `FIXED` or `CALCULATED` | Yes |
| Package weight / dimensions | Browse API | **No** — not exposed to buyer apps |
| `weight_lbs` | `RawCatalogItem.weight_lbs` (manifest) | Yes — used at item score time |

Set optional `EBAY_BUYER_ZIP` (+ `EBAY_BUYER_COUNTRY`, default `US`) to send `X-EBAY-C-ENDUSERCTX`. This improves calculated-shipping cost estimates for your fulfillment location.

### Accessible data

| Field | Source | Notes |
|---|---|---|
| `shippingCost.value` | Browse `itemSummaries[].shippingOptions` | `0` = free shipping |
| `shippingCostType` | Same | `FIXED` = flat rate; `CALCULATED` = buyer pays variable (treated as paid when cost omitted) |
| Top competitors | Top 5 lowest-priced active listings | Same cohort as watch-count metric |

### Formula

```
top_listings = sort(itemSummaries by price asc)[:5]

For each listing:
  free     if min(shippingCost.value) == 0
  paid     if min(shippingCost.value) > 0 OR shippingCostType == CALCULATED
  unknown  if no shippingOptions (excluded from denominator)

competitor_paid_shipping_percent = paid / (paid + free) * 100
competitor_free_shipping_percent = free / (paid + free) * 100
```

**Example:** 2 free + 3 paid among top 5 → **60% paid shipping** / 40% free.

### Score logic

**Snapshot-level boost** (no weight needed):

```
shipping_competitive_edge = competitor_paid_shipping_percent / 100
```

| Paid shipping % | Edge | Signal |
|---|---|---|
| ≥ 80% | ≥ 0.80 | Strong edge — competitors pass shipping cost to buyers |
| 40 – 79% | Mixed market | Moderate |
| ≤ 20% | ≤ 0.20 | Weak — most competitors subsidize shipping |

**Item-level pressure** (pairs with manifest weight):

```
shipping_margin_pressure = f(competitor_free_shipping_percent, weight_lbs)
```

| Free shipping % | Weight | Pressure | Signal |
|---|---|---|---|
| 100% | 15+ lbs | 1.0 (max) | Competitors eating heavy fulfillment — margin squeeze |
| 100% | < 10 lbs | 0.5 | Less painful on light items |
| 0% | any | 0.0 | No subsidization pressure |

Helper functions: `shipping_competitive_edge()` and `shipping_margin_pressure()` in `catalog/market/metrics.py`.

### API constraints

- Shipping data comes from the **same Browse search** as CCI — no extra calls
- `CALCULATED` listings without cost in the response are classified as **paid** (conservative)
- Listings with no `shippingOptions` are excluded from the percentage
- Sandbox may return sparse `shippingOptions`; production data is more reliable

### Storage

```
ProductMarketSnapshot
  - competitor_paid_shipping_percent
  - competitor_free_shipping_percent
  - shipping_listings_sampled
  - shipping_competitive_edge
```

`shipping_margin_pressure` is computed at **item score time** from `RawCatalogItem.weight_lbs` + snapshot free-shipping %.

Purge per [retention policy](../ebay/compliance.md) when lot evaluation closes.

---

## 5. Listing Type Ratio (LTR)

Evaluates how sellers structure deals — mostly Buy It Now (stable retail index) vs auctions (inventory dump signal). A high auction share suggests an unstable price floor.

### Accessible data

| Field | Source | Notes |
|---|---|---|
| `buyingOptions` | Browse `itemSummaries[].buyingOptions` | `FIXED_PRICE`, `AUCTION`, or both |
| Sample cohort | Unfiltered `item_summary/search` by UPC | Must include auctions — a BIN-only API filter would always show ~100% fixed price |

**Classification:**

- `fixed_price` — listing includes `FIXED_PRICE` (BIN-only or BIN+auction hybrid)
- `auction` — listing is `AUCTION` only (no BIN option)
- `unknown` / `other` — excluded from denominator

### Formula

```
fixed_price_listing_percent = fixed / (fixed + auction) * 100
auction_listing_percent     = auction / (fixed + auction) * 100
```

**Example:** 4 BIN + 2 auction in sample → **66.7% fixed** / 33.3% auction.

### Score logic

```
listing_type_stability      = fixed_price_listing_percent / 100
auction_instability_penalty = min(auction_listing_percent / 50, 1.0)
```

| Fixed % | Auction % | Stability | Penalty | Signal |
|---|---|---|---|---|
| ≥ 90% | ≤ 10% | ≥ 0.90 | ≤ 0.20 | Predictable retail index |
| 70 – 89% | 11 – 30% | Moderate | Low–moderate | Mixed market |
| ≤ 50% | ≥ 50% | ≤ 0.50 | **1.0 (max)** | Red flag — sellers dumping via auction |

Helpers: `listing_type_stability()` and `auction_instability_penalty()` in `catalog/market/metrics.py`.

### Fetch strategy

LTR requires an **unfiltered** listing search. The provider:

1. Fetches all listing types for the UPC (sample up to 200)
2. Makes one extra `limit=1` call with `buyingOptions:{FIXED_PRICE}` to get accurate BIN total for CCI
3. Computes CCI, floor price, watch count, and shipping on the **BIN subset** only

Pass `filters={"conditions": "NEW"}` etc. to narrow the market — do **not** pass `buying_options` unless you intentionally want a filtered LTR.

### Storage

```
ProductMarketSnapshot
  - fixed_price_listing_percent
  - auction_listing_percent
  - listing_type_sampled
  - listing_type_stability
  - auction_instability_penalty
```

`total_listings_count` remains the **BIN-only** total (for CCI). LTR percentages come from the unfiltered sample.

Purge per [retention policy](../ebay/compliance.md) when lot evaluation closes.

---

## 6. Power Seller Dominance

Measures whether **mega-merchants** control the BIN price floor, or whether **casual sellers** hold top slots (easier to out-optimize on listing quality).

### Accessible data

| Field | Source | Notes |
|---|---|---|
| `seller.feedbackScore` | Browse `itemSummaries[].seller` | Integer lifetime feedback count |
| `seller.feedbackPercentage` | Same | Positive feedback % (available but not used in threshold logic today) |
| Cohort | Top **10** lowest-priced **BIN** listings | Same price-sort logic as watch/shipping metrics |

eBay Browse API uses `feedbackPercentage`, not `positiveFeedbackPercentage`.

### Thresholds

| Label | Rule |
|---|---|
| **Power seller** | `feedbackScore > 50,000` |
| **Casual seller** | `feedbackScore < 1,000` |
| **Mid-tier** | Between thresholds (neither power nor casual) |

Listings without `feedbackScore` are excluded from the denominator.

### Formula

```
top_bin_listings = sort(BIN listings by price asc)[:10]

power_seller_listing_percent = count(feedbackScore > 50000) / sampled * 100
casual_seller_listing_percent = count(feedbackScore < 1000) / sampled * 100
```

**Example:** Top 10 has 3 power + 4 casual + 3 mid → **30% power** / **40% casual**.

### Score logic

```
power_seller_dominance_penalty = power_seller_listing_percent / 100
casual_seller_opportunity      = casual_seller_listing_percent / 100
```

| Power % | Casual % | Penalty | Opportunity | Signal |
|---|---|---|---|---|
| ≥ 80% | ≤ 10% | ≥ 0.80 | Low | Mega-merchants own the floor — penny-war risk |
| ≤ 20% | ≥ 60% | ≤ 0.20 | High | Casual sellers — weak listings, easy to beat on quality |
| Mixed | Mixed | Moderate | Moderate | Competitive but not dominated |

Helpers: `power_seller_dominance_penalty()` and `casual_seller_opportunity()` in `catalog/market/metrics.py`.

### Compliance

Only **aggregated percentages** are stored — no seller usernames or individual feedback scores per [retention policy](../ebay/compliance.md).

### Storage

```
ProductMarketSnapshot
  - power_seller_listing_percent
  - casual_seller_listing_percent
  - power_seller_listings_sampled
  - power_seller_dominance_penalty
  - casual_seller_opportunity
```

Purge per [retention policy](../ebay/compliance.md) when lot evaluation closes.

---

## 7. Price Clustering and Standard Deviation

Detects whether the BIN price floor is **tight and predictable** or **wide and chaotic**. Uses population standard deviation across the top 15 lowest-priced BIN listings.

### Accessible data

| Field | Source |
|---|---|
| `price.value` | Browse `itemSummaries[].price` on BIN listings |
| Cohort | Top **15** lowest-priced **BIN** listings |

Requires at least **2** priced listings to compute std dev.

### Formula

```
prices = [price.value for top 15 lowest BIN listings]

mean = average(prices)
std_dev = sqrt(sum((price - mean)^2) / N)     # population std dev

coefficient_of_variation = std_dev / mean * 100   # scale-invariant %
```

**Example:** Prices $10, $10.50, $11, $30 → mean $15.38, std dev $8.81, CV **57.3%** (chaotic — one outlier listing).

### Score logic (interpretation is tunable)

We store **both** tightness and dispersion so composite scoring can weight either direction:

```
price_cluster_tightness   # 1.0 = tight, 0.0 = chaotic
price_dispersion_penalty  # inverse of tightness
```

Normalized from coefficient of variation (CV):

| CV | Tightness | Dispersion | Reading |
|---|---|---|---|
| ≤ 5% | 1.0 | 0.0 | Tight cluster — uniform market, buyers agree on value |
| 15% | 0.5 | 0.5 | Moderate spread |
| ≥ 25% | 0.0 | 1.0 | Chaotic — confused sellers, parts vs whole, listing friction |

**Is chaos good or bad?** Both, depending on strategy:

- **Tight cluster (good for):** Predictable comps, stable margin planning, retail-index items
- **Wide dispersion (good for):** Finding mispriced listings to undercut; **bad for:** buyer confusion, parts/condition mismatch on the floor

Tune at composite score time — use `price_cluster_tightness` as a boost *or* `price_dispersion_penalty` as a penalty, not both.

Helpers: `population_std_dev()`, `price_coefficient_of_variation()`, `price_cluster_tightness()`, `price_dispersion_penalty()` in `catalog/market/metrics.py`.

### Storage

```
ProductMarketSnapshot
  - top_listings_price_std_dev
  - top_listings_price_mean
  - top_listings_price_cluster_sampled
  - price_coefficient_of_variation
  - price_cluster_tightness
  - price_dispersion_penalty
```

Purge per [retention policy](../ebay/compliance.md) when lot evaluation closes.

---

## 8. Returns Policy Confidence Delta

Tracks how competitors handle returns on the price floor — competitive pressure to match generous policies vs. category risk when returns are rare.

### Feasibility note

`returnTerms` is **not** in `item_summary/search`. It requires one bulk **`getItems`** call (`/buy/browse/v1/item/?item_ids=...`, max **20** IDs) for the top lowest-priced BIN listings. If that call fails, return metrics are omitted but the rest of the snapshot still saves.

### Accessible data

| Field | Source | Notes |
|---|---|---|
| `returnTerms.returnsAccepted` | Browse `getItems` | Boolean |
| `returnTerms.returnPeriod` | Same | `{unit: DAY|MONTH|YEAR, value: N}` |
| `returnShippingCostPayer` | Same | `SELLER` = free return shipping |
| Cohort | Top **15** lowest-priced **BIN** listings | Same sort as price clustering |

Search summaries include `topRatedBuyingExperience` (implies 30-day returns) but lack window length and free-return shipping detail — insufficient for this metric alone.

### Classification

| Label | Rule |
|---|---|
| **generous_free** | Returns accepted + seller pays return shipping + **30+ day** window |
| **no_returns** | `returnsAccepted = false` |
| **returns_not_free** | Returns accepted but buyer pays return shipping |
| **short_window** | Seller-paid returns with &lt; 30 days |
| **unknown** | Missing `returnTerms` — excluded from denominator |

`MONTH` values are converted at 30 days/month (2 months → 60 days).

### Formula

```
generous_free_return_percent = generous_free / classified * 100
no_returns_percent           = no_returns / classified * 100
```

**Example:** 2 generous + 1 no-returns + 1 buyer-pays (excluded from generous/no split but counted in classified=3) → **66.7% generous** / **33.3% no returns**.

### Score logic (dual signal)

```
return_match_pressure       = generous_free_return_percent / 100
return_category_risk_penalty = min(no_returns_percent / 50, 1.0)
```

| Generous % | No-returns % | Match pressure | Category risk | Reading |
|---|---|---|---|---|
| ≥ 80% | ≤ 10% | High | Low | Must offer comparable free returns to compete |
| ≤ 20% | ≥ 50% | Low | **High** | High-defect / high-risk category (e.g. some auto electronics) |
| Mixed | Mixed | Moderate | Moderate | Normal retail category |

Use **match pressure** for margin/cost planning; use **category risk** to widen your risk buffer on liquidation buys.

Helpers: `classify_return_terms()`, `return_match_pressure()`, `return_category_risk_penalty()` in `catalog/market/metrics.py`.

### API cost

+1 `getItems` request per snapshot (≤ 15 item IDs). Rate-limit alongside existing Browse calls.

### Storage

```
ProductMarketSnapshot
  - generous_free_return_percent
  - no_returns_percent
  - return_policy_sampled
  - return_match_pressure
  - return_category_risk_penalty
```

Only aggregated percentages are stored — no raw `returnTerms` JSON per [retention policy](../ebay/compliance.md).

Purge per [retention policy](../ebay/compliance.md) when lot evaluation closes.

---

## 9. Multi-Market Matching Score (Data Integrity Multiplier)

Scores **catalog data cleanliness** — whether a product has the structured identifiers needed for multi-marketplace listing and search visibility. This is **not** an eBay Browse metric; it evaluates your canonical `Product` + manifest mapping after enrichment.

### Accessible data

| Field | Source | Maps to |
|---|---|---|
| GTIN / UPC / EAN | `ProductIdentifier` (`UPC`) | `gtin` |
| MPN | `ProductIdentifier` or manifest `CatalogItemIdentifier` | `mpn` |
| Brand | `Product.brand` | `brand` |
| Manufacturer | `Product.manufacturer` | supplemental bonus |
| Model | `Product.model` | supplemental bonus |
| Manifest UPC match | `RawCatalogItem` UPC == `Product` UPC | cross-source validation bonus |

No extra API calls — computed from data already stored during import + enrichment.

### Formula

```
critical_present = count(gtin, mpn, brand present)

multiplier = 0.80 + (critical_present / 3) * 0.20

+ 0.05 if manufacturer present
+ 0.05 if model present
+ 0.05 if manifest UPC matches product UPC

cap at 1.20
```

| Critical fields present | Base multiplier | With all bonuses |
|---|---|---|
| 0 / 3 | **0.80** | 0.95 max |
| 1 / 3 | 0.87 | 1.02 |
| 2 / 3 | 0.93 | 1.08 |
| 3 / 3 | **1.00** | **1.15** (typical full enrich) |
| 3 / 3 + all bonuses | — | **1.20** max |

### Score logic

Apply as a **multiplier** on composite item/lot scores:

```
adjusted_score = base_score * product.data_integrity_multiplier
```

- **Low multiplier (0.80):** Missing GTIN/MPN/brand — poor organic visibility, listing tool may fail cross-market feeds
- **High multiplier (1.00–1.20):** Clean identifier map — safe for automated listing pipelines

Helper: `data_integrity_multiplier()` in `catalog/scoring/data_integrity.py`.

### When it runs

Computed and stored on `Product.data_integrity_multiplier` during **enrichment** (`ProductEnrichmentService._upsert_product`). Re-run enrichment after manifest fixes to refresh.

### Storage

```
Product
  - data_integrity_multiplier    # 0.80 – 1.20
```

Not stored on `ProductMarketSnapshot` — this is catalog quality, not marketplace competition.

---

## 10. Dynamic Availability Stagnation

Identifies items whose **active floor listings have been sitting without turning over**. Stagnant inventory on eBay often signals weak demand or a price floor that buyers ignore.

### Accessible data (Browse API)

| Field | Source | Notes |
|---|---|---|
| `itemOriginDate` | `itemSummaries[]` in `item_summary/search` | Preferred — retained when a seller relists |
| `itemCreationDate` | `itemSummaries[]` | Fallback when `itemOriginDate` is absent |
| `itemEndDate` | `itemSummaries[]` | Scheduled end time; not used for age (GTC listings end far in the future) |

Both origin/creation timestamps are returned on every `itemSummaries` row — **no extra API calls**.

### Cohort

All **Buy It Now** listings in the fetched search sample (same `fixed_listings` subset used for CCI, shipping, and power-seller metrics).

### Formula

```
listing_age_days = (snapshot_time - itemOriginDate) in days
                 # fallback to itemCreationDate

avg_listing_age_days = mean(listing_age_days)

stale_listing_percent = count(age >= 60 days) / sampled * 100
```

**Example:** 4 BIN listings aged 11d, 91d, 181d, 3d → **avg 71.5d**, **50% stale** (2 of 4 ≥ 60d).

### Score logic (dual signal)

```
listing_stagnation_penalty = min(stale_listing_percent / 80, 1.0)
listing_turnover_boost     = 1.0 when avg_listing_age_days < 14
                           = linear decay from 14 → 60 days
                           = 0.0 when avg >= 60 days
```

| Avg age | Stale % | Stagnation penalty | Turnover boost | Reading |
|---|---|---|---|---|
| < 14d | < 20% | Low | **High** | Fast-moving market — strong positive |
| 30–45d | 40–60% | Moderate | Moderate | Normal turnover |
| > 60d | ≥ 80% | **High** | Low | Dead inventory signal — avoid or discount heavily |

Helpers: `listing_age_stats()`, `listing_stagnation_penalty()`, `listing_turnover_boost()` in `catalog/market/metrics.py`.

### API cost

None beyond the existing Browse search — timestamps ship with `itemSummaries`.

### Storage

```
ProductMarketSnapshot
  - avg_listing_age_days
  - stale_listing_percent
  - availability_listings_sampled
  - listing_stagnation_penalty
  - listing_turnover_boost
```

Only aggregated age statistics are stored — no per-listing timestamps per [retention policy](../ebay/compliance.md).

Purge per [retention policy](../ebay/compliance.md) when lot evaluation closes.

---

## 11. Listing Velocity Burn Rate (Title Age Index)

Measures **how fresh vs. hoarded** the active BIN market is by looking at when sellers *created* their current listings. Unlike metric #10 (which uses `itemOriginDate` for market tenure), this metric uses **`itemCreationDate`** — the burn rate signal from sellers paying listing fees or renewing GTC slots.

### Accessible data (Browse API)

| Field | Source | Notes |
|---|---|---|
| `itemCreationDate` | `itemSummaries[]` in `item_summary/search` | When the current listing was created |
| `itemId` | `itemSummaries[]` | Available but not stored — compliance |

No extra API calls.

### Cohort

All **Buy It Now** listings in the fetched search sample.

### Formula

```
fresh_listing_percent  = count(age ≤ 7 days)  / sampled * 100
recent_listing_percent = count(age ≤ 14 days) / sampled * 100
legacy_listing_percent = count(age > 90 days) / sampled * 100

fresh_to_legacy_ratio  = count(age ≤ 7 days) / count(age > 90 days)
```

**Example:** 20 active listings, 2 fresh (≤7d), 16 recent (≤14d), 18 legacy (>90d):
- **fresh/legacy ratio = 2/18 = 0.11** — hoarded dead inventory
- **legacy = 90%** → max hoard penalty

**Example:** 10 listings, 8 created in last 14 days:
- **recent = 80%** → max velocity boost

### Score logic (dual signal)

```
listing_velocity_boost    = min(recent_listing_percent / 80, 1.0)
legacy_inventory_penalty  = min(legacy_listing_percent / 80, 1.0)
```

| Recent % (≤14d) | Legacy % (>90d) | Velocity boost | Hoard penalty | Reading |
|---|---|---|---|---|
| ≥ 80% | ≤ 20% | **High** | Low | Inventory churning — strong buy signal |
| 40–60% | 40–60% | Moderate | Moderate | Normal market |
| ≤ 20% | ≥ 80% | Low | **High** | Sellers hoarding unsold listings |

Use **velocity boost** as a positive leading indicator; use **hoard penalty** to avoid lots where the market is stuck paying renewal fees on dead stock.

Helpers: `listing_velocity_stats()`, `listing_velocity_boost()`, `legacy_inventory_penalty()` in `catalog/market/metrics.py`.

### Relationship to metric #10

| | Metric #10 (Stagnation) | Metric #11 (Velocity Burn) |
|---|---|---|
| Timestamp | `itemOriginDate` (survives relist) | `itemCreationDate` (current listing birth) |
| Question | How long has inventory been on the market? | How much is fresh vs. ancient stock? |
| Fresh signal | Avg age < 14 days | 80%+ created ≤ 14 days |
| Stale signal | 80%+ online 60+ days | 80%+ created 90+ days ago |

### API cost

None beyond the existing Browse search.

### Storage

```
ProductMarketSnapshot
  - fresh_listing_percent
  - recent_listing_percent
  - legacy_listing_percent
  - fresh_to_legacy_ratio
  - velocity_listings_sampled
  - listing_velocity_boost
  - legacy_inventory_penalty
```

Only aggregated percentages and ratios are stored — no `itemId` or per-listing timestamps per [retention policy](../ebay/compliance.md).

Purge per [retention policy](../ebay/compliance.md) when lot evaluation closes.

---

## 12. Title Optimization Friction (Amateur Delta)

Assesses **competitor listing skill** by measuring how well floor sellers optimize their eBay titles. Short, lazy titles leave search traffic on the table — your enrichment pipeline can auto-generate rich 80-character titles from structured manufacturer data and outrank them.

### Accessible data (Browse API)

| Field | Source | Notes |
|---|---|---|
| `title` | `itemSummaries[]` in `item_summary/search` | Raw listing title string |

No extra API calls. Only aggregated length statistics are stored — no raw title text per [retention policy](../ebay/compliance.md).

### Cohort

Top **10 lowest-priced Buy It Now** listings (same floor cohort as Power Seller Dominance).

### Formula

```
avg_competitor_title_length = mean(len(title.strip()) for top 10 BIN listings)

short_title_percent = count(len(title) < 45) / sampled * 100
```

eBay allows up to **80 characters**. Titles under **45 characters** are treated as lazy/amateur (e.g. `"DeWalt Drill New"` at 16 chars).

**Example:** Top 10 avg title length = **35 chars**, 8/10 under 45 chars → **80% short** → max optimization opportunity.

### Score logic

```
title_optimization_boost = 1.0 when avg_title_length ≤ 40
                         = linear decay from 40 → 70 chars
                         = 0.0 when avg_title_length ≥ 70

optimization_bonus_points = title_optimization_boost * 15
```

| Avg title length | Short % | Boost | Bonus points | Reading |
|---|---|---|---|---|
| ≤ 40 chars | High | **1.0** | **+15** | Amateur competitors — easy SEO win |
| 55 chars | Mixed | 0.5 | +7.5 | Moderate opportunity |
| ≥ 70 chars | Low | 0.0 | +0 | Skilled competitors — titles already optimized |

At composite score time, add `optimization_bonus_points` to the item score. Pair with `Product.data_integrity_multiplier` and manifest brand/model data to justify the auto-generated 80-character title advantage.

Helpers: `title_length_stats()`, `title_optimization_boost()`, `title_optimization_bonus_points()` in `catalog/market/metrics.py`.

### API cost

None beyond the existing Browse search.

### Storage

```
ProductMarketSnapshot
  - avg_competitor_title_length
  - short_title_percent
  - title_optimization_sampled
  - title_optimization_boost
```

Raw competitor titles are **not** persisted — only aggregated length metrics.

Purge per [retention policy](../ebay/compliance.md) when lot evaluation closes.

---

## 13. Image Satiation Score (Visual Trust Gap)

Evaluates **competitor listing imagery** to find categories where buyers face sparse, low-trust photos. If floor sellers only upload a single image, your pipeline can inject 4–5 clean stock photos and capture the visual trust gap.

### Accessible data (Browse API)

| Field | Source | Notes |
|---|---|---|
| `image` | `itemSummaries[]` | Primary product photo (`image.imageUrl`) |
| `additionalImages` | `itemSummaries[]` | Supplemental photos array |

Both fields ship with `item_summary/search` — **no extra API calls**. Image URLs are counted at fetch time but **not stored** per [retention policy](../ebay/compliance.md).

### Cohort

Top **10 lowest-priced Buy It Now** listings (same floor cohort as Title Optimization and Power Seller Dominance).

### Formula

```
listing_image_count = 1 if image.imageUrl present else 0
                    + count(additionalImages[].imageUrl)

avg_competitor_image_count = mean(listing_image_count for top 10)

single_image_percent = count(listing_image_count <= 1) / sampled * 100
```

**Example:** 3 floor listings with 1, 3, and 0 photos → **avg 1.33**, **67% single-image**.

### Score logic

```
visual_trust_gap_boost = 1.0 when avg_image_count ≤ 1.5
                       = linear decay from 1.5 → 4 photos
                       = 0.0 when avg_image_count ≥ 4

visual_trust_bonus_points = visual_trust_gap_boost * 10
```

| Avg photos | Single-image % | Boost | Bonus points | Reading |
|---|---|---|---|---|
| ≤ 1.5 | High | **1.0** | **+10** | Single blurry photo market — easy visual win |
| 2.5–3 | Mixed | 0.5 | +5 | Moderate opportunity |
| ≥ 4 | Low | 0.0 | +0 | Competitors already image-saturated |

Pipeline target: **4–5 high-resolution stock images** per listing. Pair with enrichment image URLs from UPC lookup when available.

Helpers: `listing_image_count()`, `image_satiation_stats()`, `visual_trust_gap_boost()`, `visual_trust_bonus_points()` in `catalog/market/metrics.py`.

### API cost

None beyond the existing Browse search.

### Storage

```
ProductMarketSnapshot
  - avg_competitor_image_count
  - single_image_percent
  - image_satiation_sampled
  - visual_trust_gap_boost
```

Only aggregated image counts are stored — no image URLs or arrays.

Purge per [retention policy](../ebay/compliance.md) when lot evaluation closes.

---

## 14. Shipping Window Competitiveness

Evaluates **how quickly competitors can deliver** so you can spot categories where a garage-based 24-hour shipper has a logistics edge over drop-shippers quoting 7–10 day windows.

### Accessible data (Browse API)

| Field | Source | Notes |
|---|---|---|
| `minEstimatedDeliveryDate` | `itemSummaries[].shippingOptions[]` | Earliest projected delivery |
| `maxEstimatedDeliveryDate` | `itemSummaries[].shippingOptions[]` | Latest projected delivery |

Browse does **not** expose raw seller handling time. Delivery estimates combine handling + carrier transit. Set `EBAY_BUYER_ZIP` (and optionally `EBAY_BUYER_COUNTRY`) so the provider sends `X-EBAY-C-ENDUSERCTX` — eBay strongly recommends this for accurate delivery windows.

No extra API calls beyond the existing Browse search.

### Cohort

Top **10 lowest-priced Buy It Now** listings.

### Formula

```
min_delivery_lead_hours = hours(minEstimatedDeliveryDate - snapshot_time)

avg_min_delivery_days = mean(min_delivery_lead_hours) / 24

fast_handling_percent = count(lead <= 96 hours) / sampled * 100
slow_shipping_percent = count(lead >= 168 hours) / sampled * 100
```

**Handling proxy:** listings with `min_delivery_lead_hours <= 96` (4 calendar days) are treated as offering sub-48-hour handling plus quick domestic transit. Listings with `lead >= 168` hours (7+ days) signal drop-shipper-style delays.

**Example:** Avg min delivery **8.5 days**, 90% slow → garage shipper with 24h handling has a major edge.

### Score logic

```
shipping_window_opportunity_boost = min(slow_shipping_percent / 80, 1.0)
shipping_window_bonus_points      = shipping_window_opportunity_boost * 12
```

| Avg min delivery | Fast % | Slow % | Boost | Bonus | Reading |
|---|---|---|---|---|---|
| ≤ 3 days | High | Low | Low | +0–3 | Competitors already ship fast |
| 5–7 days | Mixed | Mixed | Moderate | +6 | Some room to differentiate |
| ≥ 8 days | Low | **≥ 80%** | **High** | **+12** | Drop-ship flooded — garage shipper wins |

Helpers: `shipping_window_stats()`, `shipping_window_opportunity_boost()`, `shipping_window_bonus_points()` in `catalog/market/metrics.py`.

### API cost

None beyond the existing Browse search (buyer zip header recommended).

### Storage

```
ProductMarketSnapshot
  - avg_min_delivery_days
  - fast_handling_percent
  - slow_shipping_percent
  - shipping_window_sampled
  - shipping_window_opportunity_boost
```

Only aggregated delivery-window statistics are stored — no per-listing dates per [retention policy](../ebay/compliance.md).

Purge per [retention policy](../ebay/compliance.md) when lot evaluation closes.

---

## 15. Multi-Unit Listing Depth (Liquidation Predictor)

Detects whether **other liquidators have already flooded** the market with bulk BIN inventory. Casual sellers typically list a single unit; deep quantity signals a professional liquidator sitting on pallets.

### Accessible data (Browse API)

| Field | Source | Notes |
|---|---|---|
| `estimatedAvailabilities` | `getItems` bulk fetch | `estimatedAvailableQuantity` or `MORE_THAN` threshold |
| `quantityLimitPerBuyer` | `getItems` bulk fetch | Fallback when exact quantity is hidden |

Quantity is **not** in `item_summary/search` — fetched via the same bulk `getItems` call already used for return policy (no extra API round-trip).

### Cohort

Top **15 lowest-priced Buy It Now** listings (shared `getItems` fetch with Returns Policy Confidence).

### Formula

```
listing_quantity = estimatedAvailableQuantity
                 | (availabilityThreshold + 1) when MORE_THAN
                 | 1 when unknown

avg_stock_per_seller   = mean(sum(listing_quantity) per seller)
avg_listing_quantity   = mean(listing_quantity)
bulk_listing_percent   = count(quantity > 10) / sampled * 100
single_unit_listing_percent = count(quantity <= 1) / sampled * 100
```

**Example:** 10 casual sellers at 1 unit each → **avg 1.0**, **0% bulk** (healthy). Two sellers at 150 units → **avg 75+**, **high saturation penalty**.

### Score logic

```
liquidation_saturation_penalty = max(
    scale(avg_stock_per_seller from 1 → 10),
    scale(bulk_listing_percent from 0 → 40%)
)
```

| Avg stock/seller | Bulk listing % | Penalty | Reading |
|---|---|---|---|
| ≤ 1 | ≤ 10% | **0** | Casual one-off sellers — room to enter |
| 5 | 25% | ~0.5 | Mixed market |
| ≥ 10 | ≥ 40% | **1.0** | Liquidators already swarmed — protect margins |

Apply `liquidation_saturation_penalty` as a **downside multiplier** on composite lot scores (inverse of opportunity boosts).

Helpers: `resolve_listing_quantity()`, `listing_depth_stats()`, `liquidation_saturation_penalty()` in `catalog/market/metrics.py`.

### API cost

No additional calls — piggybacks on the existing `getItems` bulk fetch for return policy.

### Storage

```
ProductMarketSnapshot
  - avg_stock_per_seller
  - avg_listing_quantity
  - bulk_listing_percent
  - single_unit_listing_percent
  - listing_depth_sampled
  - liquidation_saturation_penalty
```

Only aggregated quantity statistics are stored — no per-listing inventory counts long-term per [retention policy](../ebay/compliance.md).

Purge per [retention policy](../ebay/compliance.md) when lot evaluation closes.

---

## Future metrics (planned)

| Metric | Primary inputs | Status |
|---|---|---|
| Multi-Channel Price Arbitrage Delta | reference retail, lowest BIN, supplier cost | Implemented |
| Watch Count Attention | pooled watchCount on top 5 lowest listings | Implemented |
| Shipping Friction Coefficient | competitor shipping config on top 5 listings + manifest weight | Implemented |
| Listing Type Ratio (LTR) | FIXED_PRICE vs AUCTION buyingOptions in sample | Implemented |
| Power Seller Dominance | feedbackScore on top 10 lowest BIN listings | Implemented |
| Price Clustering (std dev) | price dispersion on top 15 lowest BIN listings | Implemented |
| Returns Policy Confidence Delta | returnTerms via bulk getItems on top 15 BIN listings | Implemented |
| Data Integrity Multiplier | GTIN/MPN/brand coverage on Product + manifest | Implemented |
| Dynamic Availability Stagnation | itemOriginDate / itemCreationDate on BIN sample | Implemented |
| Listing Velocity Burn Rate | itemCreationDate fresh vs legacy ratio on BIN sample | Implemented |
| Title Optimization Friction | avg title length on top 10 lowest BIN listings | Implemented |
| Image Satiation Score | primary + additionalImages count on top 10 BIN listings | Implemented |
| Shipping Window Competitiveness | minEstimatedDeliveryDate lead times on top 10 BIN listings | Implemented |
| Multi-Unit Listing Depth | estimatedAvailabilities via bulk getItems on top 15 BIN listings | Implemented |
| Net margin filter | `supplier_unit_cost`, active floor price, fee model | Planned |
| Logistics filter | `weight_lbs`, dimensions (TBD) | Planned |
| Price dispersion | std dev of prices in sample | Implemented |
| Mega-seller dominance | % of sample listings from top 1–2 sellers | Planned |

Add new metrics to this file before implementing them.

---

## Composite item and lot score (v1)

Computed on demand by `LotScoringService` — not stored on `ProductMarketSnapshot`. Use when evaluating a manifest batch or individual matched line.

### Inputs

| Source | Fields |
|---|---|
| `ProductMarketSnapshot` | Pre-derived boosts/penalties from metrics 1–15 |
| `RawCatalogItem` | `supplier_unit_cost`, `weight_lbs`, `quantity` |
| `Product` | `data_integrity_multiplier` (metric 9) |

At score time, also compute:

- `competition_penalty` from `competition_concentration_index` (metric 1)
- `wholesale_pricing_cushion` (metric 2) → margin component
- `shipping_margin_pressure` (metric 4) from manifest weight + competitor free-shipping %

### Item formula

```
base_score = 50

opportunity_points = sum(
    watch_attention_boost × 10,
    shipping_competitive_edge × 8,
    casual_seller_opportunity × 8,
    listing_type_stability × 5,
    listing_turnover_boost × 8,
    listing_velocity_boost × 8,
    price_cluster_tightness × 5,
    title bonus (0–15),
    visual bonus (0–10),
    shipping window bonus (0–12),
) capped at 75

margin_points = tiered from wholesale cushion % (−25 to +20)

penalty_points = mean(active penalties) × 45, capped at 45
  penalties: competition, auction instability, power seller dominance,
  stagnation, legacy inventory, liquidation saturation, return risk,
  return match pressure, price dispersion, shipping margin pressure

raw_score = clamp(base + opportunity + margin − penalty, 0, 100)
adjusted_score = clamp(raw_score × data_integrity_multiplier, 0, 100)
```

### Lot rollup

```
lot_score = Σ(adjusted_score × quantity) / Σ(quantity)
```

Only `enrichment_status=MATCHED` lines with a linked product and marketplace snapshot are included. Others are reported as skipped with a reason (`NO_MARKET_SNAPSHOT`, `NO_PRODUCT`, etc.).

### CLI

```bash
python manage.py score_lot --batch-id <id> [--fetch-missing-snapshots] [--show-items]
```

Persistence of lot evaluation results (e.g. `LotEvaluation` model) is deferred — v1 returns structured dicts / stdout only.
