"""Reusable GraphQL mutations and remote lookup helpers for outbound operations."""
import re
import uuid

from .client import GraphQLError, gid
from .imports import PAGE, nested

ERRORS = 'userErrors { field message }'


def mutate(client, name, declarations, arguments, selection, variables):
    """Execute a mutation and return only a successful, nonempty payload."""
    query = 'mutation(%s) { %s(%s) { %s %s } }' % (declarations, name, arguments, selection, ERRORS)
    payload = client.execute(query, variables, mutation=True).get(name)
    if not isinstance(payload, dict):
        raise GraphQLError('Missing mutation payload: %s' % name)
    return payload


def sku_matches(client, sku):
    """Return exact SKU matches, never trust search tokenization for identity."""
    if not sku:
        return []
    escaped = sku.replace('\\', '\\\\').replace('"', '\\"')
    query = ('query($first: Int!, $after: String, $query: String!) { '
             'productVariants(first: $first, after: $after, query: $query) '
             '{ nodes { id sku product { id } } %s } }' % PAGE)
    return [item for item in client.pages(query, ('productVariants',), {'query': 'sku:"%s"' % escaped})
            if item.get('sku') == sku]


def product_by_handle(client, handle):
    """Resolve the exact deterministic remote export handle after ambiguous writes."""
    if not re.fullmatch(r'[a-z0-9-]+', handle):
        raise GraphQLError('Invalid export handle.')
    result = client.execute('query($identifier: ProductIdentifierInput!) { productByIdentifier(identifier: $identifier) { id handle tags } }',
                            {'identifier': {'handle': handle}})
    return result.get('productByIdentifier')


def inventory_level(client, item, location):
    """Read the compare-and-set quantity at exactly one location."""
    result = client.execute('query($id: ID!, $location: ID!) { inventoryItem(id: $id) '
                            '{ id tracked inventoryLevel(locationId: $location) { id quantities(names: ["available"]) { name quantity } } } }',
                            {'id': gid('InventoryItem', item), 'location': gid('Location', location)})
    inventory = result.get('inventoryItem')
    if not inventory or not inventory.get('tracked'):
        raise GraphQLError('Inventory item missing or not tracked.')
    return inventory.get('inventoryLevel')


def set_stock(client, item, location, quantity, allow_activate=False):
    """Use absolute compare-and-set quantities; activation needs explicit location opt-in."""
    level = inventory_level(client, item, location)
    if not level:
        if not allow_activate:
            raise GraphQLError('Inventory item is not active at this location. Activate it in Shopify or authorize inventory activation on the mapped location.')
        mutate(client, 'inventoryActivate', '$item: ID!, $location: ID!',
               'inventoryItemId: $item, locationId: $location', 'inventoryLevel { id }',
               {'item': gid('InventoryItem', item), 'location': gid('Location', location)})
        level = inventory_level(client, item, location)
    current = next((q['quantity'] for q in (level or {}).get('quantities', []) if q['name'] == 'available'), None)
    if current is None:
        raise GraphQLError('Inventory available quantity unavailable.')
    if current == quantity:
        return
    variables = {'input': {
        'name': 'available', 'reason': 'correction', 'quantities': [{
            'inventoryItemId': gid('InventoryItem', item), 'locationId': gid('Location', location),
            'quantity': quantity, 'compareQuantity': current}]}}
    # Shopify 2026-04+ requires an idempotency key for this absolute adjustment.
    version = client.url.split('/admin/api/')[1].split('/')[0]
    if version >= '2026-04':
        row = variables['input']['quantities'][0]
        row['changeFromQuantity'] = row.pop('compareQuantity')
        variables['key'] = str(uuid.uuid4())
        variables['key'] = str(uuid.uuid4())
        query = ('mutation($input: InventorySetQuantitiesInput!, $key: String!) { '
                 'inventorySetQuantities(input: $input) @idempotent(key: $key) '
                 '{ inventoryAdjustmentGroup { createdAt } userErrors { field message } } }')
        if not client.execute(query, variables, mutation=True).get('inventorySetQuantities'):
            raise GraphQLError('Inventory mutation returned no result.')
    else:
        mutate(client, 'inventorySetQuantities', '$input: InventorySetQuantitiesInput!', 'input: $input',
               'inventoryAdjustmentGroup { createdAt }', variables)



def fulfillment_details(client, order_gid):
    """Fetch full fulfillment line and tracking references for reconciliation."""
    query = ('query($id: ID!) { order(id: $id) { fulfillments { id status createdAt '
             'location { id } trackingInfo { company number url } } } }')
    order = client.execute(query, {'id': gid('Order', order_gid)}).get('order')
    if not order:
        raise GraphQLError('Cannot retrieve Shopify order fulfillments.')
    result = order['fulfillments']
    for shipment in result:
        shipment['lines'] = nested(client, 'fulfillment', shipment['id'], 'fulfillmentLineItems',
                                    'id quantity lineItem { id }')
    return result
