"""
Buyer-policy filter layer applied on top of lot scoring.

Scoring is measurement; these rules turn scored lots into pass/reject verdicts
based on the single global :class:`~catalog.models.LotFilterPreference` row.
"""
from decimal import Decimal, InvalidOperation

from catalog.models import LotFilterPreference

MIN = "min"
MAX = "max"

# Each rule maps a preference field to a lot metric and a comparison direction.
# ``direction`` MIN means "actual must be >= threshold"; MAX means "<= threshold".
FILTER_RULES = (
    {
        "pref_field": "min_composite_lot_score",
        "metric_key": "composite_lot_score",
        "direction": MIN,
        "label": "Composite lot score",
        "unit": "",
    },
    {
        "pref_field": "min_gross_margin_percent",
        "metric_key": "estimated_gross_margin_percent",
        "direction": MIN,
        "label": "Estimated gross margin",
        "unit": "%",
    },
    {
        "pref_field": "min_estimated_gross_profit",
        "metric_key": "estimated_gross_profit",
        "direction": MIN,
        "label": "Estimated gross profit",
        "unit": "$",
    },
    {
        "pref_field": "min_scorable_unit_coverage_percent",
        "metric_key": "scorable_unit_coverage_percent",
        "direction": MIN,
        "label": "Scorable unit coverage",
        "unit": "%",
    },
    {
        "pref_field": "max_asking_price_to_retail_ratio",
        "metric_key": "asking_price_to_retail_ratio",
        "direction": MAX,
        "label": "Ask price / retail ratio",
        "unit": "",
    },
    {
        "pref_field": "min_estimated_resale_multiple",
        "metric_key": "estimated_resale_multiple",
        "direction": MIN,
        "label": "Estimated resale multiple",
        "unit": "x",
    },
    {
        "pref_field": "max_category_concentration_index",
        "metric_key": "category_concentration_index",
        "direction": MAX,
        "label": "Category concentration index",
        "unit": "",
    },
)

# Verdict statuses.
PASSED = "passed"
REJECTED = "rejected"
INCOMPLETE = "incomplete"
NO_RULES = "no_rules"
UNSCORED = "unscored"

VERDICT_BADGES = {
    PASSED: {"label": "Passed", "css_class": "text-bg-success"},
    REJECTED: {"label": "Rejected", "css_class": "text-bg-danger"},
    INCOMPLETE: {"label": "Incomplete", "css_class": "text-bg-warning"},
    NO_RULES: {"label": "No filters", "css_class": "text-bg-secondary"},
    UNSCORED: {"label": "Not scored", "css_class": "text-bg-light"},
}


def get_preferences():
    return LotFilterPreference.load()


# Fields a preset fully controls. Applying a preset overwrites all of them so
# the resulting policy is exactly what the profile describes (no leftovers).
PRESET_FIELDS = (
    "require_positive_profit",
    "min_composite_lot_score",
    "min_gross_margin_percent",
    "min_estimated_gross_profit",
    "min_scorable_unit_coverage_percent",
    "max_asking_price_to_retail_ratio",
    "min_estimated_resale_multiple",
    "max_category_concentration_index",
    "hide_rejected_batches",
)

PRESETS = {
    "conservative": {
        "label": "Conservative",
        "description": (
            "Low-risk buying. Demands positive profit, strong scores and margins, "
            "high data coverage, and a cheap ask relative to retail. Hides rejects."
        ),
        "values": {
            "require_positive_profit": True,
            "min_composite_lot_score": Decimal("70"),
            "min_gross_margin_percent": Decimal("35"),
            "min_estimated_gross_profit": Decimal("250"),
            "min_scorable_unit_coverage_percent": Decimal("70"),
            "max_asking_price_to_retail_ratio": Decimal("0.35"),
            "min_estimated_resale_multiple": Decimal("1.5"),
            "max_category_concentration_index": Decimal("0.5"),
            "hide_rejected_batches": True,
        },
    },
    "balanced": {
        "label": "Balanced",
        "description": (
            "A middle ground. Still requires positive profit and a reasonable score, "
            "but tolerates thinner coverage and higher ask/retail than Conservative."
        ),
        "values": {
            "require_positive_profit": True,
            "min_composite_lot_score": Decimal("55"),
            "min_gross_margin_percent": Decimal("20"),
            "min_estimated_gross_profit": Decimal("100"),
            "min_scorable_unit_coverage_percent": Decimal("50"),
            "max_asking_price_to_retail_ratio": Decimal("0.50"),
            "min_estimated_resale_multiple": Decimal("1.2"),
            "max_category_concentration_index": Decimal("0.70"),
            "hide_rejected_batches": False,
        },
    },
    "aggressive": {
        "label": "Aggressive",
        "description": (
            "High risk tolerance for upside. Only a light score floor and a "
            "break-even resale multiple; accepts sparse data and concentration."
        ),
        "values": {
            "require_positive_profit": False,
            "min_composite_lot_score": Decimal("40"),
            "min_gross_margin_percent": None,
            "min_estimated_gross_profit": None,
            "min_scorable_unit_coverage_percent": Decimal("25"),
            "max_asking_price_to_retail_ratio": None,
            "min_estimated_resale_multiple": Decimal("1.0"),
            "max_category_concentration_index": None,
            "hide_rejected_batches": False,
        },
    },
    "clear": {
        "label": "No filters",
        "description": "Disable every rule. Every scored lot passes.",
        "values": {
            "require_positive_profit": False,
            "min_composite_lot_score": None,
            "min_gross_margin_percent": None,
            "min_estimated_gross_profit": None,
            "min_scorable_unit_coverage_percent": None,
            "max_asking_price_to_retail_ratio": None,
            "min_estimated_resale_multiple": None,
            "max_category_concentration_index": None,
            "hide_rejected_batches": False,
        },
    },
}


def list_presets():
    """Preset metadata for the UI (order: conservative -> aggressive -> clear)."""
    return [
        {"key": key, "label": preset["label"], "description": preset["description"]}
        for key, preset in PRESETS.items()
    ]


def apply_preset(preferences, key):
    """Overwrite all preset-controlled fields on ``preferences`` and save."""
    preset = PRESETS.get(key)
    if preset is None:
        return None

    for field in PRESET_FIELDS:
        setattr(preferences, field, preset["values"][field])
    preferences.save()
    return preset


def _to_decimal(value):
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None


def _format_value(value, unit):
    if value is None:
        return "n/a"
    if unit == "$":
        return f"${value}"
    if unit == "%":
        return f"{value}%"
    if unit == "x":
        return f"{value}x"
    return str(value)


def _active_checks(preferences):
    """Yield (rule, threshold) for every enabled threshold rule."""
    for rule in FILTER_RULES:
        threshold = getattr(preferences, rule["pref_field"])
        if threshold is not None:
            yield rule, _to_decimal(threshold)


def evaluate_lot_metrics(lot_metrics, preferences=None):
    """
    Apply the buyer-policy rules to a lot's metrics dict.

    Returns a verdict dict with a status, human-readable failures, and any
    checks that could not be evaluated because the metric was missing.
    """
    if preferences is None:
        preferences = get_preferences()

    if not lot_metrics:
        return {
            "status": UNSCORED,
            "badge": VERDICT_BADGES[UNSCORED],
            "failures": [],
            "unknowns": [],
            "active_rule_count": 0,
        }

    failures = []
    unknowns = []
    active_rule_count = 0

    if preferences.require_positive_profit:
        active_rule_count += 1
        profit = _to_decimal(lot_metrics.get("estimated_gross_profit"))
        if profit is None:
            unknowns.append({
                "label": "Positive profit required",
                "metric_key": "estimated_gross_profit",
            })
        elif profit <= 0:
            failures.append({
                "label": "Positive profit required",
                "metric_key": "estimated_gross_profit",
                "threshold_display": "$0",
                "actual_display": _format_value(profit, "$"),
                "message": f"Estimated gross profit {_format_value(profit, '$')} is not positive.",
            })

    for rule, threshold in _active_checks(preferences):
        active_rule_count += 1
        actual = _to_decimal(lot_metrics.get(rule["metric_key"]))

        if actual is None:
            unknowns.append({"label": rule["label"], "metric_key": rule["metric_key"]})
            continue

        if rule["direction"] == MIN:
            failed = actual < threshold
            comparator = "below minimum"
        else:
            failed = actual > threshold
            comparator = "above maximum"

        if failed:
            threshold_display = _format_value(threshold, rule["unit"])
            actual_display = _format_value(actual, rule["unit"])
            failures.append({
                "label": rule["label"],
                "metric_key": rule["metric_key"],
                "threshold_display": threshold_display,
                "actual_display": actual_display,
                "message": (
                    f"{rule['label']} {actual_display} is {comparator} "
                    f"{threshold_display}."
                ),
            })

    if active_rule_count == 0:
        status = NO_RULES
    elif failures:
        status = REJECTED
    elif unknowns:
        status = INCOMPLETE
    else:
        status = PASSED

    return {
        "status": status,
        "badge": VERDICT_BADGES[status],
        "failures": failures,
        "unknowns": unknowns,
        "active_rule_count": active_rule_count,
    }


def preference_summary(preferences=None):
    """Human-readable list of the active rules, for the preferences page."""
    if preferences is None:
        preferences = get_preferences()

    rules = []
    if preferences.require_positive_profit:
        rules.append("Estimated gross profit must be positive.")

    for rule, threshold in _active_checks(preferences):
        bound = "at least" if rule["direction"] == MIN else "at most"
        rules.append(
            f"{rule['label']} must be {bound} {_format_value(threshold, rule['unit'])}.",
        )
    return rules
