import logging

from django.utils import timezone

from catalog.ebay_environment import sandbox_empty_snapshot_warning
from catalog.market.metrics import (
    auction_instability_penalty,
    casual_seller_opportunity,
    competition_concentration_index,
    legacy_inventory_penalty,
    liquidation_saturation_penalty,
    listing_stagnation_penalty,
    listing_turnover_boost,
    listing_velocity_boost,
    listing_type_stability,
    power_seller_dominance_penalty,
    price_cluster_tightness,
    price_delta_percent,
    price_dispersion_penalty,
    return_category_risk_penalty,
    return_match_pressure,
    shipping_competitive_edge,
    shipping_window_opportunity_boost,
    title_optimization_boost,
    visual_trust_gap_boost,
    watch_attention_boost,
)
from catalog.market.registry import MARKET_PROVIDERS
from catalog.models import IdentifierType, Marketplace, Product, ProductMarketSnapshot

logger = logging.getLogger(__name__)


class MarketSnapshotService:

    def snapshot_product(self, product, marketplace=Marketplace.EBAY, filters=None):
        upc = product.get_identifier_value(IdentifierType.UPC)
        if not upc:
            raise ValueError(f"Product {product.id} has no UPC identifier")

        if marketplace not in MARKET_PROVIDERS:
            raise ValueError(
                f"Unknown marketplace '{marketplace}'. "
                f"Available: {', '.join(MARKET_PROVIDERS)}",
            )

        provider = MARKET_PROVIDERS[marketplace]()
        metrics = provider.fetch_listing_metrics(upc, filters=filters)

        if not metrics.get("success"):
            logger.info(
                "Market snapshot skipped for product %s marketplace=%s reason=%s",
                product.id,
                marketplace,
                metrics.get("reason"),
                extra={
                    "product_id": product.id,
                    "marketplace": marketplace,
                    "reason": metrics.get("reason"),
                },
            )
            return None

        cci = competition_concentration_index(
            metrics["total_listings_count"],
            metrics["unique_sellers_count"],
        )
        ebay_price_delta = price_delta_percent(
            metrics.get("reference_retail_price"),
            metrics.get("lowest_active_price"),
        )
        attention_boost = watch_attention_boost(metrics.get("top_listings_watch_count"))
        shipping_edge = shipping_competitive_edge(
            metrics.get("competitor_paid_shipping_percent"),
        )
        type_stability = listing_type_stability(metrics.get("fixed_price_listing_percent"))
        auction_penalty = auction_instability_penalty(metrics.get("auction_listing_percent"))
        power_penalty = power_seller_dominance_penalty(
            metrics.get("power_seller_listing_percent"),
        )
        casual_opportunity = casual_seller_opportunity(
            metrics.get("casual_seller_listing_percent"),
        )
        cluster_tightness = price_cluster_tightness(
            metrics.get("price_coefficient_of_variation"),
        )
        dispersion_penalty = price_dispersion_penalty(
            metrics.get("price_coefficient_of_variation"),
        )
        match_pressure = return_match_pressure(metrics.get("generous_free_return_percent"))
        category_risk = return_category_risk_penalty(metrics.get("no_returns_percent"))
        stagnation_penalty = listing_stagnation_penalty(metrics.get("stale_listing_percent"))
        turnover_boost = listing_turnover_boost(metrics.get("avg_listing_age_days"))
        velocity_boost = listing_velocity_boost(metrics.get("recent_listing_percent"))
        hoard_penalty = legacy_inventory_penalty(metrics.get("legacy_listing_percent"))
        title_boost = title_optimization_boost(metrics.get("avg_competitor_title_length"))
        visual_boost = visual_trust_gap_boost(metrics.get("avg_competitor_image_count"))
        shipping_window_boost = shipping_window_opportunity_boost(
            metrics.get("slow_shipping_percent"),
        )
        saturation_penalty = liquidation_saturation_penalty(
            metrics.get("avg_stock_per_seller"),
            metrics.get("bulk_listing_percent"),
        )

        snapshot = ProductMarketSnapshot.objects.create(
            product=product,
            marketplace=marketplace,
            fetched_at=timezone.now(),
            total_listings_count=metrics["total_listings_count"],
            unique_sellers_count=metrics["unique_sellers_count"],
            listings_sampled=metrics["listings_sampled"],
            competition_concentration_index=cci,
            lowest_active_price=metrics.get("lowest_active_price"),
            reference_retail_price=metrics.get("reference_retail_price"),
            reference_retail_source=metrics.get("reference_retail_source", ""),
            ebay_price_delta_percent=ebay_price_delta,
            top_listings_watch_count=metrics.get("top_listings_watch_count"),
            watch_listings_sampled=metrics.get("watch_listings_sampled", 0),
            watch_attention_boost=attention_boost,
            competitor_paid_shipping_percent=metrics.get("competitor_paid_shipping_percent"),
            competitor_free_shipping_percent=metrics.get("competitor_free_shipping_percent"),
            shipping_listings_sampled=metrics.get("shipping_listings_sampled", 0),
            shipping_competitive_edge=shipping_edge,
            fixed_price_listing_percent=metrics.get("fixed_price_listing_percent"),
            auction_listing_percent=metrics.get("auction_listing_percent"),
            listing_type_sampled=metrics.get("listing_type_sampled", 0),
            listing_type_stability=type_stability,
            auction_instability_penalty=auction_penalty,
            power_seller_listing_percent=metrics.get("power_seller_listing_percent"),
            casual_seller_listing_percent=metrics.get("casual_seller_listing_percent"),
            power_seller_listings_sampled=metrics.get("power_seller_listings_sampled", 0),
            power_seller_dominance_penalty=power_penalty,
            casual_seller_opportunity=casual_opportunity,
            top_listings_price_std_dev=metrics.get("top_listings_price_std_dev"),
            top_listings_price_mean=metrics.get("top_listings_price_mean"),
            top_listings_price_cluster_sampled=metrics.get(
                "top_listings_price_cluster_sampled",
                0,
            ),
            price_coefficient_of_variation=metrics.get("price_coefficient_of_variation"),
            price_cluster_tightness=cluster_tightness,
            price_dispersion_penalty=dispersion_penalty,
            generous_free_return_percent=metrics.get("generous_free_return_percent"),
            no_returns_percent=metrics.get("no_returns_percent"),
            return_policy_sampled=metrics.get("return_policy_sampled", 0),
            return_match_pressure=match_pressure,
            return_category_risk_penalty=category_risk,
            avg_listing_age_days=metrics.get("avg_listing_age_days"),
            stale_listing_percent=metrics.get("stale_listing_percent"),
            availability_listings_sampled=metrics.get("availability_listings_sampled", 0),
            listing_stagnation_penalty=stagnation_penalty,
            listing_turnover_boost=turnover_boost,
            fresh_listing_percent=metrics.get("fresh_listing_percent"),
            recent_listing_percent=metrics.get("recent_listing_percent"),
            legacy_listing_percent=metrics.get("legacy_listing_percent"),
            fresh_to_legacy_ratio=metrics.get("fresh_to_legacy_ratio"),
            velocity_listings_sampled=metrics.get("velocity_listings_sampled", 0),
            listing_velocity_boost=velocity_boost,
            legacy_inventory_penalty=hoard_penalty,
            avg_competitor_title_length=metrics.get("avg_competitor_title_length"),
            short_title_percent=metrics.get("short_title_percent"),
            title_optimization_sampled=metrics.get("title_optimization_sampled", 0),
            title_optimization_boost=title_boost,
            avg_competitor_image_count=metrics.get("avg_competitor_image_count"),
            single_image_percent=metrics.get("single_image_percent"),
            image_satiation_sampled=metrics.get("image_satiation_sampled", 0),
            visual_trust_gap_boost=visual_boost,
            avg_min_delivery_days=metrics.get("avg_min_delivery_days"),
            fast_handling_percent=metrics.get("fast_handling_percent"),
            slow_shipping_percent=metrics.get("slow_shipping_percent"),
            shipping_window_sampled=metrics.get("shipping_window_sampled", 0),
            shipping_window_opportunity_boost=shipping_window_boost,
            avg_stock_per_seller=metrics.get("avg_stock_per_seller"),
            avg_listing_quantity=metrics.get("avg_listing_quantity"),
            bulk_listing_percent=metrics.get("bulk_listing_percent"),
            single_unit_listing_percent=metrics.get("single_unit_listing_percent"),
            listing_depth_sampled=metrics.get("listing_depth_sampled", 0),
            liquidation_saturation_penalty=saturation_penalty,
            filters_hash=metrics.get("filters_hash", ""),
        )

        logger.info(
            "Market snapshot created for product %s marketplace=%s cci=%s total=%s sellers=%s",
            product.id,
            marketplace,
            cci,
            metrics["total_listings_count"],
            metrics["unique_sellers_count"],
            extra={
                "product_id": product.id,
                "marketplace": marketplace,
                "cci": str(cci) if cci is not None else None,
                "total_listings_count": metrics["total_listings_count"],
                "unique_sellers_count": metrics["unique_sellers_count"],
            },
        )

        return snapshot

    def fetch_batch_snapshots(
        self,
        batch,
        *,
        marketplace=Marketplace.EBAY,
        refresh=False,
    ):
        from catalog.batch_snapshots import matched_products_with_upc

        products = matched_products_with_upc(batch)
        results = {
            "fetched": 0,
            "skipped": 0,
            "failed": 0,
            "empty_snapshots": 0,
            "total_products": len(products),
            "marketplace": marketplace,
            "warnings": [],
        }

        for product in products:
            has_snapshot = ProductMarketSnapshot.objects.filter(
                product_id=product.id,
                marketplace=marketplace,
            ).exists()

            if has_snapshot and not refresh:
                results["skipped"] += 1
                continue

            try:
                snapshot = self.snapshot_product(product, marketplace=marketplace)
            except Exception:
                logger.exception(
                    "Failed to fetch market snapshot for product %s",
                    product.id,
                    extra={"product_id": product.id, "marketplace": marketplace},
                )
                results["failed"] += 1
                continue

            if snapshot is None:
                results["failed"] += 1
            else:
                results["fetched"] += 1
                if snapshot.total_listings_count == 0:
                    results["empty_snapshots"] += 1

        warning = sandbox_empty_snapshot_warning(results["empty_snapshots"])
        if warning is not None:
            results["warnings"].append(warning)

        logger.info(
            "Batch snapshot fetch complete for batch_id=%s fetched=%s skipped=%s failed=%s",
            batch.id,
            results["fetched"],
            results["skipped"],
            results["failed"],
            extra={"batch_id": batch.id, **results},
        )

        return results

    def snapshot_upc(self, upc, marketplace=Marketplace.EBAY, filters=None):
        product = Product.objects.filter(
            identifiers__identifier_type=IdentifierType.UPC,
            identifiers__value=upc,
        ).first()

        if not product:
            raise ValueError(f"No Product found for UPC {upc}")

        return self.snapshot_product(product, marketplace=marketplace, filters=filters)
