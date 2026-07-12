import math

def clean_value(value):
    """Normalize a pandas cell value to None or a stripped string."""
    if isinstance(value, float) and math.isnan(value):
        return None

    if isinstance(value, str):
        value = value.strip()
        if value == "":
            return None

    return value