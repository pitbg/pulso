from decimal import Decimal

from django import template
from django.utils.formats import number_format

register = template.Library()


@register.filter
def euros(cents):
    amount = Decimal(cents) / 100
    return f"{number_format(amount, decimal_pos=2, force_grouping=True)} €"


@register.filter
def ticket_date(value):
    return value.replace(".", "") if value else ""
