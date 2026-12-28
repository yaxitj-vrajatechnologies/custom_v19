"""Standalone mocked Phase 3 API tests; no Odoo server or Shopify credentials required."""
import unittest
from unittest.mock import Mock
from graphql import inbound as phase3
from graphql.client import GraphQLError


class Phase3Tests(unittest.TestCase):
    def test_risk_high_without_recommendation(self):
        """High risk is held even if recommendation is missing."""
        self.assertTrue(phase3.risk_requires_review({'assessments': [{'riskLevel': 'HIGH'}]}, 'high'))

    def test_unknown_policy(self):
        """Unavailable risk is held according to the configured policy."""
        self.assertTrue(phase3.risk_requires_review(None, 'high_unknown'))
        self.assertFalse(phase3.risk_requires_review(None, 'high'))

    def test_medium_policy(self):
        """Medium risk policy is configurable."""
        data = {'recommendation':'ACCEPT','assessments':[{'riskLevel':'MEDIUM'}]}
        self.assertTrue(phase3.risk_requires_review(data,'medium_unknown'))
        self.assertFalse(phase3.risk_requires_review(data,'high_unknown'))

    def test_cancel_recommendation(self):
        """A cancel recommendation cannot be ignored by an enabled hold policy."""
        self.assertTrue(phase3.risk_requires_review({'recommendation':'CANCEL'},'high'))

    def test_payment_currency(self):
        """Use the matching currency, not a guessed conversion."""
        txn={'amountSet':{'shopMoney':{'amount':'100','currencyCode':'USD'},'presentmentMoney':{'amount':'90','currencyCode':'EUR'}}}
        self.assertEqual(phase3.payment_amount(txn,'EUR'),90)
        self.assertEqual(phase3.payment_amount(txn,'USD'),100)
        with self.assertRaises(GraphQLError):
            phase3.payment_amount(txn,'GBP')

    def test_nonpositive_payment(self):
        """Do not post negative or zero captures."""
        with self.assertRaises(GraphQLError):
            phase3.payment_amount({'amountSet': {'shopMoney': {'amount':'0','currencyCode':'USD'}}},'USD')

    def test_multiple_gateways(self):
        """Discover actual gateway names including transaction gateways."""
        client=Mock()
        client.pages.return_value=iter([{'paymentGatewayNames':['card','paypal'],'transactions':[{'gateway':'manual'}]}])
        self.assertEqual(set(phase3.order_gateways(client,'status:open')),{'card','paypal','manual'})

    def test_inventory_location_and_states(self):
        """Inventory snapshots request explicit locations and physical on-hand stock."""
        client=Mock()
        client.pages.return_value=iter([])
        list(phase3.inventory_levels(client,'123'))
        _,path,variables=client.pages.call_args.args
        self.assertEqual(path,('location','inventoryLevels'))
        self.assertEqual(variables['id'],'gid://shopify/Location/123')
        self.assertIn('on_hand',variables['names'])

    def test_inventory_refresh_missing(self):
        """Missing tracking or level blocks adjustment."""
        client=Mock()
        client.execute.return_value={'inventoryItem':{'tracked':False}}
        with self.assertRaises(GraphQLError):
            phase3.inventory_snapshot(client,'1','2')

    def test_refund_connections(self):
        """Read refund detail, shipping and transaction connections separately."""
        client=Mock()
        client.execute.return_value={'order':{'refunds':[{'id':'gid://shopify/Refund/1'}]}}
        client.pages.side_effect=[iter([{'id':'line'}]),iter([{'id':'shipping'}]),iter([{'id':'transaction'}])]
        row=list(phase3.refunds(client,'1'))[0]
        self.assertEqual(row['lines'][0]['id'],'line')
        self.assertEqual(row['shipping'][0]['id'],'shipping')
        self.assertEqual(row['transactions'][0]['id'],'transaction')

    def test_return_connections(self):
        """Retain the return and originating fulfillment line references."""
        client=Mock()
        client.pages.side_effect=[iter([{'id':'gid://shopify/Return/5','status':'OPEN'}]),
                                  iter([{'fulfillmentLineItem':{'lineItem':{'id':'1'}}}]),iter([{'id':'reverse'}])]
        row=list(phase3.returns(client,'2'))[0]
        self.assertEqual(row['lines'][0]['fulfillmentLineItem']['lineItem']['id'],'1')
        self.assertEqual(row['reverseFulfillmentOrders'][0]['id'],'reverse')
