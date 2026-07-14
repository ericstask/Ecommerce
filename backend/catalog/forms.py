from django import forms

from catalog.models import LotFilterPreference


class LotFilterPreferenceForm(forms.ModelForm):
    class Meta:
        model = LotFilterPreference
        fields = [
            "require_positive_profit",
            "min_composite_lot_score",
            "min_gross_margin_percent",
            "min_estimated_gross_profit",
            "min_scorable_unit_coverage_percent",
            "max_asking_price_to_retail_ratio",
            "min_estimated_resale_multiple",
            "max_category_concentration_index",
            "hide_rejected_batches",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs.setdefault("class", "form-check-input")
            else:
                field.widget.attrs.setdefault("class", "form-control")
                field.widget.attrs.setdefault("step", "any")
