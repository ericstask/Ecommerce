from pathlib import Path

from django import template

from catalog.models import IdentifierType
from catalog.presentation import enrichment_badge_class

register = template.Library()

register.filter("enrichment_badge_class", enrichment_badge_class)


@register.filter
def basename(value):
    if not value:
        return ""
    return Path(str(value)).name


@register.filter
def item_upc(item):
    return item.get_identifier_value(IdentifierType.UPC)
