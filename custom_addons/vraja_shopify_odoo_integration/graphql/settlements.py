"""Shopify Payments and fixed bundle read-only GraphQL queries and accounting arithmetic."""
from decimal import Decimal, InvalidOperation
from collections import Counter
from .client import GraphQLError, legacy_id
from .imports import PAGE, nested

PAYOUT = 'id issuedAt createdAt status transactionType externalTraceId net { amount currencyCode }'
BALANCE = ('id type test transactionDate amount { amount currencyCode } fee { amount currencyCode } '
           'net { amount currencyCode } associatedPayout { id status } associatedOrder { id } sourceOrderTransactionId sourceId sourceType adjustmentReason')
DISPUTE = 'id amount { amount currencyCode } status type initiatedAt evidenceDueBy finalizedOn reasonDetails { reason } order { id }'
COMPONENT = 'id quantity productVariant { id sku product { id } }'


def account_rows(client, connection, selection, search=False):
    """Page the Shopify Payments account; missing access is an explicit error."""
    declaration = ', $query: String' if search else ''
    argument = ', query: $query' if search else ''
    query = ('query($first: Int!, $after: String' + declaration + ') { shopifyPaymentsAccount { '
             + connection + '(first: $first, after: $after' + argument + ') { nodes { ' + selection + ' } ' + PAGE + ' } } }')
    return client.pages(query, ('shopifyPaymentsAccount', connection), {'query':search} if search else {})


def bundle_variants(client, product_ref):
    """Read native parent variants and their actual component relationships."""
    from .client import gid
    variants = nested(client, 'product', gid('Product', product_ref), 'variants', 'id sku requiresComponents')
    for variant in variants:
        if variant['requiresComponents']:
            variant['components'] = nested(client, 'productVariant', variant['id'], 'productVariantComponents', COMPONENT)
            yield variant


def decimal_amount(value):
    """Reject missing, invalid and non-finite financial amounts."""
    try:
        result = Decimal(str(value['amount']))
    except (KeyError, TypeError, InvalidOperation):
        raise GraphQLError('Invalid settlement monetary amount.') from None
    if not result.is_finite():
        raise GraphQLError('Non-finite settlement amount.')
    return result


def money_triplet(row):
    """Return signed gross, fee, net and a single currency without mixing units."""
    parts = [row[k] for k in ('amount', 'fee', 'net')]
    currencies = {p['currencyCode'] for p in parts}
    if len(currencies) != 1:
        raise GraphQLError('Mixed settlement transaction currencies.')
    return (*[decimal_amount(p) for p in parts], currencies.pop())


def classification(raw):
    """Normalize only known transaction categories; unknowns require review."""
    return {'CHARGE':'receipt', 'REFUND':'refund', 'DISPUTE_WITHDRAWAL':'dispute',
            'DISPUTE_REVERSAL':'dispute', 'CHARGEBACK_FEE':'dispute_fee', 'CHARGEBACK_FEE_REFUND':'dispute_fee',
            'STRIPE_FEE':'fee', 'APPLICATION_FEE_REFUND':'fee', 'ADJUSTMENT':'adjustment',
            'RESERVED_FUNDS':'reserve', 'RESERVED_FUNDS_REVERSAL':'reserve', 'RESERVED_FUNDS_WITHDRAWAL':'reserve',
            'CHARGEBACK_HOLD':'reserve','CHARGEBACK_HOLD_RELEASE':'reserve','TRANSFER':'transfer'}.get(raw, 'unknown')



def complete_kits(components):
    """Compute complete virtual kits from stock and positive per-kit requirements."""
    from math import floor
    if not components or any(required <= 0 for available, required in components):
        raise GraphQLError('Bundle requires positive component quantities.')
    return max(0, min(floor(max(0, available) / required) for available, required in components))


def validate_group(expected, actual, count):
    """Require exact component quantities; preserve actual Shopify line identity."""
    if count <= 0 or not expected or Counter({k: v * count for k, v in expected.items()}) != Counter(actual):
        raise GraphQLError('Bundle order composition differs from approved mapping.')
