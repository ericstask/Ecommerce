# Catalog Commands Reference

All commands are Django management commands. Run them from the `backend/` directory, or via Docker:

```bash
# Docker (recommended)
docker compose exec django python manage.py <command> [options]

# Local
cd backend && python manage.py <command> [options]
```

---

## fetch_catalog

Fetch active supplier listings from an external catalog API and upsert them into `SupplierListing`. Listings not seen in the response are deactivated.

```bash
python manage.py fetch_catalog <supplier> [--page-size N] [--max-pages N]
```

### Arguments

| Argument | Required | Default | Description |
|---|---|---|---|
| `supplier` | Yes | — | Supplier fetcher key (see table below) |
| `--page-size` | No | `40` | Listings per API page |
| `--max-pages` | No | unlimited | Cap on pages fetched (useful for testing) |

### Available suppliers

| Key | Name |
|---|---|
| `direct_liquidation` | Direct Liquidation |

### Output

Reports listings fetched, created, updated, and deactivated.

### Examples

```bash
# Fetch all Direct Liquidation listings
docker compose exec django python manage.py fetch_catalog direct_liquidation

# Fetch only the first page (40 listings) for a quick test
docker compose exec django python manage.py fetch_catalog direct_liquidation --max-pages 1
```

---

## download_manifest

Download manifest files for supplier listings to local disk. Optionally chain into `import_manifest`.

```bash
python manage.py download_manifest <supplier> [options]
```

### Arguments

| Argument | Required | Default | Description |
|---|---|---|---|
| `supplier` | Yes | — | Supplier key (see table below) |
| `--listing-id` | No | all | Download for a single `SupplierListing` by database ID |
| `--external-id` | No | all | Download for a single listing by supplier external ID |
| `--include-inactive` | No | `false` | Include deactivated listings |
| `--force` | No | `false` | Re-download even when local file hash is unchanged |
| `--import` | No | `false` | Import each downloaded manifest after download |

### Available suppliers

| Key | Name |
|---|---|
| `direct_liquidation` | Direct Liquidation |
| `liquidation_com` | Liquidation.com |

### Output

Reports listings processed, downloaded, skipped, failed, and missing manifest URLs. With `--import`, also reports how many manifests were imported.

### Manifest storage

Files are saved to `{MANIFEST_BASE_DIR}/{supplier_key}/{external_id}{extension}`. Default base dir is `/data/manifests` (set `MANIFEST_BASE_DIR` to override).

### Examples

```bash
# Download all active Direct Liquidation manifests
docker compose exec django python manage.py download_manifest direct_liquidation

# Download and import in one step
docker compose exec django python manage.py download_manifest direct_liquidation --import

# Download a single listing by external ID
docker compose exec django python manage.py download_manifest direct_liquidation --external-id 12345

# Force re-download even if file hasn't changed
docker compose exec django python manage.py download_manifest direct_liquidation --force
```

---

## import_manifest

Parse a manifest file and create a `CatalogBatch` with `RawCatalogItem` rows. Each item starts with `enrichment_status=PENDING`.

```bash
python manage.py import_manifest <supplier> <file> [--listing-id N]
```

### Arguments

| Argument | Required | Default | Description |
|---|---|---|---|
| `supplier` | Yes | — | Supplier importer key (see table below) |
| `file` | Yes | — | Path to the manifest file |
| `--listing-id` | No | none | `SupplierListing` ID to associate with this batch |

### Available suppliers

| Key | Name | Format |
|---|---|---|
| `direct_liquidation` | Direct Liquidation | Excel (`.xlsx`) |
| `liquidation_com` | Liquidation.com | CSV |

### Output

Reports batch ID, file hash, rows imported, and rows skipped.

### Examples

```bash
# Import a Direct Liquidation manifest
docker compose exec django python manage.py import_manifest direct_liquidation /data/manifests/direct_liquidation/12345.xlsx

# Import and link to a specific SupplierListing
docker compose exec django python manage.py import_manifest direct_liquidation /data/manifests/direct_liquidation/12345.xlsx --listing-id 42

# Import a Liquidation.com CSV
docker compose exec django python manage.py import_manifest liquidation_com /data/manifests/liquidation_com/m21305503.csv
```

---

## run_product_enrichment

Look up UPCs for catalog items and link or create `Product` records.

```bash
python manage.py run_product_enrichment [--batch-id N] [--limit N] [--status STATUS]
```

### Arguments

| Argument | Required | Default | Description |
|---|---|---|---|
| `--batch-id` | No | all batches | Only enrich items from this `CatalogBatch` |
| `--limit` | No | unlimited | Maximum number of items to process |
| `--status` | No | `PENDING` | Only process items with this enrichment status |

### Status choices

| Value | Description |
|---|---|
| `PENDING` | Not yet enriched (default) |
| `MATCHED` | Already matched (re-run if needed) |
| `NOT_FOUND` | No match found previously |
| `ERROR` | Failed previously |

### Output

Reports items processed, matched, not found, and errors.

### Examples

```bash
# Enrich all pending items
docker compose exec django python manage.py run_product_enrichment

# Enrich items from a specific import batch
docker compose exec django python manage.py run_product_enrichment --batch-id 5

# Process only the first 10 pending items
docker compose exec django python manage.py run_product_enrichment --limit 10

# Retry items that errored previously
docker compose exec django python manage.py run_product_enrichment --status ERROR
```

---

## Typical workflows

### Full pipeline (Direct Liquidation)

```bash
# 1. Discover active listings
docker compose exec django python manage.py fetch_catalog direct_liquidation

# 2. Download manifests and import in one step
docker compose exec django python manage.py download_manifest direct_liquidation --import

# 3. Enrich imported items
docker compose exec django python manage.py run_product_enrichment
```

### Import a manifest you already have

```bash
docker compose exec django python manage.py import_manifest direct_liquidation /path/to/manifest.xlsx
docker compose exec django python manage.py run_product_enrichment --batch-id <batch_id>
```

### Re-enrich after a lookup provider change

```bash
docker compose exec django python manage.py run_product_enrichment --status NOT_FOUND
```
