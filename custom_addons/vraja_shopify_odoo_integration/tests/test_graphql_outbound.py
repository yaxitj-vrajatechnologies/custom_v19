"""Mocked checks for outbound operations and irreversible mutation safety."""
import unittest
from unittest.mock import Mock, patch

import requests
from graphql.client import Client, GraphQLError
from graphql import outbound, imports


class OutboundTests(unittest.TestCase):
    """Cover API helper behavior without a live shop or Odoo runtime."""

    def setUp(self):
        """Create a fake client representing a single store."""
        self.client = Mock()
        self.client.url = 'https://demo.myshopify.com/admin/api/2026-10/graphql.json'

    def test_sku_match_exact(self):
        """Search results with similar SKUs must not match a requested SKU."""
        self.client.pages.return_value = iter([{'sku': 'A', 'id': '1'}, {'sku': 'AA', 'id': '2'}])
        self.assertEqual(outbound.sku_matches(self.client, 'A'), [{'sku': 'A', 'id': '1'}])

    def test_empty_sku_no_match(self):
        """Never search a remote product based on an empty SKU."""
        self.assertEqual(outbound.sku_matches(self.client, ''), [])
        self.client.pages.assert_not_called()

    def test_inventory_no_change(self):
        """Do not issue a mutation if remote quantity already equals calculated stock."""
        self.client.execute.return_value = {'inventoryItem': {'tracked': True, 'inventoryLevel': {
            'quantities': [{'name': 'available', 'quantity': 70}]}}}
        outbound.set_stock(self.client, '123', '456', 70)
        self.assertEqual(self.client.execute.call_count, 1)

    def test_inventory_compare_and_set(self):
        """Use exact item/location references, current quantity and idempotency key."""
        self.client.execute.side_effect = [
            {'inventoryItem': {'tracked': True, 'inventoryLevel': {'quantities': [{'name': 'available', 'quantity': 11}]}}},
            {'inventorySetQuantities': {'inventoryAdjustmentGroup': {'createdAt': '2026-12-16'}}}]
        outbound.set_stock(self.client, '123', '456', 0)
        args, kwargs = self.client.execute.call_args
        self.assertTrue(kwargs['mutation'])
        self.assertIn('@idempotent', args[0])
        data = args[1]['input']['quantities'][0]
        self.assertEqual(data['inventoryItemId'], 'gid://shopify/InventoryItem/123')
        self.assertEqual(data['locationId'], 'gid://shopify/Location/456')
        self.assertEqual(data['compareQuantity'], 11)
        self.assertEqual(data['quantity'], 0)

    def test_inventory_missing_tracking(self):
        """Do not activate or change an untracked item."""
        self.client.execute.return_value = {'inventoryItem': {'tracked': False}}
        with self.assertRaises(GraphQLError):
            outbound.set_stock(self.client, '123', '456', 10)
        self.assertEqual(self.client.execute.call_count, 1)

    def test_handle_recovery(self):
        """Recover a product using deterministic handle before creating another one."""
        self.client.execute.return_value = {'productByIdentifier': {'id': 'gid://shopify/Product/1', 'handle': 'vraja-odoo-abc'}}
        self.assertEqual(outbound.product_by_handle(self.client, 'vraja-odoo-abc')['id'], 'gid://shopify/Product/1')
        self.assertEqual(self.client.execute.call_args.args[1], {'identifier': {'handle': 'vraja-odoo-abc'}})

    def test_missing_mutation_result(self):
        """Reject missing mutation payload rather than reporting success."""
        self.client.execute.return_value = {}
        with self.assertRaises(GraphQLError):
            outbound.mutate(self.client, 'fulfillmentCreate', '$input: FulfillmentInput!', 'fulfillment: $input',
                            'fulfillment { id }', {'input': {}})

    @patch('graphql.client.requests.post', side_effect=requests.Timeout)
    def test_mutation_timeout_not_replayed(self, post):
        """A timed-out fulfillment mutation is not retried by the transport."""
        client = Client('demo.myshopify.com', 'synthetic')
        with self.assertRaisesRegex(GraphQLError, 'uncertain'):
            client.execute('mutation { fulfillmentCreate { fulfillment { id } } }', mutation=True)
        post.assert_called_once()

    def test_fulfillment_details(self):
        """Paginate actual shipped line quantities for historical orders."""
        self.client.execute.return_value = {'order': {'fulfillments': [{'id': 'gid://shopify/Fulfillment/1', 'status': 'SUCCESS'}]}}
        self.client.pages.return_value = iter([{'quantity': 2, 'lineItem': {'id': 'gid://shopify/LineItem/1'}}])
        shipments = outbound.fulfillment_details(self.client, '123')
        self.assertEqual(shipments[0]['lines'][0]['quantity'], 2)
        self.assertEqual(self.client.pages.call_args.args[1], ('fulfillment', 'fulfillmentLineItems'))

    def test_order_transaction_selection(self):
        """Order selection contains capture/sale transaction IDs and amount currency."""
        self.assertIn('transactions(first: 100)', imports.ORDER)
        self.assertIn('parentTransaction { id }', imports.ORDER)
        self.assertIn('currencyCode', imports.ORDER)


class InventoryActivationTests(unittest.TestCase):
    """Require explicit authorization before activating a new location/item pair."""
    def test_activation_opt_in(self):
        """Missing inventory level must not trigger an unsolicited mutation."""
        client=Mock()
        client.execute.return_value={'inventoryItem':{'tracked':True,'inventoryLevel':None}}
        with self.assertRaises(GraphQLError):
            outbound.set_stock(client,'1','2',10)
        self.assertEqual(client.execute.call_count,1)
