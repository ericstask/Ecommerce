# eBay API Compliance Guide

Operational rules for this project's eBay integration. **Do not copy eBay's full legal policies here** — always verify against the official links below before shipping changes.

Last reviewed: 2026-07-12

## Official references

| Document | URL |
|---|---|
| API License Agreement | https://developer.ebay.com/join/api-license-agreement |
| Developer Program | https://developer.ebay.com/ |
| OAuth authorization | https://developer.ebay.com/develop/guides-v2/authorization |
| Browse API | https://developer.ebay.com/api-docs/buy/browse/overview.html |
| Catalog API | https://developer.ebay.com/api-docs/commerce/catalog/overview.html |

### Restricted Browse fields

| Field | Access |
|---|---|
| `watchCount` | Requires eBay **App Check** approval. Request watch-count access in your App Check ticket (Browse API). Field is omitted from responses until approved. |

Page-view counters are seller-only (Seller Hub) and are **not** available via Browse API.
| Rate limits | https://developer.ebay.com/develop/apis/api-documentation |

When implementing or changing eBay features, read the relevant official page for the API in use. If our practices conflict with eBay's current policy, **eBay's policy wins**.

---

## What this project uses

| API | Auth | Purpose | Code |
|---|---|---|---|
| **Catalog API** | User access token (`EBAY_USER_ACCESS_TOKEN`) | Canonical product data by UPC/GTIN | `catalog/lookup/ebay.py` |
| **Browse API** | Application token (`EBAY_APP_ID` + `EBAY_CERT_ID`) | Fallback listing search by GTIN | `catalog/lookup/ebay.py` |

**OAuth scopes in use:**
- Application: `https://api.ebay.com/oauth/api_scope`
- User (portal-generated): includes Catalog read access granted at consent time

**Marketplace:** `EBAY_US` (Browse API only)

**Enrichment order:** UPCItemDB is tried before eBay (`catalog/lookup/registry.py`). eBay is a secondary lookup source.

---

## Credentials and secrets

| Rule | Detail |
|---|---|
| Never commit credentials | `EBAY_APP_ID`, `EBAY_CERT_ID`, `EBAY_USER_ACCESS_TOKEN` live in `.env` only |
| Never log tokens | Log provider name and UPC; never log access tokens or Cert ID |
| Rotate if exposed | If Cert ID or user token is leaked, rotate via the eBay Developer Portal immediately |
| Single-user model | One sandbox/production user token from the portal is sufficient for this app |
| Token lifetime | User tokens expire in ~2 hours; regenerate from the portal until refresh flow is built |
| Sandbox vs production | `EBAY_ENV=sandbox` for testing; switch to `production` only with production keys |

---

## API usage rules (project)

| Rule | Detail |
|---|---|
| Official APIs only | Use eBay REST APIs — no scraping eBay.com pages |
| GTIN lookup only | Search by UPC/GTIN (`gtin` param); do not bulk-harvest catalog data |
| Minimal requests | Catalog first (limit 1 result); Browse fallback only on `NOT_FOUND` |
| Respect rate limits | Add delays for batch operations; avoid tight loops over many UPCs |
| Timeouts | All eBay HTTP calls use a 10s timeout |
| Error handling | Failed lookups must not crash enrichment; mark item `NOT_FOUND` or try next provider |

---

## Data we store

eBay data is used to enrich internal `Product` records during manifest import. We persist:

| Field | Source |
|---|---|
| `title` | Catalog or Browse response |
| `brand` | Catalog response (or aspects) |
| `model` | Catalog aspects / MPN |
| `category` | Browse response only (Catalog leaves null) |
| `ProductIdentifier` (UPC) | Input UPC + provider source tag |

We do **not** currently store:
- eBay listing prices, seller info, or item IDs
- Raw eBay API responses (except manifest `raw_data` from suppliers, not eBay)
- eBay product images (accepted in lookup dict but not persisted to `Product` yet)

Before adding new persisted fields from eBay (images, prices, EPIDs, etc.), check the API License Agreement for data-use restrictions.

---

## Data retention policy

eBay market and pricing data may only be cached while it is needed for **active lot evaluation**. This project does not build a permanent eBay price database.

### What we retain (when scoring is implemented)

Store **aggregated evaluation metrics**, not raw listing dumps:

- Active listing count (`total` from Browse API)
- Lowest active price, price percentiles (computed from fetched listings)
- Fetch timestamp and data source (`browse`, `catalog`)
- Derived scores (margin, competition flags) — our calculations, not raw eBay payloads

### When to delete

Purge all eBay-sourced snapshots and pricing data for a lot when **any** terminal event occurs:

| Event | Action |
|---|---|
| Lot rejected by score filter | Delete associated eBay market snapshots |
| Lot rejected manually | Delete associated eBay market snapshots |
| Lot auto-rejected (timeout / no response) | Delete associated eBay market snapshots |
| Lot accepted and evaluation closed | Delete snapshots no longer needed for that decision |

Deletion must complete within **30 days** of the terminal event (per eBay API License data retention guidance).

### What we do not retain long-term

- Raw Browse API response JSON
- Seller usernames, item IDs, or listing URLs (unless a future feature requires them and passes compliance review)
- Sold/completed listing history (Marketplace Insights is **not** in scope for this MVP)
- Category-wide or market-wide statistics unrelated to a specific UPC under evaluation

### Principle

> Fetch → score → decide → purge. eBay data exists to answer "should I buy this lot?" — not to build a comps archive.

---

## Sandbox vs production

| Environment | API root | Data |
|---|---|---|
| `sandbox` | `api.sandbox.ebay.com` | Sparse/mock; good for auth and parsing tests |
| `production` | `api.ebay.com` | Real catalog and listing data |

Do not point production keys at sandbox endpoints or vice versa.

---

## Checklist before merging eBay changes

- [ ] Credentials remain in `.env` / environment only — not in code, tests, or docs
- [ ] No new eBay API calls without a documented purpose in `docs/catalog/architecture.md`
- [ ] Batch/loop code includes rate-conscious pacing
- [ ] New scopes or APIs are noted in this file with their official doc link
- [ ] User-facing features displaying eBay data are reviewed against the API License Agreement
- [ ] Tests mock HTTP — no live eBay calls in the test suite

---

## Out of scope (not implemented)

These require additional eBay compliance review before building:

- Displaying eBay listings or prices to end users
- Storing eBay images or linking to eBay product pages
- Marketplace Insights API (sold comps, sell-through — not available for this MVP)
- Selling on eBay (Inventory, Fulfillment, Account APIs)
- Multi-user OAuth (RuName, callback URLs, refresh token storage)
- Notifications / webhooks
