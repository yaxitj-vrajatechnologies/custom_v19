"""Standalone regression tests for notification redaction and receipt evidence."""
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace
from graphql.alerts import category, safe_message
from graphql.inbound import return_receipt_destination
from graphql.client import GraphQLError


class AlertAndReceiptTests(unittest.TestCase):
    def test_secret_redaction(self):
        """Never include configured credentials."""
        instance = SimpleNamespace(shopify_pwd='secret-token', shopify_secret_key='secret-key', shopify_api_key='app-key')
        self.assertNotIn('secret-token', safe_message('Invalid secret-token', instance))
        self.assertNotIn('customer@example.com', safe_message('customer@example.com', instance))
        self.assertEqual(category('HTTP 429 throttled'), 'throttling')

    def test_exact_restock_dispositions(self):
        """Require full quantities and one known receiving location."""
        record = {'lines': [{'quantity': 2, 'fulfillmentLineItem': {'id': 'f1'}}],
                  'reverseFulfillmentOrders': [{'id': 'reverse1'}]}
        lines = [{'fulfillmentLineItem': {'id': 'f1'}, 'dispositions': [
            {'quantity': 2, 'type': 'RESTOCKED', 'location': {'id': 'loc1'}}]}]
        with patch('graphql.inbound.nested', return_value=lines):
            self.assertEqual(return_receipt_destination(Mock(), record), 'loc1')
            lines[0]['dispositions'][0]['quantity'] = 1
            self.assertFalse(return_receipt_destination(Mock(), record))
            lines[0]['dispositions'][0]['type'] = 'NOT_RESTOCKED'
            self.assertFalse(return_receipt_destination(Mock(), record))

    def test_requested_return_cannot_restock(self):
        """A return request alone is not a physical receipt."""
        record = {'lines': [{'quantity': 1, 'fulfillmentLineItem': {'id': 'f1'}}]}
        self.assertFalse(return_receipt_destination(Mock(), record))
