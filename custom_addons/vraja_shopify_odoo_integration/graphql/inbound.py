"""Read-only GraphQL queries for cancellations, refunds, returns, risk and stock."""
from .client import gid, GraphQLError
from .validation import decimal_amount
from .imports import detail, nested, PAGE, MONEY

REFUND_MONEY = MONEY + ' presentmentMoney { amount currencyCode }'

TRANSACTION = ('id kind status gateway processedAt parentTransaction { id } '
               'amountSet { shopMoney { amount currencyCode } presentmentMoney { amount currencyCode } }')
REFUND_LINE = ('id quantity restockType location { id } lineItem { id } '
               'subtotalSet { %s } totalTaxSet { %s }' % (REFUND_MONEY, REFUND_MONEY))
REFUND_SHIPPING = ('id shippingLine { id title } subtotalAmountSet { %s } taxAmountSet { %s }' % (REFUND_MONEY, REFUND_MONEY))
RETURN_LINE = ('... on ReturnLineItem { id quantity returnReason returnReasonNote '
               'fulfillmentLineItem { id lineItem { id } } }')
INVENTORY_STATES = ['on_hand', 'available', 'committed', 'reserved', 'incoming']


def order_summary(client, ref):
    """Read the financial and cancellation state independently of fulfillment scopes."""
    return detail(client, 'order', 'Order', ref, 'id name updatedAt cancelledAt cancelReason test '
                  'currencyCode displayFinancialStatus displayFulfillmentStatus paymentGatewayNames '
                  'currentTotalPriceSet { %s } transactions(first: 100) { %s }' % (MONEY, TRANSACTION))


def order_gateways(client, search):
    """Stream observed gateway names without inventing a global gateway API."""
    query = ('query($first: Int!, $after: String, $query: String) { orders(first:$first, after:$after, query:$query) '
             '{ nodes { paymentGatewayNames transactions(first:100) { gateway } } %s } }' % PAGE)
    for node in client.pages(query, ('orders',), {'query': search}):
        yield from set(node.get('paymentGatewayNames', []) + [txn['gateway'] for txn in node.get('transactions', []) if txn.get('gateway')])


def refunds(client, ref):
    """Fetch each refund's lines, shipping lines and transactions independently."""
    order = detail(client, 'order', 'Order', ref, 'refunds { id createdAt note totalRefundedSet { %s } }' % REFUND_MONEY)
    for refund in order.get('refunds', []):
        rid = refund['id']
        refund['lines'] = nested(client, 'refund', rid, 'refundLineItems', REFUND_LINE)
        refund['shipping'] = nested(client, 'refund', rid, 'refundShippingLines', REFUND_SHIPPING)
        refund['transactions'] = nested(client, 'refund', rid, 'transactions', TRANSACTION)
        yield refund


def returns(client, ref):
    """Fetch return lifecycle and actual original fulfillment-line references; never infer receipt."""
    for record in nested(client, 'order', gid('Order', ref), 'returns', 'id name status'):
        record['lines'] = nested(client, 'return', record['id'], 'returnLineItems', RETURN_LINE)
        # Reverse-order and delivery references are retained for operator review, not receipt evidence.
        record['reverseFulfillmentOrders'] = nested(client, 'return', record['id'],
                                                     'reverseFulfillmentOrders', 'id status')
        yield record


def risk(client, ref):
    """Read Shopify's actual risk recommendation and provider risk facts, not invented scores."""
    data = detail(client, 'order', 'Order', ref,
                  'risk { recommendation assessments { riskLevel provider { title } facts { description sentiment } } }')
    return data.get('risk')


def inventory_levels(client, location, states=None):
    """Paginate inventory levels at one explicit Shopify location."""
    query = ('query($id:ID!, $first:Int!, $after:String, $names:[String!]!) { location(id:$id) '
             '{ inventoryLevels(first:$first, after:$after) { nodes { id item { id tracked sku variant { id product { id } } } '
             'quantities(names:$names) { name quantity } } %s } } }' % PAGE)
    return client.pages(query, ('location', 'inventoryLevels'),
                        {'id': gid('Location', location), 'names': states or INVENTORY_STATES})


def inventory_snapshot(client, item, location):
    """Refresh exact physical stock before applying a prepared adjustment."""
    query = ('query($id:ID!, $loc:ID!, $names:[String!]!) { inventoryItem(id:$id) '
             '{ id tracked inventoryLevel(locationId:$loc) { quantities(names:$names) { name quantity } } } }')
    item_data = client.execute(query, {'id': gid('InventoryItem', item), 'loc': gid('Location', location),
                                      'names': ['on_hand', 'available']}).get('inventoryItem')
    if not item_data or not item_data.get('tracked') or not item_data.get('inventoryLevel'):
        raise GraphQLError('Shopify inventory level or tracking is unavailable.')
    return {entry['name']: entry['quantity'] for entry in item_data['inventoryLevel']['quantities']}


def payment_amount(transaction, currency):
    """Select the explicit Shopify money amount matching the sales order currency."""
    amounts = transaction.get('amountSet') or {}
    for key in ('presentmentMoney', 'shopMoney'):
        value = amounts.get(key) or {}
        if value.get('currencyCode') == currency:
            amount = decimal_amount(value.get('amount'))
            if amount <= 0:
                raise GraphQLError('Payment amount must be positive.')
            return float(amount)
    raise GraphQLError('Shopify transaction currency does not match order currency; reconcile manually.')


def risk_requires_review(data, policy):
    """Return conservative, configurable review decision; unavailable is not low risk."""
    if policy == 'disabled':
        return False
    recommendation = (data or {}).get('recommendation')
    levels = {assessment.get('riskLevel') for assessment in (data or {}).get('assessments', [])}
    if recommendation in {'CANCEL', 'INVESTIGATE'} or 'HIGH' in levels:
        return True
    if recommendation not in {'ACCEPT'} or not levels or not levels <= {'LOW', 'MEDIUM', 'HIGH'}:
        return policy in {'high_unknown', 'medium_unknown'}
    return policy == 'medium_unknown' and 'MEDIUM' in levels


def return_receipt_destination(client, record):
    """Verify full restocked dispositions by fulfillment line at exactly one Shopify location.

    Missing or partial disposition data never constitutes receipt evidence.
    """
    from collections import Counter
    expected = Counter()
    for line in record['lines']:
        ref = (line.get('fulfillmentLineItem') or {}).get('id')
        if not ref or line.get('quantity', 0) <= 0:
            raise GraphQLError('Return fulfillment line or quantity is missing.')
        expected[ref] += line['quantity']
    actual = Counter()
    locations = set()
    for reverse in record.get('reverseFulfillmentOrders', []):
        for line in nested(client, 'reverseFulfillmentOrder', reverse['id'], 'lineItems',
                           'id fulfillmentLineItem { id } dispositions { quantity type location { id } }'):
            ref = (line.get('fulfillmentLineItem') or {}).get('id')
            for disposition in line.get('dispositions') or []:
                if disposition.get('type') != 'RESTOCKED':
                    continue
                location = (disposition.get('location') or {}).get('id')
                quantity = disposition.get('quantity', 0)
                if not location or quantity <= 0 or ref not in expected:
                    raise GraphQLError('Unmapped reverse fulfillment disposition.')
                locations.add(location)
                actual[ref] += quantity
    return next(iter(locations)) if expected and actual == expected and len(locations) == 1 else False
