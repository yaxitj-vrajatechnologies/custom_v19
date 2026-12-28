"""Pure regression checks for the December product/customer/order import defects."""
import unittest
from unittest.mock import Mock
from graphql.normalization import plain_description, address_identity, customer_label, digital_order
from graphql.diagnostics import operation_context, metadata, remember_event
from graphql.imports import named_refs


class ImportNormalizationTests(unittest.TestCase):
    """Test normalization without a Shopify connection or Odoo database."""
    def test_html_description(self):
        """Plain fields must not expose paragraph markup."""
        self.assertEqual(plain_description('<p>This is the test product created on 21 december</p>'), 'This is the test product created on 21 december')

    def test_multiline_description(self):
        """Preserve paragraph boundaries and decoded entities without scripts."""
        self.assertEqual(plain_description('<p>One &amp; two</p><p>Three<br>Four</p><script>secret()</script>'), 'One & two\nThree\nFour')

    def test_address_identifier(self):
        """Normalize MailingAddress query suffixes only; preserve unrelated opaque IDs."""
        self.assertEqual(address_identity('gid://shopify/MailingAddress/11490364850432?model_name=CustomerAddress'), '11490364850432')
        self.assertEqual(address_identity('11490364850432'),'11490364850432')
        self.assertEqual(address_identity('gid://shopify/InventoryLevel/1?inventory_item_id=2'),'gid://shopify/InventoryLevel/1?inventory_item_id=2')

    def test_customer_names(self):
        """Customer queue labels use display name or first/last name."""
        self.assertEqual(customer_label({'firstName':'Test','lastName':'Buyer'}),'Test Buyer')
        self.assertEqual(customer_label({'displayName':'Company Buyer'}),'Company Buyer')

    def test_customer_discovery_selection(self):
        """Discovery explicitly requests human-readable customer names."""
        client=Mock();client.pages.return_value=iter([{'id':'1','displayName':'Test Buyer'}])
        self.assertEqual(list(named_refs(client,'customers',''))[0]['displayName'],'Test Buyer')
        self.assertIn('displayName firstName lastName',client.pages.call_args.args[0])

    def test_gift_card_only_order(self):
        """A paid nonshipping gift-card line is not a physical fulfilled shipment."""
        self.assertTrue(digital_order({'lineItems':[{'isGiftCard':True,'requiresShipping':False,'currentQuantity':1}]}))

    def test_mixed_physical_order(self):
        """A physical line keeps mixed orders subject to fulfillment allocation rules."""
        self.assertFalse(digital_order({'lineItems':[{'requiresShipping':False,'currentQuantity':1},{'requiresShipping':True,'currentQuantity':1}]}))
        self.assertFalse(digital_order({'lineItems':[]}))
        self.assertFalse(digital_order({'lineItems':[{'requiresShipping':False,'currentQuantity':0}]}))

    def test_diagnostic_capture(self):
        """Original queue logs receive captured events without leaking the collector into metadata."""
        events=[]
        with operation_context(source_id=7,_diagnostic_events=events):
            remember_event({'request':{'id':1},'response':{'data':{'ok':True}}})
            self.assertNotIn('_diagnostic_events',metadata())
            self.assertEqual(metadata()['source_id'],7)
        self.assertEqual(len(events),1)
        self.assertTrue(events[0]['response']['data']['ok'])

    def test_capture_limit(self):
        """Bound the original-log attachment while independent per-attempt logs retain history."""
        events=[]
        with operation_context(_diagnostic_events=events):
            for i in range(25):remember_event({'attempt':i})
        self.assertEqual(len(events),20)
        self.assertEqual(events[0]['attempt'],5)
