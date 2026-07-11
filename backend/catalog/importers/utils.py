import math

def clean_value(value):
    if isinstance(value, float) and math.isnan(value):
        return None

    if isinstance(value, str):
        value = value.strip()
        if value == "":
            return None

    return value