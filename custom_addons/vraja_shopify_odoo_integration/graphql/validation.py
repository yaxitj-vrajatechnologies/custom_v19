"""Pure validation routines for financial and stock allocations."""
from decimal import Decimal, InvalidOperation
from .client import GraphQLError


def decimal_amount(value):
    """Reject nonfinite, malformed monetary values rather than passing them to Odoo."""
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise GraphQLError('Invalid monetary amount.') from None
    if not result.is_finite():
        raise GraphQLError('Invalid monetary amount.')
    return result


def shipping_credit_ratio(original_total, already_credited, requested, rounding):
    """Return ratio of the original charge; never exceed its remaining gross amount."""
    total, used, amount, increment = map(decimal_amount, (original_total, already_credited, requested, rounding))
    if total <= 0 or amount <= 0 or used < 0 or increment <= 0:
        raise GraphQLError('Invalid original or refunded shipping charge.')
    if amount + used - total >= increment / 2:
        raise GraphQLError('Shipping refunds exceed the original charge.')
    return float(amount / total)


def refund_line_quantity(quantity, delivered, already_returned, rounding):
    """Do not allocate more than the remaining delivered quantity."""
    quantity, delivered, used, rounding = map(decimal_amount, (quantity, delivered, already_returned, rounding))
    if quantity <= 0 or used < 0 or delivered < 0 or rounding <= 0 or quantity + used - delivered >= rounding / 2:
        raise GraphQLError('Requested return quantity exceeds remaining delivered quantity.')
    return float(quantity)


def select_return_fulfillments(fulfillments):
    """Build exact fulfillment-line-to-fulfillment mapping and reject conflicting IDs."""
    mapping = {}
    for shipment in fulfillments:
        if shipment.get('status') != 'SUCCESS':
            continue
        for line in shipment.get('lines', []):
            ref = line.get('id')
            if not ref:
                continue
            if ref in mapping and mapping[ref] != shipment['id']:
                raise GraphQLError('Shopify fulfillment line belongs to multiple shipments.')
            mapping[ref] = shipment['id']
    return mapping
