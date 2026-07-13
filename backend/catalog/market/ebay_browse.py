import hashlib
import json
import logging
import os
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import requests
from django.utils import timezone

from catalog.ebay.app_auth import EbayAppAuth
from catalog.ebay.catalog_client import EbayCatalogClient
from catalog.ebay.item_details import EbayItemDetailsClient
from catalog.models import Marketplace

from .base import MarketDataProvider

logger = logging.getLogger(__name__)


class EbayBrowseMarketProvider(MarketDataProvider):
    """Active listing metrics from the eBay Browse API."""

    marketplace_key = Marketplace.EBAY
    MARKETPLACE_ID = "EBAY_US"
    MAX_PAGE_SIZE = 200
    TOP_COMPETITOR_LISTINGS = 5
    TOP_POWER_SELLER_LISTINGS = 10
    TOP_TITLE_OPTIMIZATION_LISTINGS = 10
    TOP_SHIPPING_WINDOW_LISTINGS = 10
    TOP_PRICE_CLUSTER_LISTINGS = 15
    TOP_RETURN_POLICY_LISTINGS = 15

    def __init__(self, auth=None):
        self.auth = auth or EbayAppAuth()

    def fetch_listing_metrics(self, upc, filters=None):
        filters = filters or {}
        filters_hash = self._filters_hash(filters)

        if not self.auth.has_credentials():
            return {
                "success": False,
                "marketplace": self.marketplace_key,
                "reason": "MISSING_CREDENTIALS",
                "message": "EBAY_APP_ID and EBAY_CERT_ID must be set",
            }

        try:
            total_all, total_bin, item_summaries = self._fetch_listings(upc, filters)
        except requests.RequestException as exc:
            logger.warning(
                "eBay market fetch failed for upc=%s: %s",
                upc,
                exc,
                extra={"marketplace": self.marketplace_key, "upc": upc},
            )
            return {
                "success": False,
                "marketplace": self.marketplace_key,
                "reason": "REQUEST_FAILED",
                "message": str(exc),
            }

        fixed_listings = self._fixed_price_listings(item_summaries)
        unique_sellers = self._unique_sellers(fixed_listings)
        lowest_price = self._lowest_price(fixed_listings)
        reference_retail_price, reference_retail_source = self._resolve_reference_retail(
            upc,
            fixed_listings,
        )
        top_listings_watch_count, watch_listings_sampled = self._pooled_watch_count(
            fixed_listings,
        )
        shipping_stats = self._shipping_friction_stats(fixed_listings)
        listing_type_stats = self._listing_type_stats(item_summaries)
        power_seller_stats = self._power_seller_stats(fixed_listings)
        price_cluster_stats = self._price_cluster_stats(fixed_listings)
        floor_details = self._fetch_floor_listing_details(fixed_listings)
        return_policy_stats = self._return_policy_stats(fixed_listings, floor_details)
        listing_depth_stats = self._listing_depth_stats(fixed_listings, floor_details)
        availability_stats = self._availability_stagnation_stats(fixed_listings)
        velocity_stats = self._listing_velocity_stats(fixed_listings)
        title_stats = self._title_optimization_stats(fixed_listings)
        image_stats = self._image_satiation_stats(fixed_listings)
        shipping_window_stats = self._shipping_window_stats(fixed_listings)

        return {
            "success": True,
            "marketplace": self.marketplace_key,
            "total_listings_count": total_bin,
            "total_all_listings_count": total_all,
            "unique_sellers_count": unique_sellers,
            "listings_sampled": len(item_summaries),
            "fixed_price_listings_sampled": len(fixed_listings),
            "lowest_active_price": lowest_price,
            "reference_retail_price": reference_retail_price,
            "reference_retail_source": reference_retail_source,
            "top_listings_watch_count": top_listings_watch_count,
            "watch_listings_sampled": watch_listings_sampled,
            "competitor_paid_shipping_percent": shipping_stats["paid_percent"],
            "competitor_free_shipping_percent": shipping_stats["free_percent"],
            "shipping_listings_sampled": shipping_stats["sampled"],
            "fixed_price_listing_percent": listing_type_stats["fixed_percent"],
            "auction_listing_percent": listing_type_stats["auction_percent"],
            "listing_type_sampled": listing_type_stats["sampled"],
            "power_seller_listing_percent": power_seller_stats["power_percent"],
            "casual_seller_listing_percent": power_seller_stats["casual_percent"],
            "power_seller_listings_sampled": power_seller_stats["sampled"],
            "top_listings_price_std_dev": price_cluster_stats["std_dev"],
            "top_listings_price_mean": price_cluster_stats["mean"],
            "top_listings_price_cluster_sampled": price_cluster_stats["sampled"],
            "price_coefficient_of_variation": price_cluster_stats["coefficient_of_variation"],
            "generous_free_return_percent": return_policy_stats["generous_percent"],
            "no_returns_percent": return_policy_stats["no_returns_percent"],
            "return_policy_sampled": return_policy_stats["sampled"],
            "avg_listing_age_days": availability_stats["avg_age_days"],
            "stale_listing_percent": availability_stats["stale_percent"],
            "availability_listings_sampled": availability_stats["sampled"],
            "fresh_listing_percent": velocity_stats["fresh_percent"],
            "recent_listing_percent": velocity_stats["recent_percent"],
            "legacy_listing_percent": velocity_stats["legacy_percent"],
            "fresh_to_legacy_ratio": velocity_stats["fresh_to_legacy_ratio"],
            "velocity_listings_sampled": velocity_stats["sampled"],
            "avg_competitor_title_length": title_stats["avg_length"],
            "short_title_percent": title_stats["short_percent"],
            "title_optimization_sampled": title_stats["sampled"],
            "avg_competitor_image_count": image_stats["avg_count"],
            "single_image_percent": image_stats["single_percent"],
            "image_satiation_sampled": image_stats["sampled"],
            "avg_min_delivery_days": shipping_window_stats["avg_min_days"],
            "fast_handling_percent": shipping_window_stats["fast_percent"],
            "slow_shipping_percent": shipping_window_stats["slow_percent"],
            "shipping_window_sampled": shipping_window_stats["sampled"],
            "avg_stock_per_seller": listing_depth_stats["avg_stock_per_seller"],
            "avg_listing_quantity": listing_depth_stats["avg_listing_quantity"],
            "bulk_listing_percent": listing_depth_stats["bulk_percent"],
            "single_unit_listing_percent": listing_depth_stats["single_unit_percent"],
            "listing_depth_sampled": listing_depth_stats["sampled"],
            "filters_hash": filters_hash,
        }

    def _fetch_listings(self, upc, filters):
        market_filters = {
            key: value
            for key, value in filters.items()
            if key != "buying_options"
        }
        total_all, item_summaries = self._fetch_sample(upc, market_filters)

        if total_all == 0:
            return 0, 0, []

        bin_filters = {**market_filters, "buying_options": "FIXED_PRICE"}
        total_bin = self._fetch_total_only(upc, bin_filters)
        return total_all, total_bin, item_summaries

    def _fetch_sample(self, upc, filters):
        access_token = self.auth.get_access_token()
        params = {
            "gtin": upc,
            "limit": 1,
            **self._filter_params(filters),
        }
        headers = self._request_headers(access_token)

        response = requests.get(
            f"{self.auth.api_root}/buy/browse/v1/item_summary/search",
            params=params,
            headers=headers,
            timeout=10,
        )
        response.raise_for_status()
        payload = response.json()
        total = int(payload.get("total") or 0)

        if total == 0:
            return 0, []

        sample_size = min(total, self.MAX_PAGE_SIZE)
        if sample_size == 1:
            return total, payload.get("itemSummaries") or []

        params["limit"] = sample_size
        response = requests.get(
            f"{self.auth.api_root}/buy/browse/v1/item_summary/search",
            params=params,
            headers=headers,
            timeout=10,
        )
        response.raise_for_status()
        sample_payload = response.json()
        return total, sample_payload.get("itemSummaries") or []

    def _fetch_total_only(self, upc, filters):
        access_token = self.auth.get_access_token()
        params = {
            "gtin": upc,
            "limit": 1,
            **self._filter_params(filters),
        }
        headers = self._request_headers(access_token)

        response = requests.get(
            f"{self.auth.api_root}/buy/browse/v1/item_summary/search",
            params=params,
            headers=headers,
            timeout=10,
        )
        response.raise_for_status()
        return int(response.json().get("total") or 0)

    def _request_headers(self, access_token):
        headers = {
            "Authorization": f"Bearer {access_token}",
            "X-EBAY-C-MARKETPLACE-ID": self.MARKETPLACE_ID,
            "Accept": "application/json",
        }

        zip_code = os.environ.get("EBAY_BUYER_ZIP", "").strip()
        country = os.environ.get("EBAY_BUYER_COUNTRY", "US").strip() or "US"
        if zip_code:
            headers["X-EBAY-C-ENDUSERCTX"] = (
                f"contextualLocation=country={country},zip={zip_code}"
            )

        return headers

    def _fixed_price_listings(self, item_summaries):
        return [
            item
            for item in item_summaries
            if "FIXED_PRICE" in (item.get("buyingOptions") or [])
        ]

    def _listing_type_stats(self, item_summaries):
        fixed = 0
        auction = 0

        for item in item_summaries:
            classification = self._classify_listing_type(item)
            if classification == "fixed_price":
                fixed += 1
            elif classification == "auction":
                auction += 1

        classified = fixed + auction
        if classified == 0:
            return {
                "fixed_percent": None,
                "auction_percent": None,
                "sampled": 0,
            }

        fixed_percent = (
            Decimal(fixed) / Decimal(classified) * Decimal("100")
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        auction_percent = (
            Decimal(auction) / Decimal(classified) * Decimal("100")
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        return {
            "fixed_percent": fixed_percent,
            "auction_percent": auction_percent,
            "sampled": classified,
        }

    def _classify_listing_type(self, item):
        options = item.get("buyingOptions") or []
        if not options:
            return "unknown"

        options_set = set(options)
        if "FIXED_PRICE" in options_set:
            return "fixed_price"
        if "AUCTION" in options_set:
            return "auction"

        return "other"

    def _power_seller_stats(self, item_summaries):
        from catalog.market.metrics import (
            CASUAL_SELLER_FEEDBACK_THRESHOLD,
            POWER_SELLER_FEEDBACK_THRESHOLD,
        )

        top_listings = self._top_lowest_listings(
            item_summaries,
            self.TOP_POWER_SELLER_LISTINGS,
        )
        power = 0
        casual = 0
        sampled = 0

        for item in top_listings:
            seller = item.get("seller") or {}
            feedback_score = seller.get("feedbackScore")
            if feedback_score is None:
                continue

            try:
                score = int(feedback_score)
            except (TypeError, ValueError):
                continue

            sampled += 1
            if score > POWER_SELLER_FEEDBACK_THRESHOLD:
                power += 1
            elif score < CASUAL_SELLER_FEEDBACK_THRESHOLD:
                casual += 1

        if sampled == 0:
            return {
                "power_percent": None,
                "casual_percent": None,
                "sampled": 0,
            }

        power_percent = (
            Decimal(power) / Decimal(sampled) * Decimal("100")
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        casual_percent = (
            Decimal(casual) / Decimal(sampled) * Decimal("100")
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        return {
            "power_percent": power_percent,
            "casual_percent": casual_percent,
            "sampled": sampled,
        }

    def _price_cluster_stats(self, item_summaries):
        from catalog.market.metrics import (
            population_std_dev,
            price_cluster_mean,
            price_coefficient_of_variation,
        )

        top_listings = self._top_lowest_listings(
            item_summaries,
            self.TOP_PRICE_CLUSTER_LISTINGS,
        )
        prices = []
        for item in top_listings:
            price = self._item_price(item)
            if price is not None:
                prices.append(price)

        sampled = len(prices)
        if sampled < 2:
            return {
                "std_dev": None,
                "mean": price_cluster_mean(prices),
                "sampled": sampled,
                "coefficient_of_variation": None,
            }

        mean_price = price_cluster_mean(prices)
        std_dev = population_std_dev(prices)
        coefficient_of_variation = price_coefficient_of_variation(std_dev, mean_price)

        return {
            "std_dev": std_dev,
            "mean": mean_price,
            "sampled": sampled,
            "coefficient_of_variation": coefficient_of_variation,
        }

    def _availability_stagnation_stats(self, item_summaries):
        from catalog.market.metrics import (
            listing_age_days,
            listing_age_stats,
            listing_origin_timestamp,
        )

        reference_now = timezone.now()
        ages = []
        for item in item_summaries:
            ages.append(
                listing_age_days(
                    listing_origin_timestamp(item),
                    reference_now=reference_now,
                ),
            )

        avg_age_days, stale_percent, sampled = listing_age_stats(ages)
        return {
            "avg_age_days": avg_age_days,
            "stale_percent": stale_percent,
            "sampled": sampled,
        }

    def _listing_velocity_stats(self, item_summaries):
        from catalog.market.metrics import (
            listing_age_days,
            listing_creation_timestamp,
            listing_velocity_stats,
        )

        reference_now = timezone.now()
        ages = []
        for item in item_summaries:
            ages.append(
                listing_age_days(
                    listing_creation_timestamp(item),
                    reference_now=reference_now,
                ),
            )

        (
            fresh_percent,
            recent_percent,
            legacy_percent,
            fresh_to_legacy_ratio,
            sampled,
        ) = listing_velocity_stats(ages)
        return {
            "fresh_percent": fresh_percent,
            "recent_percent": recent_percent,
            "legacy_percent": legacy_percent,
            "fresh_to_legacy_ratio": fresh_to_legacy_ratio,
            "sampled": sampled,
        }

    def _title_optimization_stats(self, item_summaries):
        from catalog.market.metrics import title_length_stats

        top_listings = self._top_lowest_listings(
            item_summaries,
            self.TOP_TITLE_OPTIMIZATION_LISTINGS,
        )
        titles = [item.get("title") for item in top_listings]
        avg_length, short_percent, sampled = title_length_stats(titles)
        return {
            "avg_length": avg_length,
            "short_percent": short_percent,
            "sampled": sampled,
        }

    def _image_satiation_stats(self, item_summaries):
        from catalog.market.metrics import image_satiation_stats

        top_listings = self._top_lowest_listings(
            item_summaries,
            self.TOP_TITLE_OPTIMIZATION_LISTINGS,
        )
        avg_count, single_percent, sampled = image_satiation_stats(top_listings)
        return {
            "avg_count": avg_count,
            "single_percent": single_percent,
            "sampled": sampled,
        }

    def _shipping_window_stats(self, item_summaries):
        from catalog.market.metrics import shipping_window_stats

        top_listings = self._top_lowest_listings(
            item_summaries,
            self.TOP_SHIPPING_WINDOW_LISTINGS,
        )
        avg_min_days, fast_percent, slow_percent, sampled = shipping_window_stats(
            top_listings,
            reference_now=timezone.now(),
        )
        return {
            "avg_min_days": avg_min_days,
            "fast_percent": fast_percent,
            "slow_percent": slow_percent,
            "sampled": sampled,
        }

    def _fetch_floor_listing_details(self, item_summaries):
        top_listings = self._top_lowest_listings(
            item_summaries,
            self.TOP_RETURN_POLICY_LISTINGS,
        )
        item_ids = [
            item.get("itemId")
            for item in top_listings
            if item.get("itemId")
        ]

        if not item_ids:
            return {
                "listings": top_listings,
                "details_by_item_id": {},
            }

        try:
            details_client = EbayItemDetailsClient(self.auth.api_root, self.auth)
            details_by_item_id = details_client.fetch_listing_details(item_ids)
        except requests.RequestException as exc:
            logger.warning(
                "eBay listing details fetch failed: %s",
                exc,
                extra={"marketplace": self.marketplace_key},
            )
            return {
                "listings": top_listings,
                "details_by_item_id": {},
            }

        return {
            "listings": top_listings,
            "details_by_item_id": details_by_item_id,
        }

    def _listing_depth_stats(self, item_summaries, floor_details):
        from catalog.market.metrics import listing_depth_stats

        if not floor_details:
            floor_details = self._fetch_floor_listing_details(item_summaries)

        (
            avg_stock_per_seller,
            avg_listing_quantity,
            bulk_percent,
            single_unit_percent,
            sampled,
        ) = listing_depth_stats(
            floor_details["listings"],
            floor_details["details_by_item_id"],
        )
        return {
            "avg_stock_per_seller": avg_stock_per_seller,
            "avg_listing_quantity": avg_listing_quantity,
            "bulk_percent": bulk_percent,
            "single_unit_percent": single_unit_percent,
            "sampled": sampled,
        }

    def _return_policy_stats(self, item_summaries, floor_details=None):
        from catalog.market.metrics import (
            classify_return_terms,
            return_policy_percentages,
        )

        if floor_details is None:
            floor_details = self._fetch_floor_listing_details(item_summaries)

        top_listings = floor_details["listings"]
        item_ids = [
            item.get("itemId")
            for item in top_listings
            if item.get("itemId")
        ]

        if not item_ids:
            return {
                "generous_percent": None,
                "no_returns_percent": None,
                "sampled": 0,
            }

        return_terms_by_item_id = {
            item_id: (details or {}).get("returnTerms")
            for item_id, details in floor_details["details_by_item_id"].items()
        }

        classifications = []
        for item_id in item_ids:
            classifications.append(
                classify_return_terms(return_terms_by_item_id.get(item_id)),
            )

        generous_percent, no_returns_percent, sampled = return_policy_percentages(
            classifications,
        )
        return {
            "generous_percent": generous_percent,
            "no_returns_percent": no_returns_percent,
            "sampled": sampled,
        }

    def _filter_params(self, filters):
        filter_parts = []
        buying_options = filters.get("buying_options")
        if buying_options:
            filter_parts.append(f"buyingOptions:{{{buying_options}}}")

        conditions = filters.get("conditions")
        if conditions:
            filter_parts.append(f"conditions:{{{conditions}}}")

        if not filter_parts:
            return {}

        return {"filter": ",".join(filter_parts)}

    def _filters_hash(self, filters):
        serialized = json.dumps(filters, sort_keys=True)
        return hashlib.sha256(serialized.encode()).hexdigest()[:16]

    def _unique_sellers(self, item_summaries):
        sellers = set()
        for item in item_summaries:
            seller = item.get("seller") or {}
            seller_key = seller.get("username") or seller.get("sellerAccountType")
            if seller_key:
                sellers.add(seller_key)
        return len(sellers)

    def _lowest_price(self, item_summaries):
        prices = []
        for item in item_summaries:
            price = self._item_price(item)
            if price is not None:
                prices.append(price)

        return min(prices) if prices else None

    def _resolve_reference_retail(self, upc, item_summaries):
        catalog_client = EbayCatalogClient(self.auth.api_root)
        reference_price, source = catalog_client.fetch_reference_retail_price(upc)
        if reference_price is not None:
            return reference_price, source

        original_prices = self._original_prices(item_summaries)
        if original_prices:
            return max(original_prices), "browse_original_price"

        return None, ""

    def _original_prices(self, item_summaries):
        prices = []
        for item in item_summaries:
            marketing_price = item.get("marketingPrice") or {}
            original_price = marketing_price.get("originalPrice") or {}
            value = original_price.get("value")
            if value is None:
                continue
            try:
                prices.append(Decimal(str(value)))
            except (InvalidOperation, TypeError, ValueError):
                continue

        return prices

    def _pooled_watch_count(self, item_summaries):
        """
        Sum watchCount across the top N lowest-priced listings.

        watchCount is returned by item_summary/search when the app has Browse
        API watch-count access (requires eBay App Check approval).
        """
        top_listings = self._top_lowest_listings(
            item_summaries,
            self.TOP_COMPETITOR_LISTINGS,
        )
        total = 0
        sampled = 0
        has_data = False

        for item in top_listings:
            watch_count = item.get("watchCount")
            if watch_count is None:
                continue

            has_data = True
            try:
                total += int(watch_count)
                sampled += 1
            except (TypeError, ValueError):
                continue

        if not has_data:
            return None, 0

        return total, sampled

    def _top_lowest_listings(self, item_summaries, top_n):
        priced_items = []
        for item in item_summaries:
            price = self._item_price(item)
            if price is None:
                continue
            priced_items.append((price, item))

        priced_items.sort(key=lambda entry: entry[0])
        return [item for _, item in priced_items[:top_n]]

    def _item_price(self, item):
        price = item.get("price") or {}
        value = price.get("value")
        if value is None:
            return None

        try:
            return Decimal(str(value))
        except (InvalidOperation, TypeError, ValueError):
            return None

    def _shipping_friction_stats(self, item_summaries):
        top_listings = self._top_lowest_listings(
            item_summaries,
            self.TOP_COMPETITOR_LISTINGS,
        )
        paid = 0
        free = 0

        for item in top_listings:
            classification = self._classify_listing_shipping(item)
            if classification == "paid":
                paid += 1
            elif classification == "free":
                free += 1

        classified = paid + free
        if classified == 0:
            return {
                "paid_percent": None,
                "free_percent": None,
                "sampled": 0,
            }

        paid_percent = (
            Decimal(paid) / Decimal(classified) * Decimal("100")
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        free_percent = (
            Decimal(free) / Decimal(classified) * Decimal("100")
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        return {
            "paid_percent": paid_percent,
            "free_percent": free_percent,
            "sampled": classified,
        }

    def _classify_listing_shipping(self, item):
        shipping_options = item.get("shippingOptions") or []
        if not shipping_options:
            return "unknown"

        costs = []
        has_calculated = False
        for option in shipping_options:
            cost_type = (option.get("shippingCostType") or "").upper()
            if cost_type == "CALCULATED":
                has_calculated = True

            shipping_cost = option.get("shippingCost") or {}
            value = shipping_cost.get("value")
            if value is None:
                continue

            try:
                costs.append(Decimal(str(value)))
            except (InvalidOperation, TypeError, ValueError):
                continue

        if costs:
            if min(costs) == 0:
                return "free"
            return "paid"

        if has_calculated:
            return "paid"

        return "unknown"
