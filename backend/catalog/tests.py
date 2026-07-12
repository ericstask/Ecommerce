from io import StringIO
import shutil
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests
from decimal import Decimal
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from catalog.fetchers.direct_liquidation import DirectLiquidationCatalogFetcher
from catalog.importers.direct_liquidation import DirectLiquidationImporter
from catalog.importers.liquidation_com import LiquidationComImporter
from catalog.importers.utils import clean_value
from catalog.lookup.upcitemdb import UPCItemDBProvider
from catalog.models import (
    CatalogBatch,
    CatalogItemIdentifier,
    EnrichmentStatus,
    IdentifierType,
    Product,
    ProductIdentifier,
    RawCatalogItem,
    SupplierListing,
)
from catalog.manifest_storage import (
    extension_from_url,
    manifest_path_for_listing,
)
from catalog.services.download_manifest import ManifestDownloadService
from catalog.services.enrich_product import ProductEnrichmentService
from catalog.services.fetch_catalog import CatalogFetchService

MANIFEST_DIR = Path(__file__).resolve().parent.parent / "data" / "manifests"


def identifier_value(item, identifier_type):
    for identifier in item["identifiers"]:
        if identifier["type"] == identifier_type:
            return identifier["value"]
    return None


class CleanValueTests(SimpleTestCase):

    def test_nan_returns_none(self):
        self.assertIsNone(clean_value(float("nan")))

    def test_empty_string_returns_none(self):
        self.assertIsNone(clean_value(""))

    def test_whitespace_string_returns_none(self):
        self.assertIsNone(clean_value("  "))

    def test_normal_values_pass_through(self):
        self.assertEqual(clean_value("Wyze"), "Wyze")
        self.assertEqual(clean_value(12), 12)
        self.assertEqual(clean_value(16.98), 16.98)


class LiquidationComImporterTests(SimpleTestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manifest = MANIFEST_DIR / "liquidation_com" / "m21305503.csv"
        cls.items = list(LiquidationComImporter().parse(cls.manifest))

    def test_yields_twenty_items_from_sample_manifest(self):
        self.assertEqual(len(self.items), 20)

    def test_skips_summary_row_without_lpn(self):
        lpns = [
            identifier_value(item, IdentifierType.LPN)
            for item in self.items
        ]
        self.assertNotIn(" ", lpns)
        self.assertNotIn(None, lpns)

    def test_maps_lpn_and_description_fields(self):
        first_item = self.items[0]

        self.assertEqual(identifier_value(first_item, IdentifierType.LPN), "LPNNA6Z516NMB")
        self.assertEqual(
            first_item["raw_title"],
            "Bio Bidet BB2000 Bliss Electric Bidet Toilet Seat, Warm Water with Air Dryer, "
            "Heated Seat with Sensor and Slow Close Lid, Night Light, Remote Control, "
            "Elongated, White",
        )

    def test_items_have_no_upc_identifiers(self):
        for item in self.items:
            self.assertIsNone(identifier_value(item, IdentifierType.UPC))
            self.assertEqual(len(item["identifiers"]), 1)
            self.assertEqual(item["identifiers"][0]["type"], IdentifierType.LPN)


class DirectLiquidationImporterTests(SimpleTestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manifest = MANIFEST_DIR / "direct_liquidation" / "direct_liquidation_0001.xlsx"
        cls.items = list(DirectLiquidationImporter().parse(cls.manifest))

    def test_yields_twelve_items_from_sample_manifest(self):
        self.assertEqual(len(self.items), 12)

    def test_converts_numeric_upc_to_string_identifier(self):
        first_item = self.items[0]

        self.assertEqual(identifier_value(first_item, IdentifierType.UPC), "810083474748")

    def test_maps_model_and_manufacturer_fields(self):
        first_item = self.items[0]

        self.assertEqual(identifier_value(first_item, IdentifierType.MPN), "WYZELS2")
        self.assertEqual(first_item["manufacturer"], "Wyze")
        self.assertEqual(
            first_item["raw_title"],
            "Wyze Lamp Socket v2 Power Adapter for Wyze Cam v3, v3 Pro, v4, OG, Pan v3, "
            "Motion-Activated, Dusk-to-Dawn, Outdoor Light Fixture",
        )

    def test_preserves_full_row_in_raw_data(self):
        first_item = self.items[0]
        raw_data = first_item["raw_data"]

        self.assertEqual(raw_data["Manufacturer"], "Wyze")
        self.assertEqual(raw_data["Model"], "WYZELS2")
        self.assertEqual(raw_data["UPC"], 810083474748)
        self.assertEqual(raw_data["Quantity"], 1)
        self.assertEqual(raw_data["RetailPrice"], 16.98)
        self.assertIn("Category", raw_data)
        self.assertIn("Condition", raw_data)


class UPCItemDBProviderTests(SimpleTestCase):

    def setUp(self):
        self.provider = UPCItemDBProvider()

    def _mock_response(self, status_code=200, json_data=None, headers=None):
        response = MagicMock()
        response.status_code = status_code
        response.headers = headers or {
            "X-RateLimit-Limit": "100",
            "X-RateLimit-Remaining": "99",
            "X-RateLimit-Reset": "1234567890",
        }
        response.json.return_value = json_data or {}

        if status_code >= 400 and status_code != 404:
            response.raise_for_status.side_effect = requests.HTTPError("HTTP error")
        else:
            response.raise_for_status.side_effect = None

        return response

    @patch("catalog.lookup.upcitemdb.requests.get")
    def test_success_parses_items_into_product_dicts(self, mock_get):
        mock_get.return_value = self._mock_response(
            json_data={
                "items": [
                    {
                        "upc": "810083471860",
                        "title": "Wyze Cam OG",
                        "brand": "Wyze",
                        "model": "WYZECGS_CA",
                        "category": "Electronics",
                        "description": "Security camera",
                        "images": ["https://example.com/image.jpg"],
                    }
                ],
            },
        )

        result = self.provider.lookup_upc("810083471860")

        self.assertTrue(result["success"])
        self.assertEqual(result["provider"], "upcitemdb")
        self.assertEqual(len(result["products"]), 1)
        self.assertEqual(result["products"][0], {
            "upc_code": "810083471860",
            "title": "Wyze Cam OG",
            "brand": "Wyze",
            "model": "WYZECGS_CA",
            "category": "Electronics",
            "description": "Security camera",
            "images": ["https://example.com/image.jpg"],
        })
        self.assertEqual(result["rate_limit"]["remaining"], "99")
        mock_get.assert_called_once_with(
            UPCItemDBProvider.BASE_URL,
            params={"upc": "810083471860"},
            headers={
                "Accept": "application/json",
                "Accept-Encoding": "gzip,deflate",
            },
            timeout=10,
        )

    @patch("catalog.lookup.upcitemdb.requests.get")
    def test_not_found_returns_failure(self, mock_get):
        mock_get.return_value = self._mock_response(status_code=404)

        result = self.provider.lookup_upc("000000000000")

        self.assertFalse(result["success"])
        self.assertEqual(result["provider"], "upcitemdb")
        self.assertEqual(result["products"], [])

        batch_result = self.provider._lookup_batch(["000000000000"])
        self.assertEqual(batch_result["reason"], "NOT_FOUND")

    @patch("catalog.lookup.upcitemdb.requests.get")
    def test_request_exception_returns_request_failed(self, mock_get):
        mock_get.side_effect = requests.RequestException("connection timeout")

        result = self.provider.lookup_upc("810083471860")

        self.assertFalse(result["success"])
        self.assertEqual(result["provider"], "upcitemdb")
        self.assertEqual(result["products"], [])

        batch_result = self.provider._lookup_batch(["810083471860"])
        self.assertEqual(batch_result["reason"], "REQUEST_FAILED")
        self.assertEqual(batch_result["message"], "connection timeout")

    @patch("catalog.lookup.upcitemdb.requests.get")
    def test_batches_three_upcs_into_two_api_calls(self, mock_get):
        mock_get.side_effect = [
            self._mock_response(
                json_data={
                    "items": [
                        {"upc": "111", "title": "Product A"},
                        {"upc": "222", "title": "Product B"},
                    ],
                },
            ),
            self._mock_response(
                json_data={
                    "items": [
                        {"upc": "333", "title": "Product C"},
                    ],
                },
            ),
        ]

        result = self.provider.lookup_upcs(["111", "222", "333"])

        self.assertEqual(mock_get.call_count, 2)
        self.assertEqual(
            mock_get.call_args_list[0].kwargs["params"]["upc"],
            "111,222",
        )
        self.assertEqual(
            mock_get.call_args_list[1].kwargs["params"]["upc"],
            "333",
        )
        self.assertTrue(result["success"])
        self.assertEqual(len(result["products"]), 3)
        self.assertEqual(result["products"][0]["upc_code"], "111")
        self.assertEqual(result["products"][2]["title"], "Product C")


class ProductEnrichmentServiceTests(TestCase):

    def setUp(self):
        self.batch = CatalogBatch.objects.create(
            source_distributor="Test Supplier",
            source_file="test.csv",
        )
        self.item = RawCatalogItem.objects.create(
            catalog_batch=self.batch,
            raw_title="Fallback Title",
            manufacturer="Test Manufacturer",
        )
        CatalogItemIdentifier.objects.create(
            catalog_item=self.item,
            identifier_type=IdentifierType.UPC,
            value="012345678905",
        )
        CatalogItemIdentifier.objects.create(
            catalog_item=self.item,
            identifier_type=IdentifierType.MPN,
            value="TEST-MPN",
        )
        self.service = ProductEnrichmentService()

    def test_enrich_item_creates_product_and_links_item(self):
        lookup_result = {
            "success": True,
            "provider": "upcitemdb",
            "products": [
                {
                    "upc_code": "012345678905",
                    "title": "Lookup Title",
                    "brand": "Test Brand",
                    "model": "Test Model",
                    "category": "Electronics",
                }
            ],
        }

        with patch.object(self.service, "lookup_by_upc", return_value=lookup_result):
            result = self.service.enrich_item(self.item)

        result.refresh_from_db()
        product = Product.objects.get(identifiers__value="012345678905")

        self.assertEqual(result.enrichment_status, EnrichmentStatus.MATCHED)
        self.assertEqual(result.product, product)
        self.assertEqual(product.title, "Lookup Title")
        self.assertEqual(product.brand, "Test Brand")
        self.assertEqual(product.model, "Test Model")
        self.assertEqual(product.category, "Electronics")
        self.assertEqual(product.manufacturer, "Test Manufacturer")
        self.assertEqual(
            product.get_identifier_value(IdentifierType.MPN),
            "TEST-MPN",
        )
        self.assertEqual(
            product.get_identifier_value(IdentifierType.UPC),
            "012345678905",
        )
        self.assertIsNotNone(result.last_enrichment_attempt)

    def test_enrich_item_marks_not_found_without_upc(self):
        self.item.identifiers.filter(identifier_type=IdentifierType.UPC).delete()

        result = self.service.enrich_item(self.item)

        result.refresh_from_db()
        self.assertEqual(result.enrichment_status, EnrichmentStatus.NOT_FOUND)
        self.assertIsNone(result.product)
        self.assertEqual(Product.objects.count(), 0)

    def test_enrich_item_marks_not_found_when_lookup_returns_nothing(self):
        with patch.object(
            self.service,
            "lookup_by_upc",
            return_value={"success": False, "provider": None, "products": []},
        ):
            result = self.service.enrich_item(self.item)

        result.refresh_from_db()
        self.assertEqual(result.enrichment_status, EnrichmentStatus.NOT_FOUND)
        self.assertIsNone(result.product)
        self.assertEqual(Product.objects.count(), 0)

    def test_enrich_item_updates_existing_product_by_upc(self):
        existing = Product.objects.create(
            title="Old Title",
            brand="Old Brand",
        )
        ProductIdentifier.objects.create(
            product=existing,
            identifier_type=IdentifierType.UPC,
            value="012345678905",
            source="manual",
        )
        lookup_result = {
            "success": True,
            "provider": "upcitemdb",
            "products": [
                {
                    "upc_code": "012345678905",
                    "title": "Updated Title",
                    "brand": "Updated Brand",
                    "model": "Updated Model",
                    "category": "Tools",
                }
            ],
        }

        with patch.object(self.service, "lookup_by_upc", return_value=lookup_result):
            result = self.service.enrich_item(self.item)

        result.refresh_from_db()
        existing.refresh_from_db()

        self.assertEqual(Product.objects.count(), 1)
        self.assertEqual(result.product, existing)
        self.assertEqual(existing.title, "Updated Title")
        self.assertEqual(existing.brand, "Updated Brand")
        self.assertEqual(existing.model, "Updated Model")
        self.assertEqual(existing.category, "Tools")

    def test_lookup_by_upc_returns_first_provider_with_success(self):
        first_provider = MagicMock()
        first_provider.lookup_upc.return_value = {
            "success": True,
            "provider": "first",
            "products": [{"upc_code": "012345678905", "title": "First Match"}],
        }
        second_provider = MagicMock()

        with patch(
            "catalog.services.enrich_product.LOOKUP_PROVIDERS",
            [first_provider, second_provider],
        ):
            result = self.service.lookup_by_upc("012345678905")

        self.assertTrue(result["success"])
        self.assertEqual(result["provider"], "first")
        first_provider.lookup_upc.assert_called_once_with("012345678905")
        second_provider.lookup_upc.assert_not_called()

    def test_lookup_by_upc_skips_failed_providers(self):
        failing_provider = MagicMock()
        failing_provider.lookup_upc.return_value = {
            "success": False,
            "provider": "failing",
            "products": [],
        }
        successful_provider = MagicMock()
        successful_provider.lookup_upc.return_value = {
            "success": True,
            "provider": "backup",
            "products": [{"upc_code": "012345678905", "title": "Backup Match"}],
        }

        with patch(
            "catalog.services.enrich_product.LOOKUP_PROVIDERS",
            [failing_provider, successful_provider],
        ):
            result = self.service.lookup_by_upc("012345678905")

        self.assertTrue(result["success"])
        self.assertEqual(result["provider"], "backup")
        failing_provider.lookup_upc.assert_called_once_with("012345678905")
        successful_provider.lookup_upc.assert_called_once_with("012345678905")

    def test_enrich_item_uses_raw_title_when_lookup_has_no_title(self):
        lookup_result = {
            "success": True,
            "provider": "upcitemdb",
            "products": [
                {
                    "upc_code": "012345678905",
                    "brand": "Test Brand",
                }
            ],
        }

        with patch.object(self.service, "lookup_by_upc", return_value=lookup_result):
            result = self.service.enrich_item(self.item)

        result.refresh_from_db()
        product = result.product

        self.assertEqual(result.enrichment_status, EnrichmentStatus.MATCHED)
        self.assertEqual(product.title, "Fallback Title")

    def test_enrich_item_sets_manufacturer_from_brand_when_raw_item_has_no_manufacturer(
        self,
    ):
        self.item.manufacturer = None
        self.item.save(update_fields=["manufacturer"])

        lookup_result = {
            "success": True,
            "provider": "upcitemdb",
            "products": [
                {
                    "upc_code": "012345678905",
                    "title": "Lookup Title",
                    "brand": "Lookup Brand",
                }
            ],
        }

        with patch.object(self.service, "lookup_by_upc", return_value=lookup_result):
            result = self.service.enrich_item(self.item)

        result.refresh_from_db()
        self.assertEqual(result.product.manufacturer, "Lookup Brand")

    def test_enrich_item_sets_error_when_upsert_product_raises(self):
        lookup_result = {
            "success": True,
            "provider": "upcitemdb",
            "products": [
                {
                    "upc_code": "012345678905",
                    "title": "Lookup Title",
                }
            ],
        }

        with patch.object(self.service, "lookup_by_upc", return_value=lookup_result):
            with patch.object(
                self.service,
                "_upsert_product",
                side_effect=ValueError("bad product data"),
            ):
                with self.assertLogs(
                    "catalog.services.enrich_product",
                    level="ERROR",
                ) as logs:
                    result = self.service.enrich_item(self.item)

        result.refresh_from_db()
        self.assertEqual(result.enrichment_status, EnrichmentStatus.ERROR)
        self.assertIsNone(result.product)
        self.assertTrue(
            any("Enrichment failed" in message for message in logs.output),
        )

    def test_enrich_item_marks_error_and_logs_on_exception(self):
        with patch.object(
            self.service,
            "lookup_by_upc",
            side_effect=RuntimeError("lookup failed"),
        ):
            with self.assertLogs("catalog.services.enrich_product", level="ERROR") as logs:
                result = self.service.enrich_item(self.item)

        result.refresh_from_db()
        self.assertEqual(result.enrichment_status, EnrichmentStatus.ERROR)
        self.assertIsNone(result.product)
        self.assertTrue(
            any("Enrichment failed" in message for message in logs.output),
        )

    def test_enrich_items_returns_summary_counts(self):
        missing_upc_item = RawCatalogItem.objects.create(
            catalog_batch=self.batch,
            raw_title="No UPC Item",
        )
        lookup_result = {
            "success": True,
            "provider": "upcitemdb",
            "products": [
                {
                    "upc_code": "012345678905",
                    "title": "Lookup Title",
                }
            ],
        }

        with patch.object(self.service, "lookup_by_upc", return_value=lookup_result):
            results = self.service.enrich_items([self.item, missing_upc_item])

        self.assertEqual(results["matched"], 1)
        self.assertEqual(results["not_found"], 1)
        self.assertEqual(results["error"], 0)


class CommandIntegrationTests(TestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.direct_liquidation_manifest = (
            MANIFEST_DIR / "direct_liquidation" / "direct_liquidation_0001.xlsx"
        )

    def test_import_manifest_direct_liquidation_creates_batch_and_items(self):
        call_command(
            "import_manifest",
            "direct_liquidation",
            str(self.direct_liquidation_manifest),
        )

        batch = CatalogBatch.objects.latest("id")
        items = batch.items.all()

        self.assertEqual(batch.source_distributor, "Direct Liquidation")
        self.assertEqual(items.count(), 12)
        self.assertTrue(batch.file_hash)
        self.assertTrue(
            all(item.enrichment_status == EnrichmentStatus.PENDING for item in items),
        )

    def test_import_manifest_unknown_supplier_raises_command_error(self):
        with self.assertRaises(CommandError):
            call_command(
                "import_manifest",
                "unknown_supplier",
                str(self.direct_liquidation_manifest),
            )

    @patch.object(ProductEnrichmentService, "lookup_by_upc")
    def test_run_product_enrichment_limit_processes_only_requested_items(
        self,
        mock_lookup,
    ):
        mock_lookup.return_value = {
            "success": False,
            "provider": None,
            "products": [],
        }

        call_command(
            "import_manifest",
            "direct_liquidation",
            str(self.direct_liquidation_manifest),
        )
        batch = CatalogBatch.objects.latest("id")

        out = StringIO()
        call_command(
            "run_product_enrichment",
            "--batch-id",
            str(batch.id),
            "--limit",
            "2",
            stdout=out,
        )

        output = out.getvalue()
        self.assertIn("Items processed: 2", output)
        self.assertIn("Not found: 2", output)
        self.assertEqual(
            batch.items.exclude(enrichment_status=EnrichmentStatus.PENDING).count(),
            2,
        )
        self.assertEqual(
            batch.items.filter(enrichment_status=EnrichmentStatus.PENDING).count(),
            10,
        )

    def test_run_product_enrichment_with_no_pending_items_prints_warning(self):
        batch = CatalogBatch.objects.create(
            source_distributor="Test Supplier",
            source_file="test.csv",
        )
        RawCatalogItem.objects.create(
            catalog_batch=batch,
            raw_title="Already enriched",
            enrichment_status=EnrichmentStatus.MATCHED,
        )

        out = StringIO()
        call_command(
            "run_product_enrichment",
            "--batch-id",
            str(batch.id),
            stdout=out,
        )

        self.assertIn("No items to enrich.", out.getvalue())


SAMPLE_DL_CATALOG_RESPONSE = {
    "hits": {
        "hits": [
            {
                "_source": {
                    "sku": "888618",
                    "name": "1 Pallet - 3 Pcs – Grills - Untested Customer Returns - Walmart",
                    "price": {"US": 86.32},
                    "msrp": {"US": 368},
                    "units": 3,
                    "condition": "Untested Customer Returns",
                    "manifest": "/catalog/manifest/888618/manifest.xlsx",
                    "slug": "888618-1-pallet-3-pcs-grills-untested-customer-returns-walmart",
                    "path": {
                        "US": "https://www.directliquidation.com/p/888618-1-pallet-3-pcs-grills-untested-customer-returns-walmart/888618",
                    },
                    "packages_count": 1,
                    "packages_type": "Pallet",
                    "category": [
                        {"name": "Electronics", "position": 0},
                        {"name": "Security & Surveillance", "position": 1},
                    ],
                    "brands_collection": [{"name": "Walmart"}],
                },
            }
        ],
    },
}


class DirectLiquidationCatalogFetcherTests(SimpleTestCase):

    def test_normalize_listing_maps_api_fields(self):
        fetcher = DirectLiquidationCatalogFetcher()
        source = SAMPLE_DL_CATALOG_RESPONSE["hits"]["hits"][0]["_source"]

        listing = fetcher._normalize_listing(source)

        self.assertEqual(listing["supplier_key"], "direct_liquidation")
        self.assertEqual(listing["external_id"], "888618")
        self.assertEqual(listing["asking_price"], 86.32)
        self.assertEqual(listing["msrp"], 368)
        self.assertEqual(listing["units"], 3)
        self.assertEqual(listing["condition"], "Untested Customer Returns")
        self.assertEqual(listing["vendor"], "Walmart")
        self.assertEqual(
            listing["manifest_url"],
            "https://www.directliquidation.com/media/catalog/manifest/888618/manifest.xlsx",
        )
        self.assertEqual(listing["category"], "Security & Surveillance")

    @patch("catalog.fetchers.direct_liquidation.requests.post")
    def test_iter_listings_pages_until_short_page(self, mock_post):
        mock_post.side_effect = [
            MagicMock(
                raise_for_status=MagicMock(),
                json=MagicMock(return_value=SAMPLE_DL_CATALOG_RESPONSE),
            ),
            MagicMock(
                raise_for_status=MagicMock(),
                json=MagicMock(return_value={"hits": {"hits": []}}),
            ),
        ]

        pages = list(
            DirectLiquidationCatalogFetcher().iter_listings(page_size=1, max_pages=5),
        )

        self.assertEqual(len(pages), 1)
        self.assertEqual(len(pages[0]), 1)
        self.assertEqual(mock_post.call_count, 2)


class CatalogFetchServiceTests(TestCase):

    def setUp(self):
        self.service = CatalogFetchService()
        self.sample_listing = DirectLiquidationCatalogFetcher()._normalize_listing(
            SAMPLE_DL_CATALOG_RESPONSE["hits"]["hits"][0]["_source"],
        )

    def test_upsert_listing_creates_supplier_listing(self):
        created = self.service._upsert_listing(
            self.sample_listing,
            timezone.now(),
        )

        self.assertTrue(created)
        listing = SupplierListing.objects.get(external_id="888618")
        self.assertEqual(listing.supplier_key, "direct_liquidation")
        self.assertEqual(listing.asking_price, Decimal("86.32"))
        self.assertTrue(listing.is_active)

    def test_fetch_supplier_updates_existing_and_deactivates_missing(self):
        existing = SupplierListing.objects.create(
            supplier_key="direct_liquidation",
            external_id="999999",
            title="Old listing",
            last_fetched_at=timezone.now(),
            is_active=True,
        )

        with patch.object(
            DirectLiquidationCatalogFetcher,
            "iter_listings",
            return_value=iter([[self.sample_listing]]),
        ):
            results = self.service.fetch_supplier("direct_liquidation")

        existing.refresh_from_db()
        self.assertFalse(existing.is_active)
        self.assertEqual(results["created"], 1)
        self.assertEqual(results["updated"], 0)
        self.assertEqual(results["deactivated"], 1)
        self.assertTrue(
            SupplierListing.objects.filter(
                external_id="888618",
                is_active=True,
            ).exists(),
        )


class FetchCatalogCommandTests(TestCase):

    @patch.object(CatalogFetchService, "fetch_supplier")
    def test_fetch_catalog_command_prints_summary(self, mock_fetch):
        mock_fetch.return_value = {
            "created": 2,
            "updated": 3,
            "total": 5,
            "deactivated": 1,
        }

        out = StringIO()
        call_command("fetch_catalog", "direct_liquidation", "--max-pages", "1", stdout=out)
        output = out.getvalue()

        self.assertIn("Listings fetched: 5", output)
        self.assertIn("Created: 2", output)
        self.assertIn("Updated: 3", output)
        self.assertIn("Deactivated: 1", output)
        mock_fetch.assert_called_once_with(
            "direct_liquidation",
            page_size=40,
            max_pages=1,
        )


class ManifestStorageTests(SimpleTestCase):

    def test_extension_from_url_uses_path_suffix(self):
        self.assertEqual(
            extension_from_url(
                "https://example.com/media/catalog/manifest/888618/manifest.xlsx",
            ),
            ".xlsx",
        )

    def test_extension_from_url_defaults_to_xlsx(self):
        self.assertEqual(extension_from_url("https://example.com/manifest/123"), ".xlsx")

    def test_manifest_path_for_listing_uses_supplier_and_external_id(self):
        listing = SupplierListing(
            supplier_key="direct_liquidation",
            external_id="888618",
            manifest_url="https://example.com/manifest/888618/manifest.xlsx",
            title="Test",
            last_fetched_at=timezone.now(),
        )

        path = manifest_path_for_listing(listing, base_dir=MANIFEST_DIR)

        self.assertEqual(
            path,
            MANIFEST_DIR / "direct_liquidation" / "888618.xlsx",
        )


class ManifestDownloadServiceTests(TestCase):

    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())
        self.service = ManifestDownloadService(base_dir=self.temp_dir)
        self.listing = SupplierListing.objects.create(
            supplier_key="direct_liquidation",
            external_id="888618",
            title="Test listing",
            manifest_url=(
                "https://www.directliquidation.com/media/catalog/"
                "manifest/888618/manifest.xlsx"
            ),
            last_fetched_at=timezone.now(),
        )

    def tearDown(self):
        shutil.rmtree(self.temp_dir)

    @patch("catalog.services.download_manifest.requests.get")
    def test_download_listing_writes_file_and_updates_listing(self, mock_get):
        manifest_bytes = b"fake manifest content"
        mock_get.return_value = MagicMock(
            raise_for_status=MagicMock(),
            content=manifest_bytes,
        )

        outcome = self.service.download_listing(self.listing)

        self.assertEqual(outcome["status"], "downloaded")
        self.listing.refresh_from_db()
        self.assertTrue(Path(self.listing.local_manifest_path).exists())
        self.assertTrue(self.listing.manifest_hash)
        self.assertIsNotNone(self.listing.last_downloaded_at)
        mock_get.assert_called_once_with(self.listing.manifest_url, timeout=60)

    def test_download_listing_skips_unchanged_file(self):
        path = manifest_path_for_listing(self.listing, base_dir=self.temp_dir)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"unchanged manifest")

        from catalog.manifest_storage import calculate_file_hash

        self.listing.manifest_hash = calculate_file_hash(path)
        self.listing.local_manifest_path = str(path)
        self.listing.save()

        with patch("catalog.services.download_manifest.requests.get") as mock_get:
            outcome = self.service.download_listing(self.listing)

        self.assertEqual(outcome["status"], "skipped")
        mock_get.assert_not_called()

    def test_download_listing_without_manifest_url_returns_no_manifest_url(self):
        self.listing.manifest_url = ""
        self.listing.save()

        outcome = self.service.download_listing(self.listing)

        self.assertEqual(outcome["status"], "no_manifest_url")

    @patch("catalog.services.download_manifest.requests.get")
    def test_download_supplier_counts_failures(self, mock_get):
        mock_get.side_effect = requests.RequestException("connection timeout")

        results = self.service.download_supplier("direct_liquidation")

        self.assertEqual(results["failed"], 1)
        self.assertEqual(results["total"], 1)


class DownloadManifestCommandTests(TestCase):

    @patch.object(ManifestDownloadService, "download_supplier")
    def test_download_manifest_command_prints_summary(self, mock_download):
        mock_download.return_value = {
            "downloaded": 2,
            "skipped": 1,
            "failed": 0,
            "no_manifest_url": 0,
            "total": 3,
            "downloads": [],
        }

        out = StringIO()
        call_command("download_manifest", "direct_liquidation", stdout=out)
        output = out.getvalue()

        self.assertIn("Listings processed: 3", output)
        self.assertIn("Downloaded: 2", output)
        self.assertIn("Skipped: 1", output)
        mock_download.assert_called_once_with(
            "direct_liquidation",
            listing_id=None,
            external_id=None,
            active_only=True,
            force=False,
        )

    @patch("catalog.management.commands.download_manifest.call_command")
    @patch.object(ManifestDownloadService, "download_supplier")
    def test_download_manifest_import_flag_chains_import(
        self,
        mock_download,
        mock_call_command,
    ):
        mock_download.return_value = {
            "downloaded": 1,
            "skipped": 0,
            "failed": 0,
            "no_manifest_url": 0,
            "total": 1,
            "downloads": [
                {
                    "listing_id": 5,
                    "external_id": "888618",
                    "supplier_key": "direct_liquidation",
                    "status": "downloaded",
                    "path": "/data/manifests/direct_liquidation/888618.xlsx",
                },
            ],
        }

        call_command("download_manifest", "direct_liquidation", "--import")

        mock_call_command.assert_called_once_with(
            "import_manifest",
            "direct_liquidation",
            "/data/manifests/direct_liquidation/888618.xlsx",
            listing_id=5,
        )
