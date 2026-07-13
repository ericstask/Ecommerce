# Catalog App Architecture

The catalog app ingests liquidation supplier data: it discovers available lots, downloads their item-level manifests, imports each row into the database, and enriches items with canonical product data via UPC lookup.

## Pipeline overview

```mermaid
flowchart LR
    subgraph fetch [1. Fetch]
        API[Supplier API] --> Fetcher[CatalogFetcher]
        Fetcher --> SL[SupplierListing]
    end

    subgraph download [2. Download]
        SL --> DL[ManifestDownloadService]
        DL --> File[Local manifest file]
    end

    subgraph import [3. Import]
        File --> Importer[CatalogImporter]
        Importer --> Batch[CatalogBatch]
        Importer --> Item[RawCatalogItem]
    end

    subgraph enrich [4. Enrich]
        Item --> Svc[ProductEnrichmentService]
        Svc --> Lookup[Lookup Providers]
        Lookup --> Product[Product]
        Product --> Item
    end
```

Typical end-to-end workflow:

1. **Fetch** active supplier listings into `SupplierListing`
2. **Download** manifest spreadsheets to local disk
3. **Import** manifest rows into `CatalogBatch` + `RawCatalogItem`
4. **Enrich** items by looking up UPCs and linking or creating `Product` records

Steps 2–4 can be chained: `download_manifest --import` downloads and immediately imports each file.

## Scoring

After enrichment, items and lots are evaluated on demand from the latest `ProductMarketSnapshot` per product plus manifest fields (`supplier_unit_cost`, `weight_lbs`, `quantity`). Composite scores are **not** persisted on snapshots — they are computed at evaluation time. See [scoring metrics](scoring-metrics.md) for metric definitions and the composite formula.

```bash
# Score a batch using cached snapshots
python manage.py score_lot --batch-id <id>

# Fetch missing eBay snapshots before scoring
python manage.py score_lot --batch-id <id> --fetch-missing-snapshots

# Include per-line breakdown
python manage.py score_lot --batch-id <id> --show-items
```

**Service:** `catalog/services/lot_scoring.py` (`LotScoringService`)

**Formula:** `catalog/scoring/item_score.py` — combines base score, opportunity boosts, margin cushion, penalties, and `Product.data_integrity_multiplier`; lot score is quantity-weighted average of item `adjusted_score` values.

## Data model

```mermaid
erDiagram
    SupplierListing ||--o{ CatalogBatch : "optional FK"
    CatalogBatch ||--|{ RawCatalogItem : contains
    RawCatalogItem ||--o{ CatalogItemIdentifier : has
    RawCatalogItem }o--o| Product : "enriched to"
    Product ||--|{ ProductIdentifier : has

    SupplierListing {
        string supplier_key
        string external_id
        string manifest_url
        bool is_active
    }

    CatalogBatch {
        string source_file
        string file_hash
    }

    RawCatalogItem {
        string enrichment_status
        string raw_title
    }

    Product {
        string title
        string brand
    }
```

### SupplierListing

A lot or package offered by a supplier (e.g. a Direct Liquidation auction). Populated by catalog fetchers. Key fields:

- `supplier_key` + `external_id` — unique together; stable identity across fetches
- `manifest_url` — link to the item-level spreadsheet
- `is_active` — set to `False` when a listing disappears from the supplier catalog
- `local_manifest_path`, `manifest_hash` — set after download

### CatalogBatch

One manifest import run. Optionally linked to the `SupplierListing` the manifest came from. Stores the source file path and SHA-256 hash for deduplication.

### RawCatalogItem

A single row from an imported manifest, before enrichment. Starts with `enrichment_status=PENDING`. Identifiers (UPC, MPN, LPN, etc.) are stored in `CatalogItemIdentifier`, not on the item itself.

### Product / ProductIdentifier

Canonical product records shared across catalog items. Identifiers live in `ProductIdentifier` with a global unique constraint on `(identifier_type, value)` — one UPC maps to one Product.

### Enrichment statuses

| Status | Meaning |
|---|---|
| `PENDING` | Imported, not yet enriched |
| `MATCHED` | UPC lookup succeeded; linked to a `Product` |
| `NOT_FOUND` | No UPC on the item, or no lookup provider returned a match |
| `ERROR` | Unexpected failure during enrichment |

## Directory layout

```
backend/catalog/
├── fetchers/          # Supplier catalog API clients
│   ├── base.py
│   ├── direct_liquidation.py
│   └── registry.py
├── importers/         # Manifest file parsers
│   ├── base.py
│   ├── direct_liquidation.py
│   ├── liquidation_com.py
│   └── registry.py
├── lookup/            # Product data lookup by UPC
│   ├── base.py
│   ├── upcitemdb.py
│   ├── ebay.py
│   └── registry.py
├── services/          # Orchestration logic
│   ├── fetch_catalog.py
│   ├── download_manifest.py
│   └── enrich_product.py
├── management/commands/
│   ├── fetch_catalog.py
│   ├── download_manifest.py
│   ├── import_manifest.py
│   └── run_product_enrichment.py
├── manifest_storage.py
└── models.py
```

Downloaded manifests are stored at:

```
{MANIFEST_BASE_DIR}/{supplier_key}/{external_id}{extension}
```

Default: `/data/manifests` (override via `MANIFEST_BASE_DIR` env var). In Docker, `/data` is mounted from `backend/data/`.

## Extension points

### Adding a new supplier fetcher

1. Create a class in `fetchers/` extending `CatalogFetcher`
2. Implement `iter_listings()` — yield pages of normalized listing dicts
3. Register in `fetchers/registry.py`

Each listing dict must include at minimum: `supplier_key`, `external_id`, `title`.

### Adding a new manifest importer

1. Create a class in `importers/` extending `CatalogImporter`
2. Implement `parse(file)` — yield dicts with `RawCatalogItem` fields plus an `identifiers` list
3. Register in `importers/registry.py`

### Adding a new lookup provider

1. Create a class in `lookup/` extending `LookupProvider`
2. Implement `lookup_upc(upc)` — return a normalized result dict
3. Append an instance to `LOOKUP_PROVIDERS` in `lookup/registry.py`

Providers are tried in registry order; the first match wins.

## Key business rules

**Listing deactivation.** After each fetch, any `SupplierListing` for that supplier that was active but not seen in the response is marked `is_active=False`. Listings are never deleted — history and linked import batches are preserved.

**Manifest download skip.** If the on-disk file hash matches the stored `manifest_hash`, the download is skipped unless `--force` is passed.

**UPC deduplication.** Products are matched and merged by UPC identifier, not by title. If a UPC already exists, the existing `Product` is updated.

**Manufacturer fallback.** During enrichment, `Product.manufacturer` prefers the value from the supplier manifest; if absent, it falls back to the lookup provider's brand.

**MPN source.** MPNs on `ProductIdentifier` come from the manifest import, not from the lookup API.

**Liquidation.com quirk.** The CSV column is named `UPC` but actually contains LPN values. These are stored as `IdentifierType.LPN`.

**Direct Liquidation UPCs.** Excel may store UPCs as floats; the importer normalizes them to strings.

## Supported suppliers

| Supplier key | Fetcher | Importer | Notes |
|---|---|---|---|
| `direct_liquidation` | Yes | Yes (Excel) | Primary supplier; full pipeline support |
| `liquidation_com` | No | Yes (CSV) | Import only; manifests must be obtained separately |

## Lookup providers

| Provider | Status | Notes |
|---|---|---|
| UPCItemDB | Active | Trial API; batches of 2 UPCs per request |
| eBay | Active (Catalog + Browse) | Catalog API when `EBAY_USER_ACCESS_TOKEN` is set; Browse API fallback |

eBay requires `EBAY_APP_ID` and `EBAY_CERT_ID` for Browse API, or `EBAY_USER_ACCESS_TOKEN` for Catalog API (Browse is used as fallback when both are set). Set `EBAY_ENV=production` for live data (defaults to `sandbox`). See [eBay compliance guide](../ebay/compliance.md) for usage rules and policy links.
