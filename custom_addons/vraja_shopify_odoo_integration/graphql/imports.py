"""GraphQL selections and detail pagination for the three staged imports."""
from .client import gid, GraphQLError

PAGE = 'pageInfo { hasNextPage endCursor }'
ADDRESS = 'id firstName lastName company address1 address2 city province provinceCode country countryCodeV2 zip phone'
MONEY = 'shopMoney { amount currencyCode }'
PRODUCT = '''
id title descriptionHtml handle status productType vendor tags createdAt updatedAt
options { id name position values }
'''
VARIANT = '''
id title sku barcode price compareAtPrice selectedOptions { name value }
inventoryPolicy taxable image { id url }
inventoryItem { id tracked measurement { weight { value unit } } }
'''
CUSTOMER = '''
id displayName firstName lastName defaultEmailAddress { emailAddress } defaultPhoneNumber { phoneNumber }
tags note state createdAt updatedAt defaultAddress { %s }
''' % ADDRESS
ORDER = '''
id name createdAt updatedAt cancelledAt closedAt test displayFinancialStatus displayFulfillmentStatus
currencyCode taxesIncluded tags note paymentGatewayNames
customer { id } email phone billingAddress { %s } shippingAddress { %s }
currentTotalPriceSet { %s } currentSubtotalPriceSet { %s } currentTotalTaxSet { %s }
transactions(first: 100) { id kind status gateway processedAt parentTransaction { id } amountSet { %s } }
''' % (ADDRESS, ADDRESS, MONEY, MONEY, MONEY, MONEY)
TAX = 'title rate priceSet { %s }' % MONEY
LINE = '''
id name title sku quantity currentQuantity requiresShipping taxable isGiftCard
product { id } variant { id }
originalUnitPriceSet { %s } discountAllocations { allocatedAmountSet { %s } }
taxLines { %s }
''' % (MONEY, MONEY, TAX)
SHIPPING = 'id title discountedPriceSet { %s } taxLines { %s }' % (MONEY, TAX)
FULFILLMENT = 'id status assignedLocation { location { id } }'
FULFILLMENT_LINE = 'id remainingQuantity totalQuantity lineItem { id }'


def detail(client, root, resource, ref, selection):
    """Fetch one typed object, failing rather than treating missing records as success."""
    data = client.execute('query($id: ID!) { %s(id: $id) { %s } }' % (root, selection),
                          {'id': gid(resource, ref)})
    if not data.get(root):
        raise GraphQLError('Shopify %s is unavailable.' % resource)
    return data[root]


def nested(client, root, ref, connection, selection):
    """Fetch all nested nodes independently to keep query cost bounded."""
    query = ('query($id: ID!, $first: Int!, $after: String) { %s(id: $id) { '
             '%s(first: $first, after: $after) { nodes { %s } %s } } }'
             % (root, connection, selection, PAGE))
    return list(client.pages(query, (root, connection), {'id': ref}))


def refs(client, root, search):
    """Stream root IDs rather than holding the entire catalog in memory."""
    query = ('query($first: Int!, $after: String, $query: String) { '
             '%s(first: $first, after: $after, query: $query) { nodes { id } %s } }'
             % (root, PAGE))
    for node in client.pages(query, (root,), {'query': search}):
        yield node['id']


def product(client, ref, images=False):
    """Load product, all variants and optional image media."""
    data = detail(client, 'product', 'Product', ref, PRODUCT)
    data['variants'] = nested(client, 'product', data['id'], 'variants', VARIANT + (' requiresComponents' if getattr(client,'bundle_enabled',False) else ''))
    data['media'] = nested(client, 'product', data['id'], 'media',
                           'id ... on MediaImage { image { id url } }') if images else []
    return data


def customer(client, ref):
    """Load customer and every address, including default address."""
    data = detail(client, 'customer', 'Customer', ref, CUSTOMER)
    data['addresses'] = nested(client, 'customer', data['id'], 'addressesV2', ADDRESS)
    return data


def order(client, ref):
    """Load order plus all line items, shipping charges and fulfillment allocations."""
    data = detail(client, 'order', 'Order', ref, ORDER)
    selection = LINE + (' lineItemGroup { id title quantity variantId }' if getattr(client,'bundle_enabled',False) else '')
    data['lineItems'] = nested(client, 'order', data['id'], 'lineItems', selection)
    data['shippingLines'] = nested(client, 'order', data['id'], 'shippingLines', SHIPPING)
    data['fulfillmentOrders'] = nested(client, 'order', data['id'], 'fulfillmentOrders', FULFILLMENT)
    for fulfillment in data['fulfillmentOrders']:
        fulfillment['lineItems'] = nested(client, 'fulfillmentOrder', fulfillment['id'],
                                          'lineItems', FULFILLMENT_LINE)
    return data


def named_refs(client, root, search):
    """Stream stable IDs and human labels without fetching customer personal data."""
    label = 'name displayFulfillmentStatus' if root == 'orders' else 'title' if root == 'products' else 'displayName firstName lastName'
    query = 'query($first:Int!,$after:String,$query:String){ %s(first:$first,after:$after,query:$query){ nodes { id %s } %s }}' % (root,label,PAGE)
    yield from client.pages(query,[root],{'query':search})
