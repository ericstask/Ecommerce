from abc import ABC, abstractmethod


class MarketDataProvider(ABC):
    """Fetches marketplace-specific active listing metrics for a UPC."""

    marketplace_key = ""

    @abstractmethod
    def fetch_listing_metrics(self, upc, filters=None):
        """
        Return a dict with:
        - success (bool)
        - marketplace
        - total_listings_count
        - unique_sellers_count
        - listings_sampled
        - lowest_active_price (Decimal or None)
        - top_listings_watch_count (int or None)
        - watch_listings_sampled (int)
        - competitor_paid_shipping_percent (Decimal or None)
        - competitor_free_shipping_percent (Decimal or None)
        - shipping_listings_sampled (int)
        - fixed_price_listing_percent (Decimal or None)
        - auction_listing_percent (Decimal or None)
        - listing_type_sampled (int)
        - power_seller_listing_percent (Decimal or None)
        - casual_seller_listing_percent (Decimal or None)
        - power_seller_listings_sampled (int)
        - top_listings_price_std_dev (Decimal or None)
        - top_listings_price_mean (Decimal or None)
        - top_listings_price_cluster_sampled (int)
        - price_coefficient_of_variation (Decimal or None)
        - generous_free_return_percent (Decimal or None)
        - no_returns_percent (Decimal or None)
        - return_policy_sampled (int)
        - avg_listing_age_days (Decimal or None)
        - stale_listing_percent (Decimal or None)
        - availability_listings_sampled (int)
        - fresh_listing_percent (Decimal or None)
        - recent_listing_percent (Decimal or None)
        - legacy_listing_percent (Decimal or None)
        - fresh_to_legacy_ratio (Decimal or None)
        - velocity_listings_sampled (int)
        - avg_competitor_title_length (Decimal or None)
        - short_title_percent (Decimal or None)
        - title_optimization_sampled (int)
        - avg_competitor_image_count (Decimal or None)
        - single_image_percent (Decimal or None)
        - image_satiation_sampled (int)
        - avg_min_delivery_days (Decimal or None)
        - fast_handling_percent (Decimal or None)
        - slow_shipping_percent (Decimal or None)
        - shipping_window_sampled (int)
        - avg_stock_per_seller (Decimal or None)
        - avg_listing_quantity (Decimal or None)
        - bulk_listing_percent (Decimal or None)
        - single_unit_listing_percent (Decimal or None)
        - listing_depth_sampled (int)
        - filters_hash
        - reason / message on failure
        """
