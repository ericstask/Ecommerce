from io import StringIO
import shutil
import tempfile
from datetime import datetime, timedelta, timezone as dt_timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests
from decimal import Decimal
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from catalog.fetchers.direct_liquidation import DirectLiquidationCatalogFetcher
from catalog.identifiers import normalize_upc
from catalog.importers.direct_liquidation import DirectLiquidationImporter
from catalog.importers.liquidation_com import LiquidationComImporter
from catalog.importers.utils import clean_value
from catalog.batch_listing import (
    link_supplier_listing_for_batch,
    resolve_supplier_listing_for_batch,
)
from catalog.batch_snapshots import batch_snapshot_status
from catalog.listing_summary import supplier_listing_summary
from catalog.lot_score_storage import latest_lot_score_result, persist_lot_score_result
from catalog.scoring.lot_metrics import compute_lot_metrics, manifest_line_retail_total
from catalog.lookup.ebay import EbayProvider
from catalog.lookup.upcitemdb import UPCItemDBProvider
from catalog.market.ebay_browse import EbayBrowseMarketProvider
from catalog.market.metrics import (
    auction_instability_penalty,
    casual_seller_opportunity,
    competition_concentration_index,
    competition_penalty,
    listing_age_stats,
    listing_origin_timestamp,
    listing_stagnation_penalty,
    listing_turnover_boost,
    listing_velocity_boost,
    listing_velocity_stats,
    legacy_inventory_penalty,
    fresh_to_legacy_ratio,
    title_length_stats,
    title_optimization_boost,
    title_optimization_bonus_points,
    listing_image_count,
    image_satiation_stats,
    visual_trust_gap_boost,
    visual_trust_bonus_points,
    listing_delivery_timestamps,
    delivery_lead_hours,
    shipping_window_stats,
    shipping_window_opportunity_boost,
    shipping_window_bonus_points,
    resolve_listing_quantity,
    listing_depth_stats,
    liquidation_saturation_penalty,
    listing_type_stability,
    power_seller_dominance_penalty,
    population_std_dev,
    price_cluster_mean,
    price_cluster_tightness,
    price_coefficient_of_variation,
    price_delta_percent,
    price_dispersion_penalty,
    return_category_risk_penalty,
    return_match_pressure,
    return_period_days,
    classify_return_terms,
    return_policy_percentages,
    shipping_competitive_edge,
    shipping_margin_pressure,
    watch_attention_boost,
    wholesale_pricing_cushion,
)
from catalog.models import (
    CatalogBatch,
    CatalogBatchLotScore,
    CatalogItemIdentifier,
    EnrichmentStatus,
    IdentifierType,
    Marketplace,
    Product,
    ProductIdentifier,
    ProductMarketSnapshot,
    RawCatalogItem,
    SupplierListing,
)
from catalog.services.market_snapshot import MarketSnapshotService
from catalog.manifest_storage import (
    extension_from_url,
    manifest_path_for_listing,
)
from catalog.services.download_manifest import ManifestDownloadService
from catalog.scoring.data_integrity import (
    assess_identifier_coverage,
    data_integrity_multiplier,
)
from catalog.scoring.item_score import (
    BASE_SCORE,
    MAX_OPPORTUNITY_POINTS,
    margin_points_from_cushion,
    opportunity_points,
    score_catalog_item,
)
from catalog.market.metrics import (
    demand_density_boost,
    fresh_market_boost,
    market_liquidity_boost,
    price_retention_boost,
    shipping_margin_pressure,
)
from catalog.services.lot_scoring import LotScoringService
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


class NormalizeUpcTests(SimpleTestCase):

    def test_restores_leading_zero_for_eleven_digit_excel_upc(self):
        self.assertEqual(normalize_upc(44376296513), "044376296513")
        self.assertEqual(normalize_upc("44376296513"), "044376296513")
        self.assertEqual(normalize_upc("012345678905"), "012345678905")
        self.assertEqual(normalize_upc("0813917020203"), "0813917020203")
        self.assertEqual(normalize_upc(810083474748), "810083474748")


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


class EbayProviderTests(SimpleTestCase):

    def setUp(self):
        self.provider = EbayProvider()
        self.env = {
            "EBAY_APP_ID": "test-app-id",
            "EBAY_CERT_ID": "test-cert-id",
            "EBAY_ENV": "sandbox",
        }

    def _mock_response(self, status_code=200, json_data=None):
        response = MagicMock()
        response.status_code = status_code
        response.json.return_value = json_data or {}

        if status_code >= 400 and status_code != 404:
            response.raise_for_status.side_effect = requests.HTTPError("HTTP error")
        else:
            response.raise_for_status.side_effect = None

        return response

    def _mock_token_response(self):
        return self._mock_response(
            json_data={
                "access_token": "test-access-token",
                "expires_in": 7200,
            },
        )

    @patch.dict("os.environ", {}, clear=True)
    def test_missing_credentials_returns_failure(self):
        result = self.provider.lookup_upc("810083471860")

        self.assertFalse(result["success"])
        self.assertEqual(result["provider"], "ebay")
        self.assertEqual(result["reason"], "MISSING_CREDENTIALS")
        self.assertEqual(result["products"], [])

    @patch("catalog.lookup.ebay.requests.get")
    @patch.dict(
        "os.environ",
        {
            "EBAY_USER_ACCESS_TOKEN": "test-user-token",
            "EBAY_ENV": "sandbox",
        },
    )
    def test_catalog_success_parses_product_summary(self, mock_get):
        mock_get.return_value = self._mock_response(
            json_data={
                "productSummaries": [
                    {
                        "title": "Nest 3rd Generation Learning Thermostat",
                        "brand": "Nest",
                        "upc": ["0813917020203"],
                        "mpn": ["T3017US"],
                        "description": "Smart thermostat",
                        "image": {"imageUrl": "https://example.com/nest.jpg"},
                        "additionalImages": [
                            {"imageUrl": "https://example.com/nest-2.jpg"},
                        ],
                        "aspects": [
                            {
                                "localizedName": "Model",
                                "localizedValues": [
                                    "Nest Learning Thermostat (3rd Generation)",
                                ],
                            },
                        ],
                    }
                ],
            },
        )

        result = self.provider.lookup_upc("0813917020203")

        self.assertTrue(result["success"])
        self.assertEqual(result["provider"], "ebay")
        self.assertEqual(result["products"][0], {
            "upc_code": "0813917020203",
            "title": "Nest 3rd Generation Learning Thermostat",
            "brand": "Nest",
            "model": "Nest Learning Thermostat (3rd Generation)",
            "category": None,
            "description": "Smart thermostat",
            "images": [
                "https://example.com/nest.jpg",
                "https://example.com/nest-2.jpg",
            ],
        })
        mock_get.assert_called_once_with(
            "https://api.sandbox.ebay.com/commerce/catalog/v1_beta/product_summary/search",
            params={"gtin": "0813917020203"},
            headers={
                "Authorization": "Bearer test-user-token",
                "Accept": "application/json",
            },
            timeout=10,
        )

    @patch("catalog.lookup.ebay.requests.get")
    @patch("catalog.lookup.ebay.requests.post")
    @patch.dict(
        "os.environ",
        {
            "EBAY_USER_ACCESS_TOKEN": "test-user-token",
            "EBAY_APP_ID": "test-app-id",
            "EBAY_CERT_ID": "test-cert-id",
            "EBAY_ENV": "sandbox",
        },
    )
    def test_catalog_not_found_falls_back_to_browse(self, mock_post, mock_get):
        mock_post.return_value = self._mock_token_response()
        mock_get.side_effect = [
            self._mock_response(json_data={"productSummaries": []}),
            self._mock_response(
                json_data={
                    "itemSummaries": [
                        {
                            "title": "Browse Listing",
                            "categories": [{"categoryName": "Electronics"}],
                        }
                    ],
                },
            ),
        ]

        result = self.provider.lookup_upc("810083471860")

        self.assertTrue(result["success"])
        self.assertEqual(result["products"][0]["title"], "Browse Listing")
        self.assertEqual(mock_get.call_count, 2)
        self.assertIn("catalog", mock_get.call_args_list[0].args[0])
        self.assertIn("browse", mock_get.call_args_list[1].args[0])

    @patch("catalog.lookup.ebay.requests.get")
    @patch("catalog.lookup.ebay.requests.post")
    @patch.dict(
        "os.environ",
        {
            "EBAY_APP_ID": "test-app-id",
            "EBAY_CERT_ID": "test-cert-id",
            "EBAY_ENV": "sandbox",
        },
        clear=True,
    )
    def test_success_parses_item_summary_into_product_dict(self, mock_post, mock_get):
        mock_post.return_value = self._mock_token_response()
        mock_get.return_value = self._mock_response(
            json_data={
                "total": 1,
                "itemSummaries": [
                    {
                        "title": "Wyze Cam OG",
                        "shortDescription": "Security camera",
                        "image": {"imageUrl": "https://example.com/image.jpg"},
                        "categories": [
                            {"categoryId": "1", "categoryName": "Electronics"},
                            {"categoryId": "2", "categoryName": "Cameras"},
                        ],
                    }
                ],
            },
        )

        result = self.provider.lookup_upc("810083471860")

        self.assertTrue(result["success"])
        self.assertEqual(result["provider"], "ebay")
        self.assertEqual(len(result["products"]), 1)
        self.assertEqual(result["products"][0], {
            "upc_code": "810083471860",
            "title": "Wyze Cam OG",
            "brand": None,
            "model": None,
            "category": "Cameras",
            "description": "Security camera",
            "images": ["https://example.com/image.jpg"],
        })

        mock_post.assert_called_once()
        mock_get.assert_called_once_with(
            "https://api.sandbox.ebay.com/buy/browse/v1/item_summary/search",
            params={"gtin": "810083471860", "limit": 1},
            headers={
                "Authorization": "Bearer test-access-token",
                "X-EBAY-C-MARKETPLACE-ID": "EBAY_US",
                "Accept": "application/json",
            },
            timeout=10,
        )

    @patch("catalog.lookup.ebay.requests.get")
    @patch("catalog.lookup.ebay.requests.post")
    @patch.dict(
        "os.environ",
        {
            "EBAY_APP_ID": "test-app-id",
            "EBAY_CERT_ID": "test-cert-id",
            "EBAY_ENV": "sandbox",
        },
        clear=True,
    )
    def test_empty_results_returns_not_found(self, mock_post, mock_get):
        mock_post.return_value = self._mock_token_response()
        mock_get.return_value = self._mock_response(json_data={"total": 0, "itemSummaries": []})

        result = self.provider.lookup_upc("000000000000")

        self.assertFalse(result["success"])
        self.assertEqual(result["provider"], "ebay")
        self.assertEqual(result["reason"], "NOT_FOUND")
        self.assertEqual(result["products"], [])

    @patch("catalog.lookup.ebay.requests.get")
    @patch("catalog.lookup.ebay.requests.post")
    @patch.dict(
        "os.environ",
        {
            "EBAY_APP_ID": "test-app-id",
            "EBAY_CERT_ID": "test-cert-id",
            "EBAY_ENV": "sandbox",
        },
        clear=True,
    )
    def test_request_exception_returns_request_failed(self, mock_post, mock_get):
        mock_post.return_value = self._mock_token_response()
        mock_get.side_effect = requests.RequestException("connection timeout")

        result = self.provider.lookup_upc("810083471860")

        self.assertFalse(result["success"])
        self.assertEqual(result["provider"], "ebay")
        self.assertEqual(result["reason"], "REQUEST_FAILED")
        self.assertEqual(result["products"], [])

    @patch("catalog.lookup.ebay.requests.get")
    @patch("catalog.lookup.ebay.requests.post")
    @patch.dict(
        "os.environ",
        {
            "EBAY_APP_ID": "test-app-id",
            "EBAY_CERT_ID": "test-cert-id",
            "EBAY_ENV": "sandbox",
        },
        clear=True,
    )
    def test_reuses_cached_access_token(self, mock_post, mock_get):
        mock_post.return_value = self._mock_token_response()
        mock_get.return_value = self._mock_response(
            json_data={
                "itemSummaries": [{"title": "Product", "categories": []}],
            },
        )

        self.provider.lookup_upc("111")
        self.provider.lookup_upc("222")

        mock_post.assert_called_once()
        self.assertEqual(mock_get.call_count, 2)


class MarketMetricsTests(SimpleTestCase):

    def test_competition_concentration_index(self):
        self.assertEqual(competition_concentration_index(50, 2), Decimal("25.0000"))
        self.assertEqual(competition_concentration_index(50, 50), Decimal("1.0000"))
        self.assertIsNone(competition_concentration_index(0, 0))

    def test_competition_penalty(self):
        self.assertEqual(competition_penalty(Decimal("1")), Decimal("1.0000"))
        self.assertEqual(competition_penalty(Decimal("10")), Decimal("0"))
        self.assertEqual(competition_penalty(Decimal("25")), Decimal("0"))
        self.assertEqual(competition_penalty(None), None)

    def test_price_delta_percent(self):
        self.assertEqual(
            price_delta_percent(Decimal("100"), Decimal("30")),
            Decimal("70.00"),
        )
        self.assertEqual(
            price_delta_percent(Decimal("100"), Decimal("10")),
            Decimal("90.00"),
        )
        self.assertIsNone(price_delta_percent(None, Decimal("10")))
        self.assertIsNone(price_delta_percent(Decimal("0"), Decimal("10")))

    def test_wholesale_pricing_cushion(self):
        wholesale_delta, ebay_delta, cushion = wholesale_pricing_cushion(
            Decimal("100"),
            Decimal("10"),
            Decimal("30"),
        )
        self.assertEqual(wholesale_delta, Decimal("90.00"))
        self.assertEqual(ebay_delta, Decimal("70.00"))
        self.assertEqual(cushion, Decimal("20.00"))

    def test_watch_attention_boost(self):
        self.assertEqual(watch_attention_boost(25), Decimal("1.0000"))
        self.assertEqual(watch_attention_boost(50), Decimal("1.0000"))
        self.assertEqual(watch_attention_boost(12), Decimal("0.4800"))
        self.assertEqual(watch_attention_boost(0), Decimal("0"))
        self.assertIsNone(watch_attention_boost(None))

    def test_shipping_competitive_edge(self):
        self.assertEqual(shipping_competitive_edge(Decimal("80")), Decimal("0.8000"))
        self.assertEqual(shipping_competitive_edge(Decimal("0")), Decimal("0"))
        self.assertIsNone(shipping_competitive_edge(None))

    def test_shipping_margin_pressure(self):
        self.assertEqual(
            shipping_margin_pressure(Decimal("15"), Decimal("100")),
            Decimal("1.0000"),
        )
        self.assertEqual(
            shipping_margin_pressure(Decimal("5"), Decimal("100")),
            Decimal("0.5000"),
        )
        self.assertIsNone(shipping_margin_pressure(None, Decimal("60")))
        self.assertEqual(shipping_margin_pressure(Decimal("15"), Decimal("0")), Decimal("0"))

    def test_listing_type_stability(self):
        self.assertEqual(listing_type_stability(Decimal("90")), Decimal("0.9000"))
        self.assertEqual(listing_type_stability(Decimal("0")), Decimal("0"))
        self.assertIsNone(listing_type_stability(None))

    def test_auction_instability_penalty(self):
        self.assertEqual(auction_instability_penalty(Decimal("50")), Decimal("1.0000"))
        self.assertEqual(auction_instability_penalty(Decimal("25")), Decimal("0.5000"))
        self.assertEqual(auction_instability_penalty(Decimal("0")), Decimal("0"))
        self.assertIsNone(auction_instability_penalty(None))

    def test_power_seller_dominance_penalty(self):
        self.assertEqual(power_seller_dominance_penalty(Decimal("80")), Decimal("0.8000"))
        self.assertEqual(power_seller_dominance_penalty(Decimal("0")), Decimal("0"))
        self.assertIsNone(power_seller_dominance_penalty(None))

    def test_casual_seller_opportunity(self):
        self.assertEqual(casual_seller_opportunity(Decimal("70")), Decimal("0.7000"))
        self.assertEqual(casual_seller_opportunity(Decimal("0")), Decimal("0"))
        self.assertIsNone(casual_seller_opportunity(None))

    def test_population_std_dev(self):
        self.assertEqual(
            population_std_dev([Decimal("10"), Decimal("12"), Decimal("14")]),
            Decimal("1.63"),
        )
        self.assertIsNone(population_std_dev([Decimal("10")]))

    def test_price_coefficient_of_variation(self):
        self.assertEqual(
            price_coefficient_of_variation(Decimal("5.00"), Decimal("100.00")),
            Decimal("5.00"),
        )
        self.assertIsNone(price_coefficient_of_variation(None, Decimal("100")))

    def test_price_cluster_tightness_and_dispersion(self):
        self.assertEqual(price_cluster_tightness(Decimal("3")), Decimal("1.0000"))
        self.assertEqual(price_cluster_tightness(Decimal("25")), Decimal("0"))
        self.assertEqual(price_cluster_tightness(Decimal("15")), Decimal("0.5000"))
        self.assertEqual(price_dispersion_penalty(Decimal("15")), Decimal("0.5000"))

    def test_classify_return_terms(self):
        self.assertEqual(
            classify_return_terms(
                {
                    "returnsAccepted": True,
                    "returnShippingCostPayer": "SELLER",
                    "returnPeriod": {"unit": "DAY", "value": 30},
                },
            ),
            "generous_free",
        )
        self.assertEqual(
            classify_return_terms({"returnsAccepted": False}),
            "no_returns",
        )
        self.assertEqual(
            classify_return_terms(
                {
                    "returnsAccepted": True,
                    "returnShippingCostPayer": "BUYER",
                    "returnPeriod": {"unit": "DAY", "value": 60},
                },
            ),
            "returns_not_free",
        )

    def test_return_policy_percentages(self):
        generous, no_returns, sampled = return_policy_percentages(
            ["generous_free", "generous_free", "no_returns", "returns_not_free"],
        )
        self.assertEqual(generous, Decimal("50.00"))
        self.assertEqual(no_returns, Decimal("25.00"))
        self.assertEqual(sampled, 4)

    def test_return_match_pressure_and_category_risk(self):
        self.assertEqual(return_match_pressure(Decimal("80")), Decimal("0.8000"))
        self.assertEqual(return_category_risk_penalty(Decimal("50")), Decimal("1.0000"))
        self.assertEqual(return_category_risk_penalty(Decimal("25")), Decimal("0.5000"))

    def test_listing_age_stats(self):
        avg_age, stale_percent, sampled = listing_age_stats(
            [Decimal("10"), Decimal("70"), Decimal("80"), Decimal("5")],
        )
        self.assertEqual(avg_age, Decimal("41.25"))
        self.assertEqual(stale_percent, Decimal("50.00"))
        self.assertEqual(sampled, 4)

    def test_listing_origin_timestamp_prefers_origin_date(self):
        item = {
            "itemOriginDate": "2026-01-01T12:00:00.000Z",
            "itemCreationDate": "2026-06-01T12:00:00.000Z",
        }
        self.assertEqual(
            listing_origin_timestamp(item).isoformat(),
            "2026-01-01T12:00:00+00:00",
        )

    def test_listing_stagnation_penalty_and_turnover_boost(self):
        self.assertEqual(listing_stagnation_penalty(Decimal("80")), Decimal("1.0000"))
        self.assertEqual(listing_stagnation_penalty(Decimal("40")), Decimal("0.5000"))
        self.assertEqual(listing_stagnation_penalty(Decimal("0")), Decimal("0"))
        self.assertEqual(listing_turnover_boost(Decimal("10")), Decimal("1.0000"))
        self.assertEqual(listing_turnover_boost(Decimal("37")), Decimal("0.5000"))
        self.assertEqual(listing_turnover_boost(Decimal("60")), Decimal("0"))
        self.assertIsNone(listing_stagnation_penalty(None))
        self.assertIsNone(listing_turnover_boost(None))

    def test_listing_velocity_stats(self):
        fresh, recent, legacy, ratio, sampled = listing_velocity_stats(
            [Decimal("3"), Decimal("10"), Decimal("100"), Decimal("5")],
        )
        self.assertEqual(fresh, Decimal("50.00"))
        self.assertEqual(recent, Decimal("75.00"))
        self.assertEqual(legacy, Decimal("25.00"))
        self.assertEqual(ratio, Decimal("2.0000"))
        self.assertEqual(sampled, 4)

    def test_fresh_to_legacy_ratio_without_legacy(self):
        self.assertEqual(fresh_to_legacy_ratio(3, 0), Decimal("3.0000"))
        self.assertIsNone(fresh_to_legacy_ratio(0, 0))

    def test_listing_velocity_boost_and_legacy_penalty(self):
        self.assertEqual(listing_velocity_boost(Decimal("80")), Decimal("1.0000"))
        self.assertEqual(listing_velocity_boost(Decimal("40")), Decimal("0.5000"))
        self.assertEqual(legacy_inventory_penalty(Decimal("90")), Decimal("1.0000"))
        self.assertEqual(legacy_inventory_penalty(Decimal("45")), Decimal("0.5625"))
        self.assertIsNone(listing_velocity_boost(None))
        self.assertIsNone(legacy_inventory_penalty(None))

    def test_title_length_stats(self):
        avg_length, short_percent, sampled = title_length_stats(
            [
                "DeWalt Drill New",
                "DEWALT 20V MAX Cordless Drill Driver Kit DCD771C2",
                "Drill",
            ],
        )
        self.assertEqual(avg_length, Decimal("23.33"))
        self.assertEqual(short_percent, Decimal("66.67"))
        self.assertEqual(sampled, 3)

    def test_title_optimization_boost_and_bonus_points(self):
        self.assertEqual(title_optimization_boost(Decimal("35")), Decimal("1.0000"))
        self.assertEqual(title_optimization_boost(Decimal("55")), Decimal("0.5000"))
        self.assertEqual(title_optimization_boost(Decimal("75")), Decimal("0"))
        self.assertEqual(
            title_optimization_bonus_points(Decimal("1.0000")),
            Decimal("15.00"),
        )
        self.assertEqual(
            title_optimization_bonus_points(Decimal("0.5000")),
            Decimal("7.50"),
        )
        self.assertIsNone(title_optimization_boost(None))

    def test_listing_image_count(self):
        self.assertEqual(
            listing_image_count(
                {
                    "image": {"imageUrl": "https://example.com/1.jpg"},
                    "additionalImages": [
                        {"imageUrl": "https://example.com/2.jpg"},
                        {"imageUrl": "https://example.com/3.jpg"},
                    ],
                },
            ),
            3,
        )
        self.assertEqual(
            listing_image_count({"image": {"imageUrl": "https://example.com/1.jpg"}}),
            1,
        )
        self.assertEqual(listing_image_count({}), 0)

    def test_image_satiation_stats(self):
        avg_count, single_percent, sampled = image_satiation_stats(
            [
                {"image": {"imageUrl": "https://example.com/1.jpg"}},
                {"image": {"imageUrl": "https://example.com/2.jpg"}},
                {},
            ],
        )
        self.assertEqual(avg_count, Decimal("0.67"))
        self.assertEqual(single_percent, Decimal("100.00"))
        self.assertEqual(sampled, 3)

    def test_visual_trust_gap_boost_and_bonus_points(self):
        self.assertEqual(visual_trust_gap_boost(Decimal("1.00")), Decimal("1.0000"))
        self.assertEqual(visual_trust_gap_boost(Decimal("2.75")), Decimal("0.5000"))
        self.assertEqual(visual_trust_gap_boost(Decimal("5.00")), Decimal("0"))
        self.assertEqual(
            visual_trust_bonus_points(Decimal("1.0000")),
            Decimal("10.00"),
        )
        self.assertEqual(
            visual_trust_bonus_points(Decimal("0.5000")),
            Decimal("5.00"),
        )
        self.assertIsNone(visual_trust_gap_boost(None))

    def test_shipping_window_stats(self):
        reference_now = datetime(2026, 7, 1, 12, 0, 0, tzinfo=dt_timezone.utc)
        avg_min_days, fast_percent, slow_percent, sampled = shipping_window_stats(
            [
                {
                    "shippingOptions": [
                        {
                            "minEstimatedDeliveryDate": "2026-07-02T12:00:00.000Z",
                            "maxEstimatedDeliveryDate": "2026-07-04T12:00:00.000Z",
                        },
                    ],
                },
                {
                    "shippingOptions": [
                        {
                            "minEstimatedDeliveryDate": "2026-07-10T12:00:00.000Z",
                            "maxEstimatedDeliveryDate": "2026-07-14T12:00:00.000Z",
                        },
                    ],
                },
                {
                    "shippingOptions": [
                        {
                            "minEstimatedDeliveryDate": "2026-07-04T12:00:00.000Z",
                            "maxEstimatedDeliveryDate": "2026-07-06T12:00:00.000Z",
                        },
                    ],
                },
            ],
            reference_now=reference_now,
        )
        self.assertEqual(avg_min_days, Decimal("4.33"))
        self.assertEqual(fast_percent, Decimal("66.67"))
        self.assertEqual(slow_percent, Decimal("33.33"))
        self.assertEqual(sampled, 3)

    def test_shipping_window_opportunity_boost_and_bonus_points(self):
        self.assertEqual(
            shipping_window_opportunity_boost(Decimal("80")),
            Decimal("1.0000"),
        )
        self.assertEqual(
            shipping_window_opportunity_boost(Decimal("40")),
            Decimal("0.5000"),
        )
        self.assertEqual(
            shipping_window_bonus_points(Decimal("1.0000")),
            Decimal("12.00"),
        )
        self.assertIsNone(shipping_window_opportunity_boost(None))

    def test_resolve_listing_quantity(self):
        self.assertEqual(
            resolve_listing_quantity(
                [{"estimatedAvailableQuantity": 3}],
            ),
            3,
        )
        self.assertEqual(
            resolve_listing_quantity(
                [
                    {
                        "availabilityThresholdType": "MORE_THAN",
                        "availabilityThreshold": 10,
                    },
                ],
            ),
            11,
        )
        self.assertEqual(resolve_listing_quantity([]), 1)

    def test_listing_depth_stats(self):
        avg_stock, avg_listing, bulk_percent, single_unit_percent, sampled = (
            listing_depth_stats(
                [
                    {
                        "itemId": "v1|1|0",
                        "seller": {"username": "seller-a"},
                    },
                    {
                        "itemId": "v1|2|0",
                        "seller": {"username": "seller-b"},
                    },
                    {
                        "itemId": "v1|3|0",
                        "seller": {"username": "seller-c"},
                    },
                ],
                {
                    "v1|1|0": {
                        "estimatedAvailabilities": [{"estimatedAvailableQuantity": 1}],
                    },
                    "v1|2|0": {
                        "estimatedAvailabilities": [{"estimatedAvailableQuantity": 1}],
                    },
                    "v1|3|0": {
                        "estimatedAvailabilities": [
                            {
                                "availabilityThresholdType": "MORE_THAN",
                                "availabilityThreshold": 10,
                            },
                        ],
                    },
                },
            )
        )
        self.assertEqual(avg_stock, Decimal("4.33"))
        self.assertEqual(avg_listing, Decimal("4.33"))
        self.assertEqual(bulk_percent, Decimal("33.33"))
        self.assertEqual(single_unit_percent, Decimal("66.67"))
        self.assertEqual(sampled, 3)

    def test_liquidation_saturation_penalty(self):
        self.assertEqual(
            liquidation_saturation_penalty(Decimal("10"), Decimal("40")),
            Decimal("1.0000"),
        )
        self.assertEqual(
            liquidation_saturation_penalty(Decimal("1"), Decimal("0")),
            Decimal("0"),
        )
        self.assertEqual(
            liquidation_saturation_penalty(Decimal("5.50"), Decimal("20")),
            Decimal("0.5000"),
        )
        self.assertIsNone(liquidation_saturation_penalty(None, None))


class EbayBrowseMarketProviderTests(SimpleTestCase):

    def _mock_response(self, status_code=200, json_data=None):
        response = MagicMock()
        response.status_code = status_code
        response.json.return_value = json_data or {}
        response.raise_for_status.side_effect = None
        return response

    def _mock_listing_fetch(self, total_all, total_bin, item_summaries):
        if total_all <= 1:
            return [
                self._mock_response(
                    json_data={
                        "total": total_all,
                        "itemSummaries": item_summaries,
                    },
                ),
                self._mock_response(json_data={"total": total_bin}),
            ]

        return [
            self._mock_response(json_data={"total": total_all}),
            self._mock_response(
                json_data={
                    "total": total_all,
                    "itemSummaries": item_summaries,
                },
            ),
            self._mock_response(json_data={"total": total_bin}),
        ]

    @patch("catalog.market.ebay_browse.EbayItemDetailsClient.fetch_listing_details")
    @patch("catalog.market.ebay_browse.EbayCatalogClient.fetch_reference_retail_price")
    @patch("catalog.ebay.app_auth.requests.post")
    @patch("catalog.market.ebay_browse.requests.get")
    @patch.dict(
        "os.environ",
        {
            "EBAY_APP_ID": "test-app-id",
            "EBAY_CERT_ID": "test-cert-id",
            "EBAY_ENV": "sandbox",
        },
        clear=True,
    )
    def test_fetch_listing_metrics_computes_sellers_and_price(
        self,
        mock_get,
        mock_post,
        mock_catalog_retail,
        mock_return_terms,
    ):
        mock_catalog_retail.return_value = (None, "")
        mock_return_terms.return_value = {}
        mock_post.return_value = self._mock_response(
            json_data={"access_token": "token", "expires_in": 7200},
        )
        mock_get.side_effect = self._mock_listing_fetch(
            4,
            4,
            [
                {
                    "seller": {"username": "seller-a"},
                    "price": {"value": "19.99"},
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "seller": {"username": "seller-b"},
                    "price": {"value": "15.50"},
                    "watchCount": 10,
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "seller": {"username": "seller-a"},
                    "price": {"value": "18.00"},
                    "watchCount": 8,
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "seller": {"username": "seller-c"},
                    "price": {"value": "22.00"},
                    "watchCount": 5,
                    "buyingOptions": ["FIXED_PRICE"],
                },
            ],
        )

        provider = EbayBrowseMarketProvider()
        result = provider.fetch_listing_metrics("0813917020203")

        self.assertTrue(result["success"])
        self.assertEqual(result["marketplace"], Marketplace.EBAY)
        self.assertEqual(result["total_listings_count"], 4)
        self.assertEqual(result["unique_sellers_count"], 3)
        self.assertEqual(result["listings_sampled"], 4)
        self.assertEqual(result["lowest_active_price"], Decimal("15.50"))
        self.assertEqual(result["top_listings_watch_count"], 23)
        self.assertEqual(result["watch_listings_sampled"], 3)
        self.assertIsNone(result["competitor_paid_shipping_percent"])
        self.assertEqual(result["shipping_listings_sampled"], 0)
        self.assertEqual(result["fixed_price_listing_percent"], Decimal("100.00"))
        self.assertEqual(mock_get.call_count, 3)

    @patch("catalog.market.ebay_browse.EbayItemDetailsClient.fetch_listing_details")
    @patch("catalog.market.ebay_browse.EbayCatalogClient.fetch_reference_retail_price")
    @patch("catalog.ebay.app_auth.requests.post")
    @patch("catalog.market.ebay_browse.requests.get")
    @patch.dict(
        "os.environ",
        {
            "EBAY_APP_ID": "test-app-id",
            "EBAY_CERT_ID": "test-cert-id",
            "EBAY_ENV": "sandbox",
        },
        clear=True,
    )
    def test_fetch_listing_metrics_uses_browse_original_price_fallback(
        self,
        mock_get,
        mock_post,
        mock_catalog_retail,
        mock_return_terms,
    ):
        mock_catalog_retail.return_value = (None, "")
        mock_return_terms.return_value = {}
        mock_post.return_value = self._mock_response(
            json_data={"access_token": "token", "expires_in": 7200},
        )
        mock_get.side_effect = self._mock_listing_fetch(
            2,
            2,
            [
                {
                    "seller": {"username": "seller-a"},
                    "price": {"value": "30.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                    "marketingPrice": {
                        "originalPrice": {"value": "99.99"},
                    },
                },
                {
                    "seller": {"username": "seller-b"},
                    "price": {"value": "35.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                    "marketingPrice": {
                        "originalPrice": {"value": "120.00"},
                    },
                },
            ],
        )

        provider = EbayBrowseMarketProvider()
        result = provider.fetch_listing_metrics("0813917020203")

        self.assertEqual(result["reference_retail_price"], Decimal("120.00"))
        self.assertEqual(result["reference_retail_source"], "browse_original_price")

    @patch("catalog.market.ebay_browse.EbayItemDetailsClient.fetch_listing_details")
    @patch("catalog.market.ebay_browse.EbayCatalogClient.fetch_reference_retail_price")
    @patch("catalog.ebay.app_auth.requests.post")
    @patch("catalog.market.ebay_browse.requests.get")
    @patch.dict(
        "os.environ",
        {
            "EBAY_APP_ID": "test-app-id",
            "EBAY_CERT_ID": "test-cert-id",
            "EBAY_ENV": "sandbox",
        },
        clear=True,
    )
    def test_fetch_listing_metrics_prefers_catalog_aspect_msrp(
        self,
        mock_get,
        mock_post,
        mock_catalog_retail,
        mock_return_terms,
    ):
        mock_catalog_retail.return_value = (Decimal("249.99"), "catalog_aspect")
        mock_return_terms.return_value = {}
        mock_post.return_value = self._mock_response(
            json_data={"access_token": "token", "expires_in": 7200},
        )
        mock_get.side_effect = self._mock_listing_fetch(
            1,
            1,
            [
                {
                    "seller": {"username": "seller-a"},
                    "price": {"value": "74.99"},
                    "buyingOptions": ["FIXED_PRICE"],
                    "marketingPrice": {
                        "originalPrice": {"value": "199.99"},
                    },
                },
            ],
        )

        provider = EbayBrowseMarketProvider()
        result = provider.fetch_listing_metrics("0813917020203")

        self.assertEqual(result["reference_retail_price"], Decimal("249.99"))
        self.assertEqual(result["reference_retail_source"], "catalog_aspect")

    @patch("catalog.market.ebay_browse.EbayItemDetailsClient.fetch_listing_details")
    @patch("catalog.market.ebay_browse.EbayCatalogClient.fetch_reference_retail_price")
    @patch("catalog.ebay.app_auth.requests.post")
    @patch("catalog.market.ebay_browse.requests.get")
    @patch.dict(
        "os.environ",
        {
            "EBAY_APP_ID": "test-app-id",
            "EBAY_CERT_ID": "test-cert-id",
            "EBAY_ENV": "sandbox",
        },
        clear=True,
    )
    def test_fetch_listing_metrics_pools_watch_count_from_top_five(
        self,
        mock_get,
        mock_post,
        mock_catalog_retail,
        mock_return_terms,
    ):
        mock_catalog_retail.return_value = (None, "")
        mock_return_terms.return_value = {}
        mock_post.return_value = self._mock_response(
            json_data={"access_token": "token", "expires_in": 7200},
        )
        mock_get.side_effect = self._mock_listing_fetch(
            6,
            6,
            [
                {
                    "seller": {"username": "seller-a"},
                    "price": {"value": "40.00"},
                    "watchCount": 100,
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "seller": {"username": "seller-b"},
                    "price": {"value": "10.00"},
                    "watchCount": 15,
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "seller": {"username": "seller-c"},
                    "price": {"value": "12.00"},
                    "watchCount": 12,
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "seller": {"username": "seller-d"},
                    "price": {"value": "11.00"},
                    "watchCount": 8,
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "seller": {"username": "seller-e"},
                    "price": {"value": "9.50"},
                    "watchCount": 5,
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "seller": {"username": "seller-f"},
                    "price": {"value": "8.00"},
                    "watchCount": 30,
                    "buyingOptions": ["FIXED_PRICE"],
                },
            ],
        )

        provider = EbayBrowseMarketProvider()
        result = provider.fetch_listing_metrics("0813917020203")

        # Top 5 by price: 8.00(30) + 9.50(5) + 10.00(15) + 11.00(8) + 12.00(12) = 70
        self.assertEqual(result["top_listings_watch_count"], 70)
        self.assertEqual(result["watch_listings_sampled"], 5)

    @patch("catalog.market.ebay_browse.EbayItemDetailsClient.fetch_listing_details")
    @patch("catalog.market.ebay_browse.EbayCatalogClient.fetch_reference_retail_price")
    @patch("catalog.ebay.app_auth.requests.post")
    @patch("catalog.market.ebay_browse.requests.get")
    @patch.dict(
        "os.environ",
        {
            "EBAY_APP_ID": "test-app-id",
            "EBAY_CERT_ID": "test-cert-id",
            "EBAY_ENV": "sandbox",
        },
        clear=True,
    )
    def test_fetch_listing_metrics_computes_shipping_friction(
        self,
        mock_get,
        mock_post,
        mock_catalog_retail,
        mock_return_terms,
    ):
        mock_catalog_retail.return_value = (None, "")
        mock_return_terms.return_value = {}
        mock_post.return_value = self._mock_response(
            json_data={"access_token": "token", "expires_in": 7200},
        )
        mock_get.side_effect = self._mock_listing_fetch(
            5,
            5,
            [
                {
                    "seller": {"username": "seller-a"},
                    "price": {"value": "20.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                    "shippingOptions": [
                        {
                            "shippingCost": {"value": "0.00"},
                            "shippingCostType": "FIXED",
                        },
                    ],
                },
                {
                    "seller": {"username": "seller-b"},
                    "price": {"value": "22.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                    "shippingOptions": [
                        {
                            "shippingCost": {"value": "12.99"},
                            "shippingCostType": "FIXED",
                        },
                    ],
                },
                {
                    "seller": {"username": "seller-c"},
                    "price": {"value": "25.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                    "shippingOptions": [
                        {
                            "shippingCostType": "CALCULATED",
                        },
                    ],
                },
                {
                    "seller": {"username": "seller-d"},
                    "price": {"value": "30.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                    "shippingOptions": [
                        {
                            "shippingCost": {"value": "0.00"},
                            "shippingCostType": "FIXED",
                        },
                    ],
                },
                {
                    "seller": {"username": "seller-e"},
                    "price": {"value": "35.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                    "shippingOptions": [
                        {
                            "shippingCost": {"value": "8.50"},
                            "shippingCostType": "FIXED",
                        },
                    ],
                },
            ],
        )

        provider = EbayBrowseMarketProvider()
        result = provider.fetch_listing_metrics("0813917020203")

        # Top 5 all classified: 2 free, 3 paid -> 60% paid / 40% free
        self.assertEqual(result["competitor_paid_shipping_percent"], Decimal("60.00"))
        self.assertEqual(result["competitor_free_shipping_percent"], Decimal("40.00"))
        self.assertEqual(result["shipping_listings_sampled"], 5)

    @patch("catalog.market.ebay_browse.EbayItemDetailsClient.fetch_listing_details")
    @patch("catalog.market.ebay_browse.EbayCatalogClient.fetch_reference_retail_price")
    @patch("catalog.ebay.app_auth.requests.post")
    @patch("catalog.market.ebay_browse.requests.get")
    @patch.dict(
        "os.environ",
        {
            "EBAY_APP_ID": "test-app-id",
            "EBAY_CERT_ID": "test-cert-id",
            "EBAY_ENV": "sandbox",
        },
        clear=True,
    )
    def test_fetch_listing_metrics_computes_listing_type_ratio(
        self,
        mock_get,
        mock_post,
        mock_catalog_retail,
        mock_return_terms,
    ):
        mock_catalog_retail.return_value = (None, "")
        mock_return_terms.return_value = {}
        mock_post.return_value = self._mock_response(
            json_data={"access_token": "token", "expires_in": 7200},
        )
        mock_get.side_effect = self._mock_listing_fetch(
            10,
            4,
            [
                {
                    "seller": {"username": "seller-a"},
                    "price": {"value": "20.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "seller": {"username": "seller-b"},
                    "price": {"value": "22.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "seller": {"username": "seller-c"},
                    "price": {"value": "25.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "seller": {"username": "seller-d"},
                    "price": {"value": "30.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "seller": {"username": "seller-e"},
                    "price": {"value": "5.00"},
                    "buyingOptions": ["AUCTION"],
                },
                {
                    "seller": {"username": "seller-f"},
                    "price": {"value": "6.00"},
                    "buyingOptions": ["AUCTION"],
                },
            ],
        )

        provider = EbayBrowseMarketProvider()
        result = provider.fetch_listing_metrics("0813917020203")

        self.assertEqual(result["total_all_listings_count"], 10)
        self.assertEqual(result["total_listings_count"], 4)
        self.assertEqual(result["fixed_price_listing_percent"], Decimal("66.67"))
        self.assertEqual(result["auction_listing_percent"], Decimal("33.33"))
        self.assertEqual(result["listing_type_sampled"], 6)

    @patch("catalog.market.ebay_browse.EbayItemDetailsClient.fetch_listing_details")
    @patch("catalog.market.ebay_browse.EbayCatalogClient.fetch_reference_retail_price")
    @patch("catalog.ebay.app_auth.requests.post")
    @patch("catalog.market.ebay_browse.requests.get")
    @patch.dict(
        "os.environ",
        {
            "EBAY_APP_ID": "test-app-id",
            "EBAY_CERT_ID": "test-cert-id",
            "EBAY_ENV": "sandbox",
        },
        clear=True,
    )
    def test_fetch_listing_metrics_computes_power_seller_dominance(
        self,
        mock_get,
        mock_post,
        mock_catalog_retail,
        mock_return_terms,
    ):
        mock_catalog_retail.return_value = (None, "")
        mock_return_terms.return_value = {}
        mock_post.return_value = self._mock_response(
            json_data={"access_token": "token", "expires_in": 7200},
        )
        mock_get.side_effect = self._mock_listing_fetch(
            12,
            10,
            [
                {
                    "seller": {"username": "mega-a", "feedbackScore": 120000},
                    "price": {"value": "10.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "seller": {"username": "mega-b", "feedbackScore": 85000},
                    "price": {"value": "11.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "seller": {"username": "casual-a", "feedbackScore": 250},
                    "price": {"value": "12.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "seller": {"username": "mid-a", "feedbackScore": 5000},
                    "price": {"value": "13.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "seller": {"username": "casual-b", "feedbackScore": 80},
                    "price": {"value": "14.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "seller": {"username": "mega-c", "feedbackScore": 200000},
                    "price": {"value": "15.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "seller": {"username": "mid-b", "feedbackScore": 15000},
                    "price": {"value": "16.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "seller": {"username": "casual-c", "feedbackScore": 420},
                    "price": {"value": "17.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "seller": {"username": "mid-c", "feedbackScore": 8000},
                    "price": {"value": "18.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "seller": {"username": "casual-d", "feedbackScore": 15},
                    "price": {"value": "19.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                },
            ],
        )

        provider = EbayBrowseMarketProvider()
        result = provider.fetch_listing_metrics("0813917020203")

        # Top 10: 3 power (>50k), 4 casual (<1k), 3 mid
        self.assertEqual(result["power_seller_listing_percent"], Decimal("30.00"))
        self.assertEqual(result["casual_seller_listing_percent"], Decimal("40.00"))
        self.assertEqual(result["power_seller_listings_sampled"], 10)

    @patch("catalog.market.ebay_browse.EbayItemDetailsClient.fetch_listing_details")
    @patch("catalog.market.ebay_browse.EbayCatalogClient.fetch_reference_retail_price")
    @patch("catalog.ebay.app_auth.requests.post")
    @patch("catalog.market.ebay_browse.requests.get")
    @patch.dict(
        "os.environ",
        {
            "EBAY_APP_ID": "test-app-id",
            "EBAY_CERT_ID": "test-cert-id",
            "EBAY_ENV": "sandbox",
        },
        clear=True,
    )
    def test_fetch_listing_metrics_computes_price_cluster_stats(
        self,
        mock_get,
        mock_post,
        mock_catalog_retail,
        mock_return_terms,
    ):
        mock_catalog_retail.return_value = (None, "")
        mock_return_terms.return_value = {}
        mock_post.return_value = self._mock_response(
            json_data={"access_token": "token", "expires_in": 7200},
        )
        prices = [Decimal("10.00"), Decimal("10.50"), Decimal("11.00"), Decimal("30.00")]
        mock_get.side_effect = self._mock_listing_fetch(
            4,
            4,
            [
                {
                    "seller": {"username": f"seller-{index}", "feedbackScore": 1000},
                    "price": {"value": str(price)},
                    "buyingOptions": ["FIXED_PRICE"],
                }
                for index, price in enumerate(prices)
            ],
        )

        provider = EbayBrowseMarketProvider()
        result = provider.fetch_listing_metrics("0813917020203")

        self.assertEqual(result["top_listings_price_cluster_sampled"], 4)
        self.assertEqual(result["top_listings_price_mean"], Decimal("15.38"))
        self.assertEqual(result["top_listings_price_std_dev"], Decimal("8.45"))
        self.assertEqual(result["price_coefficient_of_variation"], Decimal("54.94"))

    @patch("catalog.market.ebay_browse.EbayItemDetailsClient.fetch_listing_details")
    @patch("catalog.market.ebay_browse.EbayCatalogClient.fetch_reference_retail_price")
    @patch("catalog.ebay.app_auth.requests.post")
    @patch("catalog.market.ebay_browse.requests.get")
    @patch.dict(
        "os.environ",
        {
            "EBAY_APP_ID": "test-app-id",
            "EBAY_CERT_ID": "test-cert-id",
            "EBAY_ENV": "sandbox",
        },
        clear=True,
    )
    def test_fetch_listing_metrics_computes_return_policy_stats(
        self,
        mock_get,
        mock_post,
        mock_catalog_retail,
        mock_return_terms,
    ):
        mock_catalog_retail.return_value = (None, "")
        mock_return_terms.return_value = {
            "v1|1|0": {
                "returnTerms": {
                    "returnsAccepted": True,
                    "returnShippingCostPayer": "SELLER",
                    "returnPeriod": {"unit": "DAY", "value": 30},
                },
                "estimatedAvailabilities": [{"estimatedAvailableQuantity": 1}],
            },
            "v1|2|0": {
                "returnTerms": {
                    "returnsAccepted": True,
                    "returnShippingCostPayer": "SELLER",
                    "returnPeriod": {"unit": "MONTH", "value": 2},
                },
                "estimatedAvailabilities": [{"estimatedAvailableQuantity": 1}],
            },
            "v1|3|0": {
                "returnTerms": {"returnsAccepted": False},
                "estimatedAvailabilities": [
                    {
                        "availabilityThresholdType": "MORE_THAN",
                        "availabilityThreshold": 10,
                    },
                ],
            },
            "v1|4|0": {
                "returnTerms": {
                    "returnsAccepted": True,
                    "returnShippingCostPayer": "BUYER",
                    "returnPeriod": {"unit": "DAY", "value": 60},
                },
                "estimatedAvailabilities": [{"estimatedAvailableQuantity": 150}],
            },
        }
        mock_post.return_value = self._mock_response(
            json_data={"access_token": "token", "expires_in": 7200},
        )
        mock_get.side_effect = self._mock_listing_fetch(
            4,
            4,
            [
                {
                    "itemId": "v1|1|0",
                    "seller": {"username": "seller-a", "feedbackScore": 1000},
                    "price": {"value": "10.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "itemId": "v1|2|0",
                    "seller": {"username": "seller-b", "feedbackScore": 1000},
                    "price": {"value": "11.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "itemId": "v1|3|0",
                    "seller": {"username": "seller-c", "feedbackScore": 1000},
                    "price": {"value": "12.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "itemId": "v1|4|0",
                    "seller": {"username": "seller-d", "feedbackScore": 1000},
                    "price": {"value": "13.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                },
            ],
        )

        provider = EbayBrowseMarketProvider()
        result = provider.fetch_listing_metrics("0813917020203")

        self.assertEqual(result["generous_free_return_percent"], Decimal("50.00"))
        self.assertEqual(result["no_returns_percent"], Decimal("25.00"))
        self.assertEqual(result["return_policy_sampled"], 4)

    @patch("catalog.market.ebay_browse.EbayItemDetailsClient.fetch_listing_details")
    @patch("catalog.market.ebay_browse.EbayCatalogClient.fetch_reference_retail_price")
    @patch("catalog.ebay.app_auth.requests.post")
    @patch("catalog.market.ebay_browse.requests.get")
    @patch("catalog.market.ebay_browse.timezone.now")
    @patch.dict(
        "os.environ",
        {
            "EBAY_APP_ID": "test-app-id",
            "EBAY_CERT_ID": "test-cert-id",
            "EBAY_ENV": "sandbox",
        },
        clear=True,
    )
    def test_fetch_listing_metrics_computes_availability_stagnation_stats(
        self,
        mock_now,
        mock_get,
        mock_post,
        mock_catalog_retail,
        mock_return_terms,
    ):
        mock_now.return_value = datetime(
            2026,
            7,
            1,
            12,
            0,
            0,
            tzinfo=dt_timezone.utc,
        )
        mock_catalog_retail.return_value = (None, "")
        mock_return_terms.return_value = {}
        mock_post.return_value = self._mock_response(
            json_data={"access_token": "token", "expires_in": 7200},
        )
        mock_get.side_effect = self._mock_listing_fetch(
            4,
            4,
            [
                {
                    "seller": {"username": "seller-a"},
                    "price": {"value": "10.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                    "itemOriginDate": "2026-06-20T12:00:00.000Z",
                },
                {
                    "seller": {"username": "seller-b"},
                    "price": {"value": "11.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                    "itemOriginDate": "2026-04-01T12:00:00.000Z",
                },
                {
                    "seller": {"username": "seller-c"},
                    "price": {"value": "12.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                    "itemOriginDate": "2026-01-01T12:00:00.000Z",
                },
                {
                    "seller": {"username": "seller-d"},
                    "price": {"value": "13.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                    "itemOriginDate": "2026-06-28T12:00:00.000Z",
                },
            ],
        )

        provider = EbayBrowseMarketProvider()
        result = provider.fetch_listing_metrics("0813917020203")

        self.assertEqual(result["availability_listings_sampled"], 4)
        self.assertEqual(result["avg_listing_age_days"], Decimal("71.50"))
        self.assertEqual(result["stale_listing_percent"], Decimal("50.00"))

    @patch("catalog.market.ebay_browse.EbayItemDetailsClient.fetch_listing_details")
    @patch("catalog.market.ebay_browse.EbayCatalogClient.fetch_reference_retail_price")
    @patch("catalog.ebay.app_auth.requests.post")
    @patch("catalog.market.ebay_browse.requests.get")
    @patch("catalog.market.ebay_browse.timezone.now")
    @patch.dict(
        "os.environ",
        {
            "EBAY_APP_ID": "test-app-id",
            "EBAY_CERT_ID": "test-cert-id",
            "EBAY_ENV": "sandbox",
        },
        clear=True,
    )
    def test_fetch_listing_metrics_computes_listing_velocity_stats(
        self,
        mock_now,
        mock_get,
        mock_post,
        mock_catalog_retail,
        mock_return_terms,
    ):
        mock_now.return_value = datetime(
            2026,
            7,
            1,
            12,
            0,
            0,
            tzinfo=dt_timezone.utc,
        )
        mock_catalog_retail.return_value = (None, "")
        mock_return_terms.return_value = {}
        mock_post.return_value = self._mock_response(
            json_data={"access_token": "token", "expires_in": 7200},
        )
        mock_get.side_effect = self._mock_listing_fetch(
            4,
            4,
            [
                {
                    "seller": {"username": "seller-a"},
                    "price": {"value": "10.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                    "itemCreationDate": "2026-06-28T12:00:00.000Z",
                },
                {
                    "seller": {"username": "seller-b"},
                    "price": {"value": "11.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                    "itemCreationDate": "2026-06-21T12:00:00.000Z",
                },
                {
                    "seller": {"username": "seller-c"},
                    "price": {"value": "12.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                    "itemCreationDate": "2026-03-01T12:00:00.000Z",
                },
                {
                    "seller": {"username": "seller-d"},
                    "price": {"value": "13.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                    "itemCreationDate": "2026-06-26T12:00:00.000Z",
                },
            ],
        )

        provider = EbayBrowseMarketProvider()
        result = provider.fetch_listing_metrics("0813917020203")

        self.assertEqual(result["velocity_listings_sampled"], 4)
        self.assertEqual(result["fresh_listing_percent"], Decimal("50.00"))
        self.assertEqual(result["recent_listing_percent"], Decimal("75.00"))
        self.assertEqual(result["legacy_listing_percent"], Decimal("25.00"))
        self.assertEqual(result["fresh_to_legacy_ratio"], Decimal("2.0000"))

    @patch("catalog.market.ebay_browse.EbayItemDetailsClient.fetch_listing_details")
    @patch("catalog.market.ebay_browse.EbayCatalogClient.fetch_reference_retail_price")
    @patch("catalog.ebay.app_auth.requests.post")
    @patch("catalog.market.ebay_browse.requests.get")
    @patch.dict(
        "os.environ",
        {
            "EBAY_APP_ID": "test-app-id",
            "EBAY_CERT_ID": "test-cert-id",
            "EBAY_ENV": "sandbox",
        },
        clear=True,
    )
    def test_fetch_listing_metrics_computes_title_optimization_stats(
        self,
        mock_get,
        mock_post,
        mock_catalog_retail,
        mock_return_terms,
    ):
        mock_catalog_retail.return_value = (None, "")
        mock_return_terms.return_value = {}
        mock_post.return_value = self._mock_response(
            json_data={"access_token": "token", "expires_in": 7200},
        )
        mock_get.side_effect = self._mock_listing_fetch(
            3,
            3,
            [
                {
                    "seller": {"username": "seller-a"},
                    "price": {"value": "10.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                    "title": "DeWalt Drill New",
                },
                {
                    "seller": {"username": "seller-b"},
                    "price": {"value": "11.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                    "title": "DEWALT 20V MAX Cordless Drill Driver Kit DCD771C2 Brand New",
                },
                {
                    "seller": {"username": "seller-c"},
                    "price": {"value": "12.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                    "title": "Drill",
                },
            ],
        )

        provider = EbayBrowseMarketProvider()
        result = provider.fetch_listing_metrics("0813917020203")

        self.assertEqual(result["title_optimization_sampled"], 3)
        self.assertEqual(result["avg_competitor_title_length"], Decimal("26.67"))
        self.assertEqual(result["short_title_percent"], Decimal("66.67"))

    @patch("catalog.market.ebay_browse.EbayItemDetailsClient.fetch_listing_details")
    @patch("catalog.market.ebay_browse.EbayCatalogClient.fetch_reference_retail_price")
    @patch("catalog.ebay.app_auth.requests.post")
    @patch("catalog.market.ebay_browse.requests.get")
    @patch.dict(
        "os.environ",
        {
            "EBAY_APP_ID": "test-app-id",
            "EBAY_CERT_ID": "test-cert-id",
            "EBAY_ENV": "sandbox",
        },
        clear=True,
    )
    def test_fetch_listing_metrics_computes_image_satiation_stats(
        self,
        mock_get,
        mock_post,
        mock_catalog_retail,
        mock_return_terms,
    ):
        mock_catalog_retail.return_value = (None, "")
        mock_return_terms.return_value = {}
        mock_post.return_value = self._mock_response(
            json_data={"access_token": "token", "expires_in": 7200},
        )
        mock_get.side_effect = self._mock_listing_fetch(
            3,
            3,
            [
                {
                    "seller": {"username": "seller-a"},
                    "price": {"value": "10.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                    "image": {"imageUrl": "https://example.com/1.jpg"},
                },
                {
                    "seller": {"username": "seller-b"},
                    "price": {"value": "11.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                    "image": {"imageUrl": "https://example.com/2.jpg"},
                    "additionalImages": [
                        {"imageUrl": "https://example.com/3.jpg"},
                        {"imageUrl": "https://example.com/4.jpg"},
                    ],
                },
                {
                    "seller": {"username": "seller-c"},
                    "price": {"value": "12.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                },
            ],
        )

        provider = EbayBrowseMarketProvider()
        result = provider.fetch_listing_metrics("0813917020203")

        self.assertEqual(result["image_satiation_sampled"], 3)
        self.assertEqual(result["avg_competitor_image_count"], Decimal("1.33"))
        self.assertEqual(result["single_image_percent"], Decimal("66.67"))

    @patch("catalog.market.ebay_browse.EbayItemDetailsClient.fetch_listing_details")
    @patch("catalog.market.ebay_browse.EbayCatalogClient.fetch_reference_retail_price")
    @patch("catalog.ebay.app_auth.requests.post")
    @patch("catalog.market.ebay_browse.requests.get")
    @patch("catalog.market.ebay_browse.timezone.now")
    @patch.dict(
        "os.environ",
        {
            "EBAY_APP_ID": "test-app-id",
            "EBAY_CERT_ID": "test-cert-id",
            "EBAY_ENV": "sandbox",
        },
        clear=True,
    )
    def test_fetch_listing_metrics_computes_shipping_window_stats(
        self,
        mock_now,
        mock_get,
        mock_post,
        mock_catalog_retail,
        mock_return_terms,
    ):
        mock_now.return_value = datetime(
            2026,
            7,
            1,
            12,
            0,
            0,
            tzinfo=dt_timezone.utc,
        )
        mock_catalog_retail.return_value = (None, "")
        mock_return_terms.return_value = {}
        mock_post.return_value = self._mock_response(
            json_data={"access_token": "token", "expires_in": 7200},
        )
        mock_get.side_effect = self._mock_listing_fetch(
            3,
            3,
            [
                {
                    "seller": {"username": "seller-a"},
                    "price": {"value": "10.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                    "shippingOptions": [
                        {
                            "minEstimatedDeliveryDate": "2026-07-02T12:00:00.000Z",
                            "maxEstimatedDeliveryDate": "2026-07-04T12:00:00.000Z",
                        },
                    ],
                },
                {
                    "seller": {"username": "seller-b"},
                    "price": {"value": "11.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                    "shippingOptions": [
                        {
                            "minEstimatedDeliveryDate": "2026-07-10T12:00:00.000Z",
                            "maxEstimatedDeliveryDate": "2026-07-14T12:00:00.000Z",
                        },
                    ],
                },
                {
                    "seller": {"username": "seller-c"},
                    "price": {"value": "12.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                    "shippingOptions": [
                        {
                            "minEstimatedDeliveryDate": "2026-07-04T12:00:00.000Z",
                            "maxEstimatedDeliveryDate": "2026-07-06T12:00:00.000Z",
                        },
                    ],
                },
            ],
        )

        provider = EbayBrowseMarketProvider()
        result = provider.fetch_listing_metrics("0813917020203")

        self.assertEqual(result["shipping_window_sampled"], 3)
        self.assertEqual(result["avg_min_delivery_days"], Decimal("4.33"))
        self.assertEqual(result["fast_handling_percent"], Decimal("66.67"))
        self.assertEqual(result["slow_shipping_percent"], Decimal("33.33"))

    @patch("catalog.market.ebay_browse.EbayItemDetailsClient.fetch_listing_details")
    @patch("catalog.market.ebay_browse.EbayCatalogClient.fetch_reference_retail_price")
    @patch("catalog.ebay.app_auth.requests.post")
    @patch("catalog.market.ebay_browse.requests.get")
    @patch.dict(
        "os.environ",
        {
            "EBAY_APP_ID": "test-app-id",
            "EBAY_CERT_ID": "test-cert-id",
            "EBAY_ENV": "sandbox",
        },
        clear=True,
    )
    def test_fetch_listing_metrics_computes_listing_depth_stats(
        self,
        mock_get,
        mock_post,
        mock_catalog_retail,
        mock_listing_details,
    ):
        mock_catalog_retail.return_value = (None, "")
        mock_listing_details.return_value = {
            "v1|1|0": {
                "returnTerms": None,
                "estimatedAvailabilities": [{"estimatedAvailableQuantity": 1}],
            },
            "v1|2|0": {
                "returnTerms": None,
                "estimatedAvailabilities": [{"estimatedAvailableQuantity": 1}],
            },
            "v1|3|0": {
                "returnTerms": None,
                "estimatedAvailabilities": [
                    {
                        "availabilityThresholdType": "MORE_THAN",
                        "availabilityThreshold": 10,
                    },
                ],
            },
            "v1|4|0": {
                "returnTerms": None,
                "estimatedAvailabilities": [{"estimatedAvailableQuantity": 150}],
            },
        }
        mock_post.return_value = self._mock_response(
            json_data={"access_token": "token", "expires_in": 7200},
        )
        mock_get.side_effect = self._mock_listing_fetch(
            4,
            4,
            [
                {
                    "itemId": "v1|1|0",
                    "seller": {"username": "seller-a"},
                    "price": {"value": "10.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "itemId": "v1|2|0",
                    "seller": {"username": "seller-b"},
                    "price": {"value": "11.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "itemId": "v1|3|0",
                    "seller": {"username": "seller-c"},
                    "price": {"value": "12.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "itemId": "v1|4|0",
                    "seller": {"username": "seller-d"},
                    "price": {"value": "13.00"},
                    "buyingOptions": ["FIXED_PRICE"],
                },
            ],
        )

        provider = EbayBrowseMarketProvider()
        result = provider.fetch_listing_metrics("0813917020203")

        self.assertEqual(result["listing_depth_sampled"], 4)
        self.assertEqual(result["avg_stock_per_seller"], Decimal("40.75"))
        self.assertEqual(result["avg_listing_quantity"], Decimal("40.75"))
        self.assertEqual(result["bulk_listing_percent"], Decimal("50.00"))
        self.assertEqual(result["single_unit_listing_percent"], Decimal("50.00"))


class EbayCatalogClientTests(SimpleTestCase):

    def _mock_response(self, status_code=200, json_data=None):
        response = MagicMock()
        response.status_code = status_code
        response.json.return_value = json_data or {}
        response.raise_for_status.side_effect = None
        return response

    @patch("catalog.ebay.catalog_client.requests.get")
    @patch.dict(
        "os.environ",
        {"EBAY_USER_ACCESS_TOKEN": "user-token", "EBAY_ENV": "sandbox"},
        clear=True,
    )
    def test_fetch_reference_retail_price_from_catalog_aspect(self, mock_get):
        mock_get.side_effect = [
            self._mock_response(
                json_data={
                    "productSummaries": [{"epid": "12345"}],
                },
            ),
            self._mock_response(
                json_data={
                    "aspects": [
                        {
                            "localizedName": "MSRP",
                            "localizedValues": ["$249.99"],
                        },
                    ],
                },
            ),
        ]

        from catalog.ebay.catalog_client import EbayCatalogClient

        client = EbayCatalogClient("https://api.sandbox.ebay.com")
        price, source = client.fetch_reference_retail_price("0813917020203")

        self.assertEqual(price, Decimal("249.99"))
        self.assertEqual(source, "catalog_aspect")
        self.assertEqual(mock_get.call_count, 2)

    @patch.dict("os.environ", {}, clear=True)
    def test_fetch_reference_retail_price_without_user_token(self):
        from catalog.ebay.catalog_client import EbayCatalogClient

        client = EbayCatalogClient("https://api.sandbox.ebay.com")
        price, source = client.fetch_reference_retail_price("0813917020203")

        self.assertIsNone(price)
        self.assertEqual(source, "")


class MarketSnapshotServiceTests(TestCase):

    def setUp(self):
        self.product = Product.objects.create(title="Nest Thermostat")
        ProductIdentifier.objects.create(
            product=self.product,
            identifier_type=IdentifierType.UPC,
            value="0813917020203",
            source="test",
        )
        self.service = MarketSnapshotService()

    @patch.object(EbayBrowseMarketProvider, "fetch_listing_metrics")
    def test_snapshot_product_persists_marketplace_specific_metrics(self, mock_fetch):
        mock_fetch.return_value = {
            "success": True,
            "marketplace": Marketplace.EBAY,
            "total_listings_count": 50,
            "unique_sellers_count": 2,
            "listings_sampled": 50,
            "lowest_active_price": Decimal("30.00"),
            "reference_retail_price": Decimal("100.00"),
            "reference_retail_source": "catalog_aspect",
            "top_listings_watch_count": 30,
            "watch_listings_sampled": 3,
            "competitor_paid_shipping_percent": Decimal("80.00"),
            "competitor_free_shipping_percent": Decimal("20.00"),
            "shipping_listings_sampled": 5,
            "fixed_price_listing_percent": Decimal("90.00"),
            "auction_listing_percent": Decimal("10.00"),
            "listing_type_sampled": 10,
            "power_seller_listing_percent": Decimal("20.00"),
            "casual_seller_listing_percent": Decimal("60.00"),
            "power_seller_listings_sampled": 10,
            "top_listings_price_std_dev": Decimal("2.50"),
            "top_listings_price_mean": Decimal("50.00"),
            "top_listings_price_cluster_sampled": 15,
            "price_coefficient_of_variation": Decimal("5.00"),
            "generous_free_return_percent": Decimal("40.00"),
            "no_returns_percent": Decimal("20.00"),
            "return_policy_sampled": 10,
            "avg_listing_age_days": Decimal("20.00"),
            "stale_listing_percent": Decimal("40.00"),
            "availability_listings_sampled": 15,
            "fresh_listing_percent": Decimal("30.00"),
            "recent_listing_percent": Decimal("80.00"),
            "legacy_listing_percent": Decimal("90.00"),
            "fresh_to_legacy_ratio": Decimal("0.3333"),
            "velocity_listings_sampled": 20,
            "avg_competitor_title_length": Decimal("35.00"),
            "short_title_percent": Decimal("80.00"),
            "title_optimization_sampled": 10,
            "avg_competitor_image_count": Decimal("1.20"),
            "single_image_percent": Decimal("90.00"),
            "image_satiation_sampled": 10,
            "avg_min_delivery_days": Decimal("8.50"),
            "fast_handling_percent": Decimal("10.00"),
            "slow_shipping_percent": Decimal("90.00"),
            "shipping_window_sampled": 10,
            "avg_stock_per_seller": Decimal("40.00"),
            "avg_listing_quantity": Decimal("40.00"),
            "bulk_listing_percent": Decimal("50.00"),
            "single_unit_listing_percent": Decimal("20.00"),
            "listing_depth_sampled": 10,
            "filters_hash": "abc123",
        }

        snapshot = self.service.snapshot_product(self.product, marketplace=Marketplace.EBAY)

        self.assertEqual(ProductMarketSnapshot.objects.count(), 1)
        self.assertEqual(snapshot.marketplace, Marketplace.EBAY)
        self.assertEqual(snapshot.total_listings_count, 50)
        self.assertEqual(snapshot.unique_sellers_count, 2)
        self.assertEqual(snapshot.competition_concentration_index, Decimal("25.0000"))
        self.assertEqual(snapshot.lowest_active_price, Decimal("30.00"))
        self.assertEqual(snapshot.reference_retail_price, Decimal("100.00"))
        self.assertEqual(snapshot.reference_retail_source, "catalog_aspect")
        self.assertEqual(snapshot.ebay_price_delta_percent, Decimal("70.00"))
        self.assertEqual(snapshot.top_listings_watch_count, 30)
        self.assertEqual(snapshot.watch_listings_sampled, 3)
        self.assertEqual(snapshot.watch_attention_boost, Decimal("1.0000"))
        self.assertEqual(snapshot.competitor_paid_shipping_percent, Decimal("80.00"))
        self.assertEqual(snapshot.competitor_free_shipping_percent, Decimal("20.00"))
        self.assertEqual(snapshot.shipping_listings_sampled, 5)
        self.assertEqual(snapshot.shipping_competitive_edge, Decimal("0.8000"))
        self.assertEqual(snapshot.fixed_price_listing_percent, Decimal("90.00"))
        self.assertEqual(snapshot.auction_listing_percent, Decimal("10.00"))
        self.assertEqual(snapshot.listing_type_sampled, 10)
        self.assertEqual(snapshot.listing_type_stability, Decimal("0.9000"))
        self.assertEqual(snapshot.auction_instability_penalty, Decimal("0.2000"))
        self.assertEqual(snapshot.power_seller_listing_percent, Decimal("20.00"))
        self.assertEqual(snapshot.casual_seller_listing_percent, Decimal("60.00"))
        self.assertEqual(snapshot.power_seller_listings_sampled, 10)
        self.assertEqual(snapshot.power_seller_dominance_penalty, Decimal("0.2000"))
        self.assertEqual(snapshot.casual_seller_opportunity, Decimal("0.6000"))
        self.assertEqual(snapshot.top_listings_price_std_dev, Decimal("2.50"))
        self.assertEqual(snapshot.top_listings_price_mean, Decimal("50.00"))
        self.assertEqual(snapshot.top_listings_price_cluster_sampled, 15)
        self.assertEqual(snapshot.price_coefficient_of_variation, Decimal("5.00"))
        self.assertEqual(snapshot.price_cluster_tightness, Decimal("1.0000"))
        self.assertEqual(snapshot.price_dispersion_penalty, Decimal("0"))
        self.assertEqual(snapshot.generous_free_return_percent, Decimal("40.00"))
        self.assertEqual(snapshot.no_returns_percent, Decimal("20.00"))
        self.assertEqual(snapshot.return_policy_sampled, 10)
        self.assertEqual(snapshot.return_match_pressure, Decimal("0.4000"))
        self.assertEqual(snapshot.return_category_risk_penalty, Decimal("0.4000"))
        self.assertEqual(snapshot.avg_listing_age_days, Decimal("20.00"))
        self.assertEqual(snapshot.stale_listing_percent, Decimal("40.00"))
        self.assertEqual(snapshot.availability_listings_sampled, 15)
        self.assertEqual(snapshot.listing_stagnation_penalty, Decimal("0.5000"))
        self.assertEqual(snapshot.listing_turnover_boost, Decimal("0.8696"))
        self.assertEqual(snapshot.fresh_listing_percent, Decimal("30.00"))
        self.assertEqual(snapshot.recent_listing_percent, Decimal("80.00"))
        self.assertEqual(snapshot.legacy_listing_percent, Decimal("90.00"))
        self.assertEqual(snapshot.fresh_to_legacy_ratio, Decimal("0.3333"))
        self.assertEqual(snapshot.velocity_listings_sampled, 20)
        self.assertEqual(snapshot.listing_velocity_boost, Decimal("1.0000"))
        self.assertEqual(snapshot.legacy_inventory_penalty, Decimal("1.0000"))
        self.assertEqual(snapshot.avg_competitor_title_length, Decimal("35.00"))
        self.assertEqual(snapshot.short_title_percent, Decimal("80.00"))
        self.assertEqual(snapshot.title_optimization_sampled, 10)
        self.assertEqual(snapshot.title_optimization_boost, Decimal("1.0000"))
        self.assertEqual(snapshot.avg_competitor_image_count, Decimal("1.20"))
        self.assertEqual(snapshot.single_image_percent, Decimal("90.00"))
        self.assertEqual(snapshot.image_satiation_sampled, 10)
        self.assertEqual(snapshot.visual_trust_gap_boost, Decimal("1.0000"))
        self.assertEqual(snapshot.avg_min_delivery_days, Decimal("8.50"))
        self.assertEqual(snapshot.fast_handling_percent, Decimal("10.00"))
        self.assertEqual(snapshot.slow_shipping_percent, Decimal("90.00"))
        self.assertEqual(snapshot.shipping_window_sampled, 10)
        self.assertEqual(snapshot.shipping_window_opportunity_boost, Decimal("1.0000"))
        self.assertEqual(snapshot.avg_stock_per_seller, Decimal("40.00"))
        self.assertEqual(snapshot.avg_listing_quantity, Decimal("40.00"))
        self.assertEqual(snapshot.bulk_listing_percent, Decimal("50.00"))
        self.assertEqual(snapshot.single_unit_listing_percent, Decimal("20.00"))
        self.assertEqual(snapshot.listing_depth_sampled, 10)
        self.assertEqual(snapshot.liquidation_saturation_penalty, Decimal("1.0000"))

    @patch.object(EbayBrowseMarketProvider, "fetch_listing_metrics")
    def test_snapshot_product_returns_none_when_fetch_fails(self, mock_fetch):
        mock_fetch.return_value = {
            "success": False,
            "marketplace": Marketplace.EBAY,
            "reason": "REQUEST_FAILED",
        }

        snapshot = self.service.snapshot_product(self.product)

        self.assertIsNone(snapshot)
        self.assertEqual(ProductMarketSnapshot.objects.count(), 0)


class DataIntegrityTests(TestCase):

    def setUp(self):
        self.product = Product.objects.create(
            title="Test Product",
            brand="Acme",
            manufacturer="Acme Corp",
            model="X100",
        )
        ProductIdentifier.objects.create(
            product=self.product,
            identifier_type=IdentifierType.UPC,
            value="012345678905",
            source="test",
        )
        ProductIdentifier.objects.create(
            product=self.product,
            identifier_type=IdentifierType.MPN,
            value="X100-MPN",
            source="import",
        )

    def test_data_integrity_multiplier_max_when_fully_mapped(self):
        batch = CatalogBatch.objects.create(
            source_distributor="Test Supplier",
            source_file="test.csv",
        )
        raw_item = RawCatalogItem.objects.create(
            catalog_batch=batch,
            raw_title="Manifest Title",
        )
        CatalogItemIdentifier.objects.create(
            catalog_item=raw_item,
            identifier_type=IdentifierType.UPC,
            value="012345678905",
        )

        self.assertEqual(
            data_integrity_multiplier(self.product, raw_item=raw_item),
            Decimal("1.15"),
        )

    def test_data_integrity_multiplier_minimum_without_identifiers(self):
        sparse_product = Product.objects.create(title="Sparse Product")

        self.assertEqual(
            data_integrity_multiplier(sparse_product),
            Decimal("0.80"),
        )

    def test_assess_identifier_coverage_uses_manifest_mpn_fallback(self):
        batch = CatalogBatch.objects.create(
            source_distributor="Test Supplier",
            source_file="test.csv",
        )
        raw_item = RawCatalogItem.objects.create(
            catalog_batch=batch,
            raw_title="Manifest Title",
        )
        CatalogItemIdentifier.objects.create(
            catalog_item=raw_item,
            identifier_type=IdentifierType.MPN,
            value="MANIFEST-MPN",
        )

        product = Product.objects.create(title="Brand Only", brand="Acme")
        coverage = assess_identifier_coverage(product, raw_item=raw_item)

        self.assertFalse(coverage["gtin"])
        self.assertTrue(coverage["mpn"])
        self.assertTrue(coverage["brand"])


class ItemScoreTests(SimpleTestCase):

    def _snapshot(self, **overrides):
        defaults = {
            "id": 1,
            "watch_attention_boost": None,
            "shipping_competitive_edge": None,
            "casual_seller_opportunity": None,
            "listing_type_stability": None,
            "listing_turnover_boost": None,
            "listing_velocity_boost": None,
            "price_cluster_tightness": None,
            "title_optimization_boost": None,
            "visual_trust_gap_boost": None,
            "shipping_window_opportunity_boost": None,
            "competition_concentration_index": Decimal("25"),
            "auction_instability_penalty": None,
            "power_seller_dominance_penalty": None,
            "listing_stagnation_penalty": None,
            "legacy_inventory_penalty": None,
            "liquidation_saturation_penalty": None,
            "return_category_risk_penalty": None,
            "return_match_pressure": None,
            "price_dispersion_penalty": None,
            "reference_retail_price": Decimal("100"),
            "lowest_active_price": Decimal("30"),
            "competitor_free_shipping_percent": Decimal("20"),
            "top_listings_watch_count": None,
            "total_listings_count": None,
            "ebay_price_delta_percent": None,
            "fresh_listing_percent": None,
        }
        defaults.update(overrides)
        return type("Snapshot", (), defaults)()

    def test_margin_points_from_cushion_tiers(self):
        self.assertEqual(margin_points_from_cushion(Decimal("35")), Decimal("20"))
        self.assertEqual(margin_points_from_cushion(Decimal("20")), Decimal("10"))
        self.assertEqual(margin_points_from_cushion(Decimal("5")), Decimal("0"))
        self.assertEqual(margin_points_from_cushion(Decimal("-10")), Decimal("-10"))
        self.assertEqual(margin_points_from_cushion(Decimal("-20")), Decimal("-25"))

    def test_opportunity_points_caps_at_max(self):
        snapshot = self._snapshot(
            watch_attention_boost=Decimal("1"),
            shipping_competitive_edge=Decimal("1"),
            casual_seller_opportunity=Decimal("1"),
            listing_type_stability=Decimal("1"),
            listing_turnover_boost=Decimal("1"),
            listing_velocity_boost=Decimal("1"),
            price_cluster_tightness=Decimal("1"),
            title_optimization_boost=Decimal("1"),
            visual_trust_gap_boost=Decimal("1"),
            shipping_window_opportunity_boost=Decimal("1"),
            top_listings_watch_count=100,
            total_listings_count=30,
            ebay_price_delta_percent=Decimal("0"),
            fresh_listing_percent=Decimal("100"),
        )

        self.assertEqual(opportunity_points(snapshot), MAX_OPPORTUNITY_POINTS)

    def test_score_catalog_item_applies_integrity_multiplier(self):
        product = type("Product", (), {"id": 10, "data_integrity_multiplier": Decimal("0.85")})()
        catalog_item = type(
            "CatalogItem",
            (),
            {
                "id": 5,
                "product": product,
                "supplier_unit_cost": Decimal("25"),
                "weight_lbs": None,
            },
        )()
        snapshot = self._snapshot(competitor_free_shipping_percent=None)

        result = score_catalog_item(catalog_item, snapshot)

        self.assertEqual(result["raw_score"], BASE_SCORE)
        self.assertEqual(result["adjusted_score"], Decimal("42.50"))
        self.assertEqual(result["data_integrity_multiplier"], Decimal("0.85"))

    def test_score_catalog_item_penalizes_fragmented_market(self):
        product = type("Product", (), {"id": 10, "data_integrity_multiplier": Decimal("1")})()
        catalog_item = type(
            "CatalogItem",
            (),
            {
                "id": 5,
                "product": product,
                "supplier_unit_cost": Decimal("40"),
                "weight_lbs": None,
            },
        )()
        consolidated = score_catalog_item(
            catalog_item,
            self._snapshot(competition_concentration_index=Decimal("25")),
        )
        fragmented = score_catalog_item(
            catalog_item,
            self._snapshot(competition_concentration_index=Decimal("1")),
        )

        self.assertLess(fragmented["raw_score"], consolidated["raw_score"])


class DlSafeMetricTests(SimpleTestCase):

    def test_shipping_margin_pressure_none_without_weight(self):
        self.assertIsNone(
            shipping_margin_pressure(None, Decimal("80")),
        )

    def test_shipping_margin_pressure_scales_with_weight(self):
        self.assertEqual(
            shipping_margin_pressure(Decimal("20"), Decimal("80")),
            Decimal("1.0000"),
        )
        light = shipping_margin_pressure(Decimal("2"), Decimal("80"))
        self.assertEqual(light, Decimal("0.4000"))

    def test_demand_density_boost(self):
        self.assertIsNone(demand_density_boost(None, 10))
        self.assertIsNone(demand_density_boost(10, 0))
        self.assertEqual(demand_density_boost(50, 10), Decimal("1.0000"))
        self.assertEqual(demand_density_boost(10, 10), Decimal("0.2000"))

    def test_price_retention_boost(self):
        self.assertIsNone(price_retention_boost(None))
        self.assertEqual(price_retention_boost(Decimal("0")), Decimal("1.0000"))
        self.assertEqual(price_retention_boost(Decimal("-5")), Decimal("1.0000"))
        self.assertEqual(price_retention_boost(Decimal("80")), Decimal("0"))
        self.assertEqual(price_retention_boost(Decimal("40")), Decimal("0.5000"))

    def test_market_liquidity_boost(self):
        self.assertIsNone(market_liquidity_boost(0))
        self.assertIsNone(market_liquidity_boost(None))
        self.assertEqual(market_liquidity_boost(3), Decimal("0"))
        self.assertEqual(market_liquidity_boost(25), Decimal("1.0000"))
        self.assertEqual(market_liquidity_boost(14), Decimal("0.5000"))

    def test_fresh_market_boost(self):
        self.assertIsNone(fresh_market_boost(None))
        self.assertEqual(fresh_market_boost(Decimal("0")), Decimal("0.0000"))
        self.assertEqual(fresh_market_boost(Decimal("50")), Decimal("0.5000"))
        self.assertEqual(fresh_market_boost(Decimal("100")), Decimal("1.0000"))


class LotScoringServiceTests(TestCase):

    def setUp(self):
        self.batch = CatalogBatch.objects.create(
            source_distributor="Test Supplier",
            source_file="test.csv",
        )
        self.product_a = Product.objects.create(
            title="Product A",
            data_integrity_multiplier=Decimal("1.00"),
        )
        self.product_b = Product.objects.create(
            title="Product B",
            data_integrity_multiplier=Decimal("1.00"),
        )
        self.item_a = RawCatalogItem.objects.create(
            catalog_batch=self.batch,
            product=self.product_a,
            raw_title="Item A",
            enrichment_status=EnrichmentStatus.MATCHED,
            supplier_unit_cost=Decimal("40"),
            quantity=2,
        )
        self.item_b = RawCatalogItem.objects.create(
            catalog_batch=self.batch,
            product=self.product_b,
            raw_title="Item B",
            enrichment_status=EnrichmentStatus.MATCHED,
            supplier_unit_cost=Decimal("40"),
            quantity=1,
        )
        self.snapshot_a = ProductMarketSnapshot.objects.create(
            product=self.product_a,
            marketplace=Marketplace.EBAY,
            fetched_at=timezone.now(),
            competition_concentration_index=Decimal("25"),
            reference_retail_price=Decimal("100"),
            lowest_active_price=Decimal("30"),
        )
        self.snapshot_b = ProductMarketSnapshot.objects.create(
            product=self.product_b,
            marketplace=Marketplace.EBAY,
            fetched_at=timezone.now(),
            competition_concentration_index=Decimal("25"),
            reference_retail_price=Decimal("100"),
            lowest_active_price=Decimal("30"),
        )
        self.service = LotScoringService()

    def test_score_item_returns_not_scorable_without_snapshot(self):
        product = Product.objects.create(title="No Snapshot")
        item = RawCatalogItem.objects.create(
            catalog_batch=self.batch,
            product=product,
            raw_title="Unsnapshotted",
            enrichment_status=EnrichmentStatus.MATCHED,
        )

        result = self.service.score_item(item)

        self.assertFalse(result["scorable"])
        self.assertEqual(result["reason"], "NO_MARKET_SNAPSHOT")

    def test_score_item_uses_latest_snapshot(self):
        self.snapshot_a.fetched_at = timezone.now() - timedelta(hours=1)
        self.snapshot_a.save(update_fields=["fetched_at"])
        newer_snapshot = ProductMarketSnapshot.objects.create(
            product=self.product_a,
            marketplace=Marketplace.EBAY,
            fetched_at=timezone.now(),
            competition_concentration_index=Decimal("1"),
            reference_retail_price=Decimal("100"),
            lowest_active_price=Decimal("30"),
        )

        result = self.service.score_item(self.item_a)

        self.assertTrue(result["scorable"])
        self.assertEqual(result["snapshot_id"], newer_snapshot.id)

    def test_score_item_fetches_snapshot_when_requested(self):
        product = Product.objects.create(title="Fetch Me")
        item = RawCatalogItem.objects.create(
            catalog_batch=self.batch,
            product=product,
            raw_title="Fetch",
            enrichment_status=EnrichmentStatus.MATCHED,
        )
        snapshot = ProductMarketSnapshot(
            product=product,
            marketplace=Marketplace.EBAY,
            fetched_at=timezone.now(),
            competition_concentration_index=Decimal("25"),
            reference_retail_price=Decimal("100"),
            lowest_active_price=Decimal("30"),
        )
        mock_snapshot_service = MagicMock(spec=MarketSnapshotService)
        mock_snapshot_service.snapshot_product.return_value = snapshot

        service = LotScoringService(snapshot_service=mock_snapshot_service)
        result = service.score_item(item, fetch_snapshot=True)

        self.assertTrue(result["scorable"])
        mock_snapshot_service.snapshot_product.assert_called_once_with(
            product,
            marketplace=Marketplace.EBAY,
        )

    def test_score_batch_quantity_weighted_lot_score(self):
        with patch(
            "catalog.services.lot_scoring.score_catalog_item",
            side_effect=[
                {"adjusted_score": Decimal("80"), "raw_score": Decimal("80")},
                {"adjusted_score": Decimal("60"), "raw_score": Decimal("60")},
            ],
        ):
            result = self.service.score_batch(self.batch)

        self.assertEqual(result["scorable_items"], 2)
        self.assertEqual(result["skipped_items"], 0)
        self.assertEqual(result["lot_score"], Decimal("73.33"))

    def test_score_batch_skips_unmatched_items(self):
        RawCatalogItem.objects.create(
            catalog_batch=self.batch,
            raw_title="Pending",
            enrichment_status=EnrichmentStatus.PENDING,
        )

        result = self.service.score_batch(self.batch)

        self.assertEqual(result["total_items"], 3)
        self.assertEqual(result["scorable_items"], 2)
        self.assertEqual(result["skipped_items"], 1)

    def test_score_lot_command_prints_summary(self):
        out = StringIO()
        call_command(
            "score_lot",
            "--batch-id",
            str(self.batch.id),
            stdout=out,
        )

        output = out.getvalue()
        self.assertIn(f"Batch ID: {self.batch.id}", output)
        self.assertIn("Lot score:", output)
        self.assertIn("Scorable items: 2 / 2", output)


class LotMetricsTests(TestCase):

    def setUp(self):
        self.batch = CatalogBatch.objects.create(
            source_distributor="Direct Liquidation",
            source_file="/data/manifests/direct_liquidation/888618.xlsx",
        )
        self.listing = SupplierListing.objects.create(
            supplier_key="direct_liquidation",
            external_id="888618",
            title="Sample lot",
            asking_price=Decimal("1000.00"),
            msrp=Decimal("5000.00"),
            units=10,
            last_fetched_at=timezone.now(),
            raw_data={
                "statistic": {
                    "US": {
                        "bid": {
                            "total": {
                                "max": {"price": 800, "qty": 1},
                            },
                        },
                    },
                },
            },
        )
        self.batch.supplier_listing = self.listing
        self.batch.save(update_fields=["supplier_listing"])

        self.product_a = Product.objects.create(
            title="Product A",
            data_integrity_multiplier=Decimal("1.00"),
        )
        self.product_b = Product.objects.create(
            title="Product B",
            data_integrity_multiplier=Decimal("0.80"),
        )
        self.item_a = RawCatalogItem.objects.create(
            catalog_batch=self.batch,
            product=self.product_a,
            raw_title="Item A",
            enrichment_status=EnrichmentStatus.MATCHED,
            quantity=2,
            raw_data={
                "Category": "Cameras",
                "RetailPrice": 100,
                "Extended RetailPrice": 200,
            },
        )
        self.item_b = RawCatalogItem.objects.create(
            catalog_batch=self.batch,
            product=self.product_b,
            raw_title="Item B",
            enrichment_status=EnrichmentStatus.MATCHED,
            quantity=1,
            raw_data={
                "Category": "Cameras",
                "RetailPrice": 50,
                "Extended RetailPrice": 50,
            },
        )
        self.pending_item = RawCatalogItem.objects.create(
            catalog_batch=self.batch,
            raw_title="Pending",
            enrichment_status=EnrichmentStatus.PENDING,
            quantity=3,
            raw_data={"Category": "Accessories", "RetailPrice": 20},
        )

    def test_manifest_line_retail_total_prefers_extended_retail(self):
        total = manifest_line_retail_total(self.item_a)

        self.assertEqual(total, Decimal("200"))

    def test_compute_lot_metrics_combines_supplier_manifest_and_item_scores(self):
        item_results = [
            {
                "scorable": True,
                "quantity": 2,
                "product_id": self.product_a.id,
                "adjusted_score": Decimal("80"),
                "data_integrity_multiplier": Decimal("1.00"),
                "components": {
                    "wholesale_cushion_percent": Decimal("20"),
                    "competition_penalty": Decimal("0.25"),
                },
                "snapshot_metrics": {
                    "lowest_active_price": Decimal("90"),
                    "liquidation_saturation_penalty": Decimal("0.10"),
                },
            },
            {
                "scorable": True,
                "quantity": 1,
                "product_id": self.product_b.id,
                "adjusted_score": Decimal("60"),
                "data_integrity_multiplier": Decimal("0.80"),
                "components": {
                    "wholesale_cushion_percent": Decimal("10"),
                    "competition_penalty": Decimal("0.50"),
                },
                "snapshot_metrics": {
                    "lowest_active_price": Decimal("40"),
                    "liquidation_saturation_penalty": Decimal("0.30"),
                },
            },
            {
                "scorable": False,
                "reason": "ENRICHMENT_PENDING",
                "catalog_item_id": self.pending_item.id,
            },
        ]

        metrics = compute_lot_metrics(
            catalog_items=list(self.batch.items.order_by("id")),
            item_results=item_results,
            supplier_listing=self.listing,
        )

        self.assertEqual(metrics["manifest_retail_total"], Decimal("310.00"))
        self.assertEqual(metrics["estimated_ebay_resale_total"], Decimal("220.00"))
        self.assertEqual(metrics["estimated_gross_profit"], Decimal("-780.00"))
        self.assertEqual(metrics["asking_price_to_retail_ratio"], Decimal("3.2258"))
        self.assertEqual(metrics["supplier_msrp_discount_percent"], Decimal("80.00"))
        self.assertEqual(metrics["highest_offer_gap_percent"], Decimal("20.00"))
        self.assertEqual(metrics["scorable_unit_coverage_percent"], Decimal("50.00"))
        self.assertEqual(metrics["scorable_line_coverage_percent"], Decimal("66.67"))
        self.assertEqual(metrics["weighted_avg_wholesale_cushion_percent"], Decimal("16.67"))
        self.assertEqual(metrics["weighted_avg_competition_penalty"], Decimal("0.33"))
        self.assertEqual(metrics["weighted_avg_data_integrity_multiplier"], Decimal("0.93"))
        self.assertEqual(metrics["unique_product_count"], 2)
        self.assertEqual(metrics["category_concentration_index"], Decimal("0.5000"))
        self.assertIsNotNone(metrics["composite_lot_score"])

    def test_market_retail_total_backs_ask_ratio_without_manifest_retail(self):
        dl_batch = CatalogBatch.objects.create(
            source_distributor="Direct Liquidation",
            source_file="dl_no_retail.xlsx",
        )
        # DL manifests omit per-line retail.
        item = RawCatalogItem.objects.create(
            catalog_batch=dl_batch,
            product=self.product_a,
            raw_title="DL Item",
            enrichment_status=EnrichmentStatus.MATCHED,
            quantity=2,
            raw_data={"Category": "Cameras"},
        )
        item_results = [
            {
                "scorable": True,
                "quantity": item.quantity,
                "product_id": self.product_a.id,
                "adjusted_score": Decimal("80"),
                "data_integrity_multiplier": Decimal("1.00"),
                "components": {},
                "snapshot_metrics": {
                    "lowest_active_price": Decimal("90"),
                    "reference_retail_price": Decimal("250"),
                    "liquidation_saturation_penalty": Decimal("0.10"),
                },
            },
        ]

        metrics = compute_lot_metrics(
            catalog_items=[item],
            item_results=item_results,
            supplier_listing=self.listing,
        )

        self.assertIsNone(metrics["manifest_retail_total"])
        self.assertEqual(metrics["market_retail_total"], Decimal("500.00"))
        # asking_price 1000 / market retail 500 = 2.0
        self.assertEqual(metrics["asking_price_to_retail_ratio"], Decimal("2.0000"))

    def test_score_batch_includes_lot_metrics(self):
        ProductMarketSnapshot.objects.create(
            product=self.product_a,
            marketplace=Marketplace.EBAY,
            fetched_at=timezone.now(),
            competition_concentration_index=Decimal("25"),
            reference_retail_price=Decimal("100"),
            lowest_active_price=Decimal("90"),
            liquidation_saturation_penalty=Decimal("0.10"),
        )
        ProductMarketSnapshot.objects.create(
            product=self.product_b,
            marketplace=Marketplace.EBAY,
            fetched_at=timezone.now(),
            competition_concentration_index=Decimal("25"),
            reference_retail_price=Decimal("100"),
            lowest_active_price=Decimal("40"),
            liquidation_saturation_penalty=Decimal("0.30"),
        )

        result = LotScoringService().score_batch(self.batch)

        self.assertIn("lot_metrics", result)
        self.assertEqual(result["supplier_listing_id"], self.listing.id)
        self.assertIsNotNone(result["lot_metrics"]["manifest_retail_total"])
        self.assertIsNotNone(result["lot_metrics"]["estimated_ebay_resale_total"])
        self.assertIsNotNone(result["lot_metrics"]["composite_lot_score"])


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
        self.assertEqual(product.data_integrity_multiplier, Decimal("1.15"))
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

    def test_enrich_item_links_existing_product_without_api_call(self):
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

        with patch.object(self.service, "lookup_by_upc") as mock_lookup:
            result = self.service.enrich_item(self.item)

        result.refresh_from_db()
        existing.refresh_from_db()

        mock_lookup.assert_not_called()
        self.assertEqual(Product.objects.count(), 1)
        self.assertEqual(result.product, existing)
        self.assertEqual(existing.title, "Old Title")
        self.assertEqual(existing.brand, "Old Brand")
        self.assertEqual(result.enrichment_status, EnrichmentStatus.MATCHED)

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
        self.assertEqual(result.enrichment_error, "ValueError: bad product data")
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
        self.assertEqual(result.enrichment_error, "RuntimeError: lookup failed")
        self.assertTrue(
            any("Enrichment failed" in message for message in logs.output),
        )

    def test_enrich_item_clears_error_after_successful_retry(self):
        self.item.enrichment_status = EnrichmentStatus.ERROR
        self.item.enrichment_error = "RuntimeError: lookup failed"
        self.item.save(update_fields=["enrichment_status", "enrichment_error"])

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
            result = self.service.enrich_item(self.item)

        result.refresh_from_db()
        self.assertEqual(result.enrichment_status, EnrichmentStatus.MATCHED)
        self.assertIsNone(result.enrichment_error)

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
        self.assertEqual(results["skipped"], 0)
        self.assertEqual(len(results["items"]), 2)

    def test_enrich_items_skips_already_matched(self):
        self.item.enrichment_status = EnrichmentStatus.MATCHED
        self.item.save(update_fields=["enrichment_status"])

        with patch.object(self.service, "lookup_by_upc") as mock_lookup:
            results = self.service.enrich_items([self.item])

        mock_lookup.assert_not_called()
        self.assertEqual(results["skipped"], 1)
        self.assertEqual(results["matched"], 0)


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


class CatalogBatchListViewTests(TestCase):

    def test_batch_list_renders_empty_state(self):
        response = self.client.get(reverse("catalog:batch_list"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "No catalog batches yet")

    def test_batch_list_shows_supplier_counts_and_enrichment(self):
        batch = CatalogBatch.objects.create(
            source_distributor="Direct Liquidation",
            source_file="/data/manifests/direct_liquidation/direct_liquidation_0001.xlsx",
        )
        RawCatalogItem.objects.create(
            catalog_batch=batch,
            raw_title="Matched item",
            enrichment_status=EnrichmentStatus.MATCHED,
        )
        RawCatalogItem.objects.create(
            catalog_batch=batch,
            raw_title="Pending item",
            enrichment_status=EnrichmentStatus.PENDING,
        )

        response = self.client.get(reverse("catalog:batch_list"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Direct Liquidation")
        self.assertContains(response, "direct_liquidation_0001.xlsx")
        self.assertContains(response, "1 / 2")
        self.assertNotContains(response, "No catalog batches yet")
        self.assertContains(response, reverse("catalog:batch_detail", args=[batch.id]))


class CatalogBatchDetailViewTests(TestCase):

    def setUp(self):
        self.batch = CatalogBatch.objects.create(
            source_distributor="Direct Liquidation",
            source_file="/data/manifests/direct_liquidation/direct_liquidation_0001.xlsx",
        )
        self.product = Product.objects.create(title="Wyze Cam OG")
        self.matched_item = RawCatalogItem.objects.create(
            catalog_batch=self.batch,
            product=self.product,
            raw_title="Wyze Cam OG",
            manufacturer="Wyze",
            quantity=2,
            enrichment_status=EnrichmentStatus.MATCHED,
        )
        self.pending_item = RawCatalogItem.objects.create(
            catalog_batch=self.batch,
            raw_title="Pending Camera",
            enrichment_status=EnrichmentStatus.PENDING,
        )
        self.not_found_item = RawCatalogItem.objects.create(
            catalog_batch=self.batch,
            raw_title="Missing Product",
            enrichment_status=EnrichmentStatus.NOT_FOUND,
        )
        CatalogItemIdentifier.objects.create(
            catalog_item=self.matched_item,
            identifier_type=IdentifierType.UPC,
            value="810083471860",
        )
        ProductIdentifier.objects.create(
            product=self.product,
            identifier_type=IdentifierType.UPC,
            value="810083471860",
        )

    def test_batch_detail_shows_summary_and_items(self):
        url = reverse("catalog:batch_detail", args=[self.batch.id])
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Direct Liquidation")
        self.assertContains(response, "direct_liquidation_0001.xlsx")
        self.assertContains(response, "Total items")
        self.assertContains(response, "Matched")
        self.assertContains(response, "Pending")
        self.assertContains(response, "Not found")
        self.assertContains(response, "Wyze Cam OG")
        self.assertContains(response, "Pending Camera")
        self.assertContains(response, "Missing Product")
        self.assertContains(response, "810083471860")
        self.assertContains(response, "batch-enrich-config")
        self.assertContains(response, "select-all-items")
        self.assertContains(response, "item-select")
        self.assertContains(response, "Enrich all pending")
        self.assertContains(response, "View JSON")
        self.assertContains(response, "Lot score")
        self.assertContains(response, "Score lot")
        self.assertContains(response, "eBay market data")
        self.assertContains(response, "Fetch eBay snapshots")
        self.assertContains(
            response,
            reverse("catalog:item_detail", args=[self.batch.id, self.matched_item.id]),
        )
        self.assertContains(response, "View details")

    def test_batch_detail_shows_refresh_label_when_snapshots_exist(self):
        ProductMarketSnapshot.objects.create(
            product=self.product,
            marketplace=Marketplace.EBAY,
            fetched_at=timezone.now(),
            competition_concentration_index=Decimal("25"),
            reference_retail_price=Decimal("100"),
            lowest_active_price=Decimal("30"),
        )

        response = self.client.get(reverse("catalog:batch_detail", args=[self.batch.id]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Refresh eBay snapshots")
        self.assertContains(response, 'id="snapshotted-products-count">1</span>')

    def test_batch_detail_shows_lot_score_empty_state_without_snapshots(self):
        response = self.client.get(reverse("catalog:batch_detail", args=[self.batch.id]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Lot score")
        self.assertContains(response, "No scorable items yet")
        self.assertContains(response, "score-lot-btn")

    def test_batch_detail_score_button_enabled_with_matched_items(self):
        ProductMarketSnapshot.objects.create(
            product=self.product,
            marketplace=Marketplace.EBAY,
            fetched_at=timezone.now(),
            competition_concentration_index=Decimal("25"),
            reference_retail_price=Decimal("100"),
            lowest_active_price=Decimal("30"),
        )

        response = self.client.get(reverse("catalog:batch_detail", args=[self.batch.id]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="score-lot-btn"')
        self.assertNotContains(response, 'id="score-lot-btn" disabled')

    def test_batch_detail_shows_persisted_lot_score_without_clicking(self):
        ProductMarketSnapshot.objects.create(
            product=self.product,
            marketplace=Marketplace.EBAY,
            fetched_at=timezone.now(),
            competition_concentration_index=Decimal("25"),
            reference_retail_price=Decimal("100"),
            lowest_active_price=Decimal("30"),
        )
        LotScoringService().score_and_persist_batch(self.batch)

        response = self.client.get(reverse("catalog:batch_detail", args=[self.batch.id]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Composite lot score")
        self.assertContains(response, "Last scored")
        self.assertContains(response, "Rescore lot")
        self.assertContains(response, "Show all metrics")
        self.assertNotContains(response, "No scorable items yet")

    def test_batch_detail_returns_404_for_missing_batch(self):
        response = self.client.get(reverse("catalog:batch_detail", args=[99999]))

        self.assertEqual(response.status_code, 404)

    def test_batch_detail_shows_supplier_listing_summary(self):
        listing = SupplierListing.objects.create(
            supplier_key="direct_liquidation",
            external_id="944887",
            title="Truckload 15 Pallets - 190 Pcs - LED & LCD",
            asking_price=Decimal("4750.00"),
            units=190,
            condition="Damaged / Missing Parts",
            package_count=15,
            package_type="Pallet",
            listing_url="https://www.directliquidation.com/p/944887/",
            last_fetched_at=timezone.now(),
            raw_data={
                "statistic": {
                    "US": {
                        "bid": {
                            "total": {
                                "max": {"price": 2400, "qty": 1},
                            },
                        },
                    },
                },
            },
        )
        self.batch.supplier_listing = listing
        self.batch.save(update_fields=["supplier_listing"])

        response = self.client.get(reverse("catalog:batch_detail", args=[self.batch.id]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Supplier listing")
        self.assertContains(response, "Ask price")
        self.assertContains(response, "$4750.00")
        self.assertContains(response, "Highest offer")
        self.assertContains(response, "$2400.00")
        self.assertContains(response, "15 Pallets")
        self.assertContains(response, "Damaged / Missing Parts")
        self.assertContains(response, "View on supplier site")

    def test_batch_detail_hides_listing_summary_without_supplier_listing(self):
        response = self.client.get(reverse("catalog:batch_detail", args=[self.batch.id]))

        self.assertNotContains(response, "Supplier listing")
        self.assertNotContains(response, "Highest offer")


class SupplierListingSummaryTests(SimpleTestCase):

    def test_direct_liquidation_extracts_highest_offer_from_raw_data(self):
        listing = SupplierListing(
            supplier_key="direct_liquidation",
            external_id="944887",
            title="Sample lot",
            asking_price=Decimal("4750.00"),
            condition="Damaged / Missing Parts",
            package_count=15,
            package_type="Pallet",
            last_fetched_at=timezone.now(),
            raw_data={
                "statistic": {
                    "US": {
                        "bid": {
                            "total": {
                                "max": {"price": 2400, "qty": 1},
                            },
                        },
                    },
                },
            },
        )

        summary = supplier_listing_summary(listing)

        self.assertEqual(summary["asking_price"], Decimal("4750.00"))
        self.assertEqual(summary["highest_offer"], Decimal("2400"))
        self.assertEqual(summary["lot_size"], "15 Pallets")
        self.assertEqual(summary["condition"], "Damaged / Missing Parts")

    def test_direct_liquidation_omits_highest_offer_when_missing(self):
        listing = SupplierListing(
            supplier_key="direct_liquidation",
            external_id="888618",
            title="Sample lot",
            asking_price=Decimal("86.32"),
            package_count=1,
            package_type="Pallet",
            last_fetched_at=timezone.now(),
            raw_data={"statistic": {"US": {"bid": {"total": {"max": {"price": None}}}}}},
        )

        summary = supplier_listing_summary(listing)

        self.assertIsNone(summary["highest_offer"])

    def test_supplier_listing_summary_returns_none_without_listing(self):
        self.assertIsNone(supplier_listing_summary(None))


class BatchListingResolutionTests(TestCase):

    def setUp(self):
        self.listing = SupplierListing.objects.create(
            supplier_key="direct_liquidation",
            external_id="888618",
            title="Sample lot",
            asking_price=Decimal("86.32"),
            manifest_hash="abc123",
            last_fetched_at=timezone.now(),
        )
        self.batch = CatalogBatch.objects.create(
            source_distributor="Direct Liquidation",
            source_file="/data/manifests/direct_liquidation/888618.xlsx",
            file_hash="abc123",
        )

    def test_resolve_supplier_listing_by_manifest_hash(self):
        self.batch.source_file = "/data/manifests/direct_liquidation/manual_name.xlsx"
        self.batch.save(update_fields=["source_file"])

        resolved = resolve_supplier_listing_for_batch(self.batch)

        self.assertEqual(resolved, self.listing)

    def test_resolve_supplier_listing_by_external_id_filename(self):
        self.batch.file_hash = "different-hash"
        self.batch.save(update_fields=["file_hash"])

        resolved = resolve_supplier_listing_for_batch(self.batch)

        self.assertEqual(resolved, self.listing)

    def test_link_supplier_listing_for_batch_persists_fk(self):
        linked = link_supplier_listing_for_batch(self.batch)

        self.batch.refresh_from_db()
        self.assertEqual(linked, self.listing)
        self.assertEqual(self.batch.supplier_listing_id, self.listing.id)

    def test_batch_detail_auto_links_listing_from_manifest_filename(self):
        url = reverse("catalog:batch_detail", args=[self.batch.id])
        response = self.client.get(url)

        self.batch.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.batch.supplier_listing_id, self.listing.id)
        self.assertContains(response, "Supplier listing")
        self.assertContains(response, "$86.32")


class BatchScoreViewTests(TestCase):

    def setUp(self):
        self.batch = CatalogBatch.objects.create(
            source_distributor="Direct Liquidation",
            source_file="test.xlsx",
        )
        self.product = Product.objects.create(title="Wyze Cam OG")
        self.matched_item = RawCatalogItem.objects.create(
            catalog_batch=self.batch,
            product=self.product,
            raw_title="Wyze Cam OG",
            enrichment_status=EnrichmentStatus.MATCHED,
            quantity=2,
            raw_data={"RetailPrice": 100, "Extended RetailPrice": 200},
        )
        ProductMarketSnapshot.objects.create(
            product=self.product,
            marketplace=Marketplace.EBAY,
            fetched_at=timezone.now(),
            competition_concentration_index=Decimal("25"),
            reference_retail_price=Decimal("100"),
            lowest_active_price=Decimal("30"),
        )

    def test_batch_score_returns_summary_and_html(self):
        url = reverse("catalog:batch_score", args=[self.batch.id])
        response = self.client.post(
            url,
            data="{}",
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("results_html", data)
        self.assertIn("Composite lot score", data["results_html"])
        self.assertTrue(data["lot_score_summary"]["has_score"])
        self.assertEqual(data["scorable_items"], 1)
        self.assertEqual(CatalogBatchLotScore.objects.filter(batch=self.batch).count(), 1)

    @patch.object(LotScoringService, "score_and_persist_batch")
    def test_batch_score_does_not_fetch_snapshots(self, mock_score_batch):
        mock_score_batch.return_value = {
            "scorable_items": 1,
            "skipped_items": 0,
            "total_items": 1,
            "lot_score": Decimal("70"),
            "lot_metrics": {"composite_lot_score": Decimal("70")},
            "marketplace": Marketplace.EBAY,
            "lot_score_id": 99,
        }

        url = reverse("catalog:batch_score", args=[self.batch.id])
        self.client.post(url, data="{}", content_type="application/json")

        mock_score_batch.assert_called_once_with(
            self.batch,
            marketplace=Marketplace.EBAY,
            fetch_missing_snapshots=False,
        )


class BatchSnapshotStatusTests(TestCase):

    def setUp(self):
        self.batch = CatalogBatch.objects.create(
            source_distributor="Direct Liquidation",
            source_file="test.xlsx",
        )

    def test_batch_snapshot_status_without_matched_products(self):
        status = batch_snapshot_status(self.batch)

        self.assertFalse(status["enabled"])
        self.assertEqual(status["button_label"], "Fetch eBay snapshots")

    def test_batch_snapshot_status_shows_fetch_when_no_snapshots(self):
        product = Product.objects.create(title="Product A")
        ProductIdentifier.objects.create(
            product=product,
            identifier_type=IdentifierType.UPC,
            value="012345678905",
        )
        RawCatalogItem.objects.create(
            catalog_batch=self.batch,
            product=product,
            raw_title="Item A",
            enrichment_status=EnrichmentStatus.MATCHED,
        )

        status = batch_snapshot_status(self.batch)

        self.assertTrue(status["enabled"])
        self.assertEqual(status["button_label"], "Fetch eBay snapshots")
        self.assertFalse(status["refresh"])

    def test_batch_snapshot_status_shows_refresh_when_all_snapshotted(self):
        product = Product.objects.create(title="Product A")
        ProductIdentifier.objects.create(
            product=product,
            identifier_type=IdentifierType.UPC,
            value="012345678905",
        )
        RawCatalogItem.objects.create(
            catalog_batch=self.batch,
            product=product,
            raw_title="Item A",
            enrichment_status=EnrichmentStatus.MATCHED,
        )
        ProductMarketSnapshot.objects.create(
            product=product,
            marketplace=Marketplace.EBAY,
            fetched_at=timezone.now(),
        )

        status = batch_snapshot_status(self.batch)

        self.assertEqual(status["button_label"], "Refresh eBay snapshots")
        self.assertTrue(status["refresh"])


class BatchFetchSnapshotsViewTests(TestCase):

    def setUp(self):
        self.batch = CatalogBatch.objects.create(
            source_distributor="Direct Liquidation",
            source_file="test.xlsx",
        )
        self.product = Product.objects.create(title="Wyze Cam OG")
        ProductIdentifier.objects.create(
            product=self.product,
            identifier_type=IdentifierType.UPC,
            value="012345678905",
        )
        self.matched_item = RawCatalogItem.objects.create(
            catalog_batch=self.batch,
            product=self.product,
            raw_title="Wyze Cam OG",
            enrichment_status=EnrichmentStatus.MATCHED,
        )

    @patch.object(MarketSnapshotService, "fetch_batch_snapshots")
    def test_batch_fetch_snapshots_returns_updated_status(self, mock_fetch):
        mock_fetch.return_value = {
            "fetched": 1,
            "skipped": 0,
            "failed": 0,
            "total_products": 1,
            "marketplace": Marketplace.EBAY,
        }

        url = reverse("catalog:batch_fetch_snapshots", args=[self.batch.id])
        response = self.client.post(url, data="{}", content_type="application/json")

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["fetched"], 1)
        self.assertIn("snapshot_status", data)
        mock_fetch.assert_called_once_with(
            self.batch,
            marketplace=Marketplace.EBAY,
            refresh=False,
        )

    @patch.object(MarketSnapshotService, "fetch_batch_snapshots")
    def test_batch_fetch_snapshots_honors_refresh_flag(self, mock_fetch):
        mock_fetch.return_value = {
            "fetched": 1,
            "skipped": 0,
            "failed": 0,
            "total_products": 1,
            "marketplace": Marketplace.EBAY,
        }

        url = reverse("catalog:batch_fetch_snapshots", args=[self.batch.id])
        self.client.post(
            url,
            data='{"refresh": true}',
            content_type="application/json",
        )

        mock_fetch.assert_called_once_with(
            self.batch,
            marketplace=Marketplace.EBAY,
            refresh=True,
        )


class BatchEnrichViewTests(TestCase):

    def setUp(self):
        self.batch = CatalogBatch.objects.create(
            source_distributor="Direct Liquidation",
            source_file="test.xlsx",
        )
        self.matched_item = RawCatalogItem.objects.create(
            catalog_batch=self.batch,
            raw_title="Matched item",
            enrichment_status=EnrichmentStatus.MATCHED,
        )
        self.pending_item = RawCatalogItem.objects.create(
            catalog_batch=self.batch,
            raw_title="Pending item",
            enrichment_status=EnrichmentStatus.PENDING,
        )
        CatalogItemIdentifier.objects.create(
            catalog_item=self.pending_item,
            identifier_type=IdentifierType.UPC,
            value="012345678905",
        )

    @patch.object(ProductEnrichmentService, "lookup_by_upc")
    def test_enrich_all_skips_matched_items(self, mock_lookup):
        mock_lookup.return_value = {
            "success": True,
            "provider": "upcitemdb",
            "products": [{"upc_code": "012345678905", "title": "Lookup Title"}],
        }

        response = self.client.post(
            reverse("catalog:batch_enrich", args=[self.batch.id]),
            data="{}",
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["matched"], 1)
        self.assertEqual(mock_lookup.call_count, 1)
        self.pending_item.refresh_from_db()
        self.assertEqual(self.pending_item.enrichment_status, EnrichmentStatus.MATCHED)

    @patch.object(ProductEnrichmentService, "lookup_by_upc")
    def test_enrich_selected_can_reattempt_matched_items(self, mock_lookup):
        CatalogItemIdentifier.objects.create(
            catalog_item=self.matched_item,
            identifier_type=IdentifierType.UPC,
            value="012345678905",
        )
        mock_lookup.return_value = {
            "success": True,
            "provider": "upcitemdb",
            "products": [{"upc_code": "012345678905", "title": "Updated Title"}],
        }

        response = self.client.post(
            reverse("catalog:batch_enrich", args=[self.batch.id]),
            data='{"item_ids": [%d]}' % self.matched_item.id,
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(mock_lookup.call_count, 1)
        self.assertEqual(response.json()["matched"], 1)


class CatalogItemRawDataViewTests(TestCase):

    def setUp(self):
        self.batch = CatalogBatch.objects.create(
            source_distributor="Direct Liquidation",
            source_file="test.xlsx",
        )
        self.item = RawCatalogItem.objects.create(
            catalog_batch=self.batch,
            raw_title="Sample item",
            raw_data={"Title": "Sample item", "UPC": "123"},
        )

    def test_raw_data_returns_json_payload(self):
        url = reverse(
            "catalog:item_raw_data",
            args=[self.batch.id, self.item.id],
        )
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["raw_data"]["UPC"], "123")

    def test_raw_data_returns_null_when_missing(self):
        self.item.raw_data = None
        self.item.save(update_fields=["raw_data"])

        url = reverse(
            "catalog:item_raw_data",
            args=[self.batch.id, self.item.id],
        )
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["raw_data"])


class SandboxSnapshotWarningTests(TestCase):

    def setUp(self):
        self.batch = CatalogBatch.objects.create(
            source_distributor="Direct Liquidation",
            source_file="test.xlsx",
        )
        self.product = Product.objects.create(title="Wyze Cam OG")
        ProductIdentifier.objects.create(
            product=self.product,
            identifier_type=IdentifierType.UPC,
            value="012345678905",
        )
        RawCatalogItem.objects.create(
            catalog_batch=self.batch,
            product=self.product,
            raw_title="Wyze Cam OG",
            enrichment_status=EnrichmentStatus.MATCHED,
        )

    @patch.dict("os.environ", {"EBAY_ENV": "sandbox"}, clear=False)
    def test_batch_snapshot_status_warns_on_empty_snapshots_in_sandbox(self):
        ProductMarketSnapshot.objects.create(
            product=self.product,
            marketplace=Marketplace.EBAY,
            fetched_at=timezone.now(),
            total_listings_count=0,
        )

        status = batch_snapshot_status(self.batch)

        self.assertEqual(status["empty_snapshots"], 1)
        self.assertIsNotNone(status["warning"])
        self.assertEqual(status["warning"]["code"], "SANDBOX_EMPTY_SNAPSHOTS")

    @patch.dict("os.environ", {"EBAY_ENV": "production"}, clear=False)
    def test_batch_snapshot_status_skips_warning_in_production(self):
        ProductMarketSnapshot.objects.create(
            product=self.product,
            marketplace=Marketplace.EBAY,
            fetched_at=timezone.now(),
            total_listings_count=0,
        )

        status = batch_snapshot_status(self.batch)

        self.assertEqual(status["empty_snapshots"], 1)
        self.assertIsNone(status["warning"])

    @patch.dict("os.environ", {"EBAY_ENV": "sandbox"}, clear=False)
    @patch.object(MarketSnapshotService, "snapshot_product")
    def test_fetch_batch_snapshots_returns_sandbox_warning(self, mock_snapshot):
        mock_snapshot.return_value = ProductMarketSnapshot(
            product=self.product,
            marketplace=Marketplace.EBAY,
            fetched_at=timezone.now(),
            total_listings_count=0,
        )

        results = MarketSnapshotService().fetch_batch_snapshots(self.batch)

        self.assertEqual(results["empty_snapshots"], 1)
        self.assertEqual(len(results["warnings"]), 1)
        self.assertEqual(results["warnings"][0]["code"], "SANDBOX_EMPTY_SNAPSHOTS")

    @patch.dict("os.environ", {"EBAY_ENV": "sandbox"}, clear=False)
    def test_batch_detail_shows_sandbox_warning(self):
        ProductMarketSnapshot.objects.create(
            product=self.product,
            marketplace=Marketplace.EBAY,
            fetched_at=timezone.now(),
            total_listings_count=0,
        )

        url = reverse("catalog:batch_detail", args=[self.batch.id])
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "eBay sandbox often returns zero active listings")


class SeedDemoBatchCommandTests(TestCase):

    def test_seed_demo_batch_creates_linked_batch(self):
        call_command("seed_demo_batch")

        batch = CatalogBatch.objects.get(file_hash="seed_demo_batch_100000")
        self.assertEqual(batch.supplier_listing.external_id, "100000")
        self.assertEqual(batch.source_file, "100000.xlsx")
        self.assertEqual(batch.items.count(), 8)
        self.assertEqual(
            batch.items.filter(enrichment_status=EnrichmentStatus.MATCHED).count(),
            4,
        )
        self.assertEqual(ProductMarketSnapshot.objects.count(), 4)

    def test_seed_demo_batch_refuses_duplicate_without_force(self):
        call_command("seed_demo_batch")

        with self.assertRaises(CommandError):
            call_command("seed_demo_batch")

    def test_seed_demo_batch_force_recreates_batch(self):
        call_command("seed_demo_batch")
        first_id = CatalogBatch.objects.get(file_hash="seed_demo_batch_100000").id

        call_command("seed_demo_batch", force=True)
        second = CatalogBatch.objects.get(file_hash="seed_demo_batch_100000")

        self.assertNotEqual(first_id, second.id)
        self.assertEqual(
            CatalogBatch.objects.filter(file_hash="seed_demo_batch_100000").count(),
            1,
        )
        self.assertEqual(
            SupplierListing.objects.filter(
                supplier_key="direct_liquidation",
                external_id="100000",
            ).count(),
            1,
        )

    def test_seed_demo_batch_does_not_touch_real_listings(self):
        real_listing = SupplierListing.objects.create(
            supplier_key="direct_liquidation",
            external_id="888618",
            title="Real fetched lot",
            last_fetched_at=timezone.now(),
        )

        call_command("seed_demo_batch")

        real_listing.refresh_from_db()
        self.assertEqual(real_listing.title, "Real fetched lot")
        self.assertFalse(
            CatalogBatch.objects.filter(supplier_listing=real_listing).exists(),
        )

    def test_seed_demo_batch_force_clears_orphan_demo_products(self):
        orphan = Product.objects.create(title="Orphan demo product")
        ProductIdentifier.objects.create(
            product=orphan,
            identifier_type=IdentifierType.UPC,
            value="100000000001",
            source="seed_demo_batch",
        )

        call_command("seed_demo_batch", force=True)

        # The orphan product (and its identifier) is removed, and reseeding
        # recreates exactly one product for the demo UPC without duplicates.
        self.assertFalse(Product.objects.filter(id=orphan.id).exists())
        self.assertEqual(
            ProductIdentifier.objects.filter(value="100000000001").count(),
            1,
        )
        self.assertTrue(CatalogBatch.objects.filter(file_hash="seed_demo_batch_100000").exists())


class LotMetricHelpTests(TestCase):

    def test_serialize_lot_score_summary_includes_metric_help(self):
        from catalog.presentation import serialize_lot_score_summary

        summary = serialize_lot_score_summary(
            {
                "lot_score": Decimal("72.50"),
                "scorable_items": 2,
                "skipped_items": 0,
                "total_items": 2,
                "total_units": 5,
                "marketplace": "ebay",
                "lot_metrics": {
                    "composite_lot_score": Decimal("74.00"),
                    "manifest_retail_total": Decimal("500.00"),
                },
            },
        )

        composite = next(
            metric for metric in summary["summary_metrics"] if metric["field"] == "composite_lot_score"
        )
        manifest = next(
            metric for metric in summary["metrics"] if metric["field"] == "manifest_retail_total"
        )

        self.assertEqual(composite["help"]["title"], "Composite lot score")
        self.assertEqual(manifest["help"]["title"], "Manifest retail total")
        self.assertIn("json", composite["help"])

    def test_batch_detail_includes_metric_help_modal(self):
        batch = CatalogBatch.objects.create(
            source_distributor="Direct Liquidation",
            source_file="test.xlsx",
        )
        url = reverse("catalog:batch_detail", args=[batch.id])
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "metric-help-modal")


class CatalogItemDetailViewTests(TestCase):

    def setUp(self):
        self.batch = CatalogBatch.objects.create(
            source_distributor="Direct Liquidation",
            source_file="test.xlsx",
        )
        self.product = Product.objects.create(
            title="Wyze Cam OG",
            brand="Wyze",
            data_integrity_multiplier=Decimal("1.00"),
        )
        ProductIdentifier.objects.create(
            product=self.product,
            identifier_type=IdentifierType.UPC,
            value="810083471860",
        )
        self.item = RawCatalogItem.objects.create(
            catalog_batch=self.batch,
            product=self.product,
            raw_title="Wyze Cam OG",
            manufacturer="Wyze",
            quantity=2,
            supplier_unit_cost=Decimal("8.50"),
            weight_lbs=Decimal("1.25"),
            enrichment_status=EnrichmentStatus.MATCHED,
            raw_data={"RetailPrice": 35.98, "Extended RetailPrice": 71.96},
        )
        CatalogItemIdentifier.objects.create(
            catalog_item=self.item,
            identifier_type=IdentifierType.UPC,
            value="810083471860",
        )

    def test_item_detail_shows_manifest_and_product_info(self):
        url = reverse("catalog:item_detail", args=[self.batch.id, self.item.id])
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Wyze Cam OG")
        self.assertContains(response, "Manifest details")
        self.assertContains(response, "810083471860")
        self.assertContains(response, "$71.96")
        self.assertContains(response, reverse("catalog:batch_detail", args=[self.batch.id]))

    def test_item_detail_shows_score_when_snapshot_exists(self):
        ProductMarketSnapshot.objects.create(
            product=self.product,
            marketplace=Marketplace.EBAY,
            fetched_at=timezone.now(),
            total_listings_count=12,
            unique_sellers_count=4,
            competition_concentration_index=Decimal("25"),
            reference_retail_price=Decimal("100"),
            lowest_active_price=Decimal("30"),
        )

        url = reverse("catalog:item_detail", args=[self.batch.id, self.item.id])
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Adjusted score")
        self.assertContains(response, "Score breakdown")
        self.assertContains(response, "Opportunity points")
        self.assertContains(response, "$60.00")
        self.assertContains(response, "Active listings")
        self.assertContains(response, "Click for details")
        self.assertContains(response, "metric-help-modal")

    def test_item_detail_shows_unscorable_message_for_pending_item(self):
        pending = RawCatalogItem.objects.create(
            catalog_batch=self.batch,
            raw_title="Pending item",
            enrichment_status=EnrichmentStatus.PENDING,
        )

        url = reverse("catalog:item_detail", args=[self.batch.id, pending.id])
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Enrich this item before scoring")

    def test_item_detail_returns_404_for_wrong_batch(self):
        other_batch = CatalogBatch.objects.create(
            source_distributor="Direct Liquidation",
            source_file="other.xlsx",
        )
        url = reverse("catalog:item_detail", args=[other_batch.id, self.item.id])
        response = self.client.get(url)

        self.assertEqual(response.status_code, 404)


class ItemScoreHelpTests(TestCase):

    def test_serialize_item_score_detail_includes_help(self):
        from catalog.presentation import serialize_item_score_detail

        detail = serialize_item_score_detail(
            {
                "scorable": True,
                "adjusted_score": Decimal("72.50"),
                "raw_score": Decimal("75.00"),
                "data_integrity_multiplier": Decimal("0.97"),
                "quantity": 2,
                "marketplace": "ebay",
                "components": {
                    "base_score": Decimal("50"),
                    "opportunity_points": Decimal("20"),
                    "penalty_points": Decimal("5"),
                },
            },
        )

        adjusted = next(
            metric for metric in detail["summary_metrics"] if metric["field"] == "adjusted_score"
        )
        base = next(
            component for component in detail["components"] if component["field"] == "base_score"
        )

        self.assertEqual(adjusted["help"]["title"], "Adjusted score")
        self.assertEqual(base["help"]["title"], "Base score")
        self.assertIn("json", adjusted["help"])


class LotScorePersistenceTests(TestCase):

    def setUp(self):
        self.batch = CatalogBatch.objects.create(
            source_distributor="Direct Liquidation",
            source_file="test.xlsx",
        )
        self.product = Product.objects.create(title="Wyze Cam OG")
        self.item = RawCatalogItem.objects.create(
            catalog_batch=self.batch,
            product=self.product,
            raw_title="Wyze Cam OG",
            enrichment_status=EnrichmentStatus.MATCHED,
            quantity=2,
            raw_data={"RetailPrice": 100, "Extended RetailPrice": 200},
        )
        ProductMarketSnapshot.objects.create(
            product=self.product,
            marketplace=Marketplace.EBAY,
            fetched_at=timezone.now(),
            competition_concentration_index=Decimal("25"),
            reference_retail_price=Decimal("100"),
            lowest_active_price=Decimal("30"),
        )
        self.service = LotScoringService()

    def test_score_and_persist_batch_creates_record(self):
        result = self.service.score_and_persist_batch(self.batch)

        self.assertEqual(CatalogBatchLotScore.objects.count(), 1)
        record = CatalogBatchLotScore.objects.get()
        self.assertEqual(record.batch_id, self.batch.id)
        self.assertIsNotNone(record.lot_score)
        self.assertIsNotNone(record.composite_lot_score)
        self.assertEqual(result["lot_score_id"], record.id)

    def test_latest_lot_score_result_returns_most_recent(self):
        first = self.service.score_and_persist_batch(self.batch)
        second = self.service.score_and_persist_batch(self.batch)

        latest = latest_lot_score_result(self.batch)
        self.assertEqual(latest["lot_score_id"], second["lot_score_id"])
        self.assertNotEqual(latest["lot_score_id"], first["lot_score_id"])

    def test_score_lot_command_persists_result(self):
        call_command("score_lot", batch_id=self.batch.id)

        self.assertEqual(CatalogBatchLotScore.objects.filter(batch=self.batch).count(), 1)


class LotFilterPreferenceModelTests(TestCase):

    def test_load_returns_singleton(self):
        from catalog.models import LotFilterPreference

        first = LotFilterPreference.load()
        second = LotFilterPreference.load()

        self.assertEqual(first.pk, 1)
        self.assertEqual(second.pk, 1)
        self.assertEqual(LotFilterPreference.objects.count(), 1)

    def test_save_forces_single_row(self):
        from catalog.models import LotFilterPreference

        LotFilterPreference.load()
        extra = LotFilterPreference(min_composite_lot_score=Decimal("70"))
        extra.save()

        self.assertEqual(LotFilterPreference.objects.count(), 1)
        self.assertEqual(
            LotFilterPreference.load().min_composite_lot_score,
            Decimal("70"),
        )


class EvaluateLotMetricsTests(TestCase):

    def _prefs(self, **overrides):
        from catalog.models import LotFilterPreference

        prefs = LotFilterPreference.load()
        for key, value in overrides.items():
            setattr(prefs, key, value)
        prefs.save()
        return prefs

    def test_no_rules_status(self):
        from catalog.preferences import evaluate_lot_metrics

        verdict = evaluate_lot_metrics({"composite_lot_score": "80"}, self._prefs())
        self.assertEqual(verdict["status"], "no_rules")

    def test_unscored_when_metrics_missing(self):
        from catalog.preferences import evaluate_lot_metrics

        verdict = evaluate_lot_metrics(None, self._prefs(require_positive_profit=True))
        self.assertEqual(verdict["status"], "unscored")

    def test_require_positive_profit_rejects_negative(self):
        from catalog.preferences import evaluate_lot_metrics

        verdict = evaluate_lot_metrics(
            {"estimated_gross_profit": "-100.00"},
            self._prefs(require_positive_profit=True),
        )
        self.assertEqual(verdict["status"], "rejected")
        self.assertEqual(len(verdict["failures"]), 1)

    def test_threshold_rejection_and_pass(self):
        from catalog.preferences import evaluate_lot_metrics

        prefs = self._prefs(min_composite_lot_score=Decimal("70"))

        rejected = evaluate_lot_metrics({"composite_lot_score": "60"}, prefs)
        passed = evaluate_lot_metrics({"composite_lot_score": "85"}, prefs)

        self.assertEqual(rejected["status"], "rejected")
        self.assertEqual(passed["status"], "passed")

    def test_missing_metric_marks_incomplete(self):
        from catalog.preferences import evaluate_lot_metrics

        verdict = evaluate_lot_metrics(
            {"composite_lot_score": "85"},
            self._prefs(min_gross_margin_percent=Decimal("20")),
        )
        self.assertEqual(verdict["status"], "incomplete")
        self.assertEqual(len(verdict["unknowns"]), 1)

    def test_max_direction_rule(self):
        from catalog.preferences import evaluate_lot_metrics

        prefs = self._prefs(max_category_concentration_index=Decimal("0.5"))

        rejected = evaluate_lot_metrics({"category_concentration_index": "0.9"}, prefs)
        passed = evaluate_lot_metrics({"category_concentration_index": "0.3"}, prefs)

        self.assertEqual(rejected["status"], "rejected")
        self.assertEqual(passed["status"], "passed")


class PresetProfileTests(TestCase):

    def test_apply_preset_conservative_sets_all_fields(self):
        from catalog.models import LotFilterPreference
        from catalog.preferences import PRESET_FIELDS, PRESETS, apply_preset

        prefs = LotFilterPreference.load()
        preset = apply_preset(prefs, "conservative")

        self.assertIsNotNone(preset)
        prefs.refresh_from_db()
        for field in PRESET_FIELDS:
            self.assertEqual(
                getattr(prefs, field),
                PRESETS["conservative"]["values"][field],
            )

    def test_apply_preset_clear_disables_rules(self):
        from catalog.models import LotFilterPreference
        from catalog.preferences import apply_preset, evaluate_lot_metrics

        prefs = LotFilterPreference.load()
        apply_preset(prefs, "conservative")
        apply_preset(prefs, "clear")

        verdict = evaluate_lot_metrics({"composite_lot_score": "10"}, prefs)
        self.assertEqual(verdict["status"], "no_rules")

    def test_apply_unknown_preset_returns_none(self):
        from catalog.models import LotFilterPreference
        from catalog.preferences import apply_preset

        self.assertIsNone(apply_preset(LotFilterPreference.load(), "nope"))

    def test_view_applies_preset(self):
        from catalog.models import LotFilterPreference

        response = self.client.post(
            reverse("catalog:preferences"),
            {"preset": "aggressive"},
        )
        self.assertEqual(response.status_code, 302)

        prefs = LotFilterPreference.load()
        self.assertEqual(prefs.min_composite_lot_score, Decimal("40"))
        self.assertFalse(prefs.require_positive_profit)


class LotFilterPreferenceViewTests(TestCase):

    def test_get_renders_form(self):
        response = self.client.get(reverse("catalog:preferences"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Lot Filter Preferences")

    def test_get_shows_preset_buttons(self):
        response = self.client.get(reverse("catalog:preferences"))
        self.assertContains(response, "Preset profiles")
        self.assertContains(response, "Apply Conservative")

    def test_post_saves_preferences(self):
        from catalog.models import LotFilterPreference

        response = self.client.post(
            reverse("catalog:preferences"),
            {
                "require_positive_profit": "on",
                "min_composite_lot_score": "70",
                "min_gross_margin_percent": "",
                "min_estimated_gross_profit": "",
                "min_scorable_unit_coverage_percent": "",
                "max_asking_price_to_retail_ratio": "",
                "min_estimated_resale_multiple": "",
                "max_category_concentration_index": "",
            },
        )
        self.assertEqual(response.status_code, 302)

        prefs = LotFilterPreference.load()
        self.assertTrue(prefs.require_positive_profit)
        self.assertEqual(prefs.min_composite_lot_score, Decimal("70"))


class BatchListVerdictTests(TestCase):

    def setUp(self):
        from catalog.models import LotFilterPreference

        self.batch = CatalogBatch.objects.create(
            source_distributor="Direct Liquidation",
            source_file="verdict.xlsx",
        )
        CatalogBatchLotScore.objects.create(
            batch=self.batch,
            marketplace=Marketplace.EBAY,
            scored_at=timezone.now(),
            total_items=1,
            scorable_items=1,
            skipped_items=0,
            composite_lot_score=Decimal("80"),
            lot_metrics={
                "composite_lot_score": "80",
                "estimated_gross_profit": "-100.00",
            },
            item_results=[],
        )
        prefs = LotFilterPreference.load()
        prefs.require_positive_profit = True
        prefs.save()

    def test_list_shows_rejected_verdict(self):
        response = self.client.get(reverse("catalog:batch_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Rejected")

    def test_filter_by_rejected_includes_batch(self):
        response = self.client.get(reverse("catalog:batch_list"), {"verdict": "rejected"})
        self.assertContains(response, f"#{self.batch.id}")

    def test_filter_by_passed_excludes_rejected_batch(self):
        response = self.client.get(reverse("catalog:batch_list"), {"verdict": "passed"})
        self.assertNotContains(response, f">#{self.batch.id}<")
