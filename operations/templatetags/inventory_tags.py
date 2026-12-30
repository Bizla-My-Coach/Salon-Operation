from django import template

from ..inventory import show

register = template.Library()


@register.filter
def qty(value):
    """Stock quantity without trailing zeros: 12.500 -> 12.5."""
    return show(value) if value is not None else ''
