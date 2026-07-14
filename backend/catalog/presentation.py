from decimal import Decimal
import json

from django.utils.formats import date_format

from catalog.item_score_help import get_item_score_help
from catalog.lot_metric_help import get_lot_metric_help
from catalog.models import EnrichmentStatus, IdentifierType
from catalog.scoring.lot_metrics import manifest_line_retail_total

ENRICHMENT_BADGE_CLASSES = {
    EnrichmentStatus.MATCHED: "text-bg-success",
    EnrichmentStatus.PENDING: "text-bg-warning",
    EnrichmentStatus.NOT_FOUND: "text-bg-secondary",
    EnrichmentStatus.ERROR: "text-bg-danger",
}

LOT_METRIC_FIELDS = (
    ("scorable_unit_coverage_percent", "Scorable unit coverage"),
    ("scorable_line_coverage_percent", "Scorable line coverage"),
    ("manifest_retail_total", "Manifest retail total"),
    ("market_retail_total", "Market retail total"),
    ("estimated_ebay_resale_total", "Estimated eBay resale total"),
    ("asking_price_to_retail_ratio", "Ask price / retail ratio"),
    ("supplier_msrp_discount_percent", "Supplier MSRP discount"),
    ("highest_offer_gap_percent", "Highest offer gap"),
    ("estimated_gross_profit", "Estimated gross profit"),
    ("estimated_gross_margin_percent", "Estimated gross margin"),
    ("cost_per_manifest_unit", "Cost per manifest unit"),
    ("estimated_resale_multiple", "Estimated resale multiple"),
    ("weighted_avg_wholesale_cushion_percent", "Avg wholesale cushion"),
    ("weighted_avg_competition_penalty", "Avg competition penalty"),
    ("weighted_avg_data_integrity_multiplier", "Avg data integrity multiplier"),
    ("weighted_avg_liquidation_saturation_penalty", "Avg liquidation saturation penalty"),
    ("category_concentration_index", "Category concentration index"),
    ("unique_product_count", "Unique product count"),
)

LOT_METRIC_MONEY_FIELDS = {
    "manifest_retail_total",
    "market_retail_total",
    "estimated_ebay_resale_total",
    "estimated_gross_profit",
    "cost_per_manifest_unit",
}

LOT_METRIC_PERCENT_FIELDS = {
    "scorable_unit_coverage_percent",
    "scorable_line_coverage_percent",
    "supplier_msrp_discount_percent",
    "highest_offer_gap_percent",
    "estimated_gross_margin_percent",
    "weighted_avg_wholesale_cushion_percent",
}

ITEM_SCORE_SKIP_REASONS = {
    "ENRICHMENT_PENDING": "Enrich this item before scoring.",
    "ENRICHMENT_NOT_FOUND": "No matching product was found during enrichment.",
    "ENRICHMENT_ERROR": "Enrichment failed for this item.",
    "NO_PRODUCT": "No product is linked to this manifest row.",
    "NO_MARKET_SNAPSHOT": "Fetch eBay market snapshots for this product first.",
}

ITEM_SCORE_COMPONENT_FIELDS = (
    ("base_score", "Base score"),
    ("opportunity_points", "Opportunity points"),
    ("margin_points", "Margin points"),
    ("penalty_points", "Penalty points"),
    ("wholesale_cushion_percent", "Wholesale cushion"),
    ("shipping_margin_pressure", "Shipping margin pressure"),
    ("competition_penalty", "Competition penalty"),
    ("demand_density_boost", "Demand density"),
    ("price_retention_boost", "Price retention"),
    ("market_liquidity_boost", "Market liquidity"),
    ("fresh_market_boost", "Fresh market"),
)

ITEM_SNAPSHOT_SUMMARY_FIELDS = (
    ("total_listings_count", "Active listings"),
    ("unique_sellers_count", "Unique sellers"),
    ("lowest_active_price", "Lowest active price"),
    ("reference_retail_price", "Reference retail"),
    ("competition_concentration_index", "Competition concentration"),
)


def enrichment_badge_class(status):
    return ENRICHMENT_BADGE_CLASSES.get(status, "text-bg-secondary")


def lot_score_tone_class(score):
    if score is None:
        return "text-muted"

    score = Decimal(score)
    if score >= Decimal("70"):
        return "text-success"
    if score >= Decimal("50"):
        return "text-warning"
    return "text-danger"


def format_lot_metric_value(field, value):
    if value is None:
        return None

    if field in LOT_METRIC_MONEY_FIELDS:
        return f"${value}"

    if field in LOT_METRIC_PERCENT_FIELDS:
        return f"{value}%"

    return str(value)


def format_item_score_component(field, value):
    if value is None:
        return None

    if field.endswith("_percent"):
        return f"{value}%"

    return str(value)


def _format_snapshot_summary_value(field, snapshot):
    value = getattr(snapshot, field, None)
    if value is None:
        return None
    if field in {"lowest_active_price", "reference_retail_price"}:
        return f"${value}"
    return str(value)


def serialize_item_snapshot_summary(snapshot):
    if snapshot is None:
        return None

    return {
        "fetched_at": snapshot.fetched_at,
        "marketplace": snapshot.marketplace,
        "is_empty": snapshot.total_listings_count == 0,
        "fields": [
            {
                "field": field,
                "label": label,
                "display_value": _format_snapshot_summary_value(field, snapshot),
                "help": _serialize_item_score_help(field),
            }
            for field, label in ITEM_SNAPSHOT_SUMMARY_FIELDS
        ],
    }


def serialize_item_score_detail(score_result):
    if not score_result:
        return {"scorable": False, "reason_message": "Score is unavailable."}

    if not score_result.get("scorable"):
        reason = score_result.get("reason", "")
        return {
            "scorable": False,
            "reason": reason,
            "reason_message": ITEM_SCORE_SKIP_REASONS.get(
                reason,
                reason.replace("_", " ").title() or "This item cannot be scored yet.",
            ),
        }

    components = score_result.get("components") or {}
    adjusted_score = score_result.get("adjusted_score")
    raw_score = score_result.get("raw_score")
    snapshot_metrics = score_result.get("snapshot_metrics") or {}

    summary_metrics = [
        {
            "field": "adjusted_score",
            "label": "Adjusted score",
            "display_value": format_lot_metric_value("lot_score", adjusted_score),
            "tone_class": lot_score_tone_class(adjusted_score),
            "large": True,
            "help": _serialize_item_score_help("adjusted_score"),
        },
        {
            "field": "raw_score",
            "label": "Raw score",
            "display_value": format_lot_metric_value("lot_score", raw_score),
            "tone_class": lot_score_tone_class(raw_score),
            "large": True,
            "help": _serialize_item_score_help("raw_score"),
        },
        {
            "field": "data_integrity_multiplier",
            "label": "Data integrity multiplier",
            "display_value": (
                str(score_result.get("data_integrity_multiplier"))
                if score_result.get("data_integrity_multiplier") is not None
                else None
            ),
            "tone_class": "",
            "large": False,
            "help": _serialize_item_score_help("data_integrity_multiplier"),
        },
    ]

    return {
        "scorable": True,
        "adjusted_score": adjusted_score,
        "raw_score": raw_score,
        "adjusted_score_display": format_lot_metric_value("lot_score", adjusted_score),
        "raw_score_display": format_lot_metric_value("lot_score", raw_score),
        "adjusted_score_tone_class": lot_score_tone_class(adjusted_score),
        "raw_score_tone_class": lot_score_tone_class(raw_score),
        "data_integrity_multiplier": score_result.get("data_integrity_multiplier"),
        "marketplace": score_result.get("marketplace"),
        "quantity": score_result.get("quantity"),
        "summary_metrics": [
            metric for metric in summary_metrics if metric["display_value"] is not None
        ],
        "components": [
            {
                "field": field,
                "label": label,
                "display_value": format_item_score_component(field, components.get(field)),
                "help": _serialize_item_score_help(field),
            }
            for field, label in ITEM_SCORE_COMPONENT_FIELDS
            if components.get(field) is not None
        ],
        "snapshot_metrics": {
            "lowest_active_price": snapshot_metrics.get("lowest_active_price"),
            "lowest_active_price_display": (
                f"${snapshot_metrics['lowest_active_price']}"
                if snapshot_metrics.get("lowest_active_price") is not None
                else None
            ),
            "liquidation_saturation_penalty": snapshot_metrics.get(
                "liquidation_saturation_penalty",
            ),
        },
    }


def serialize_item_detail_context(item, *, score_result=None, snapshot=None):
    manifest_retail_total = manifest_line_retail_total(item)
    quantity = max(int(item.quantity or 1), 1)
    lowest_active_price = snapshot.lowest_active_price if snapshot else None
    estimated_line_resale = None

    if lowest_active_price is not None:
        estimated_line_resale = lowest_active_price * quantity

    return {
        "manifest_retail_total": manifest_retail_total,
        "manifest_retail_total_display": (
            f"${manifest_retail_total}" if manifest_retail_total is not None else None
        ),
        "estimated_line_resale": estimated_line_resale,
        "estimated_line_resale_display": (
            f"${estimated_line_resale}" if estimated_line_resale is not None else None
        ),
        "estimated_line_resale_help": _serialize_item_score_help("estimated_line_resale"),
        "item_score": serialize_item_score_detail(score_result),
        "snapshot_summary": serialize_item_snapshot_summary(snapshot),
        "product_identifiers": list(item.product.identifiers.all()) if item.product_id else [],
        "item_identifiers": list(item.identifiers.all()),
        "raw_data_json": (
            json.dumps(item.raw_data, indent=2, sort_keys=True)
            if item.raw_data is not None
            else None
        ),
    }


def _serialize_help(field, help_info):
    if help_info is None:
        return None
    payload = {
        "field": field,
        "title": help_info["title"],
        "summary": help_info["summary"],
        "details": help_info["details"],
        "interpretation": help_info["interpretation"],
    }
    return {
        **payload,
        "json": json.dumps(payload),
    }


def _serialize_metric_help(field):
    return _serialize_help(field, get_lot_metric_help(field))


def _serialize_item_score_help(field):
    return _serialize_help(field, get_item_score_help(field))


def serialize_lot_score_summary(score_result):
    if score_result is None:
        return None

    metrics = score_result.get("lot_metrics") or {}
    composite_score = metrics.get("composite_lot_score")
    lot_score = score_result.get("lot_score")
    scored_at = score_result.get("scored_at")

    return {
        "lot_score": lot_score,
        "composite_lot_score": composite_score,
        "lot_score_display": format_lot_metric_value("lot_score", lot_score),
        "composite_lot_score_display": format_lot_metric_value(
            "lot_score",
            composite_score,
        ),
        "lot_score_tone_class": lot_score_tone_class(lot_score),
        "composite_lot_score_tone_class": lot_score_tone_class(composite_score),
        "scorable_items": score_result.get("scorable_items"),
        "skipped_items": score_result.get("skipped_items"),
        "total_items": score_result.get("total_items"),
        "total_units": score_result.get("total_units"),
        "marketplace": score_result.get("marketplace"),
        "scored_at": scored_at,
        "scored_at_display": date_format(scored_at, "M j, Y g:i A") if scored_at else None,
        "has_score": lot_score is not None or composite_score is not None,
        "summary_metrics": [
            {
                "field": field,
                "label": label,
                "display_value": display_value,
                "tone_class": tone_class,
                "large": field in {"composite_lot_score", "lot_score"},
                "help": _serialize_metric_help(field),
            }
            for field, label, display_value, tone_class in (
                (
                    "composite_lot_score",
                    "Composite lot score",
                    format_lot_metric_value("lot_score", composite_score),
                    lot_score_tone_class(composite_score),
                ),
                (
                    "lot_score",
                    "Item lot score",
                    format_lot_metric_value("lot_score", lot_score),
                    lot_score_tone_class(lot_score),
                ),
                (
                    "scorable_items",
                    "Scorable items",
                    (
                        f"{score_result.get('scorable_items')} / {score_result.get('total_items')}"
                        if score_result.get("scorable_items") is not None
                        and score_result.get("total_items") is not None
                        else None
                    ),
                    "",
                ),
                (
                    "total_units",
                    "Scored units",
                    str(score_result.get("total_units"))
                    if score_result.get("total_units") is not None
                    else None,
                    "",
                ),
            )
            if display_value is not None
        ],
        "metrics": [
            {
                "field": field,
                "label": label,
                "value": metrics.get(field),
                "display_value": format_lot_metric_value(field, metrics.get(field)),
                "help": _serialize_metric_help(field),
            }
            for field, label in LOT_METRIC_FIELDS
            if metrics.get(field) is not None
        ],
    }


def serialize_catalog_item(item):
    return {
        "id": item.id,
        "raw_title": item.raw_title,
        "manufacturer": item.manufacturer or "",
        "upc": item.get_identifier_value(IdentifierType.UPC) or "",
        "quantity": item.quantity,
        "supplier_unit_cost": (
            str(item.supplier_unit_cost) if item.supplier_unit_cost is not None else None
        ),
        "weight_lbs": str(item.weight_lbs) if item.weight_lbs is not None else None,
        "enrichment_status": item.enrichment_status,
        "enrichment_label": item.get_enrichment_status_display(),
        "badge_class": enrichment_badge_class(item.enrichment_status),
        "product_title": item.product.title if item.product_id else None,
        "product_brand": item.product.brand if item.product_id else None,
        "has_raw_data": bool(item.raw_data),
        "enrichment_error": item.enrichment_error,
    }


def serialize_batch_counts(batch):
    return {
        "item_count": batch.item_count,
        "matched_count": batch.matched_count,
        "pending_count": batch.pending_count,
        "not_found_count": batch.not_found_count,
        "error_count": batch.error_count,
    }
