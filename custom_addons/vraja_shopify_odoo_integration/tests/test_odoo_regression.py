"""ORM regression cases; require Odoo 19 and an installed connector test database."""
import unittest
try:
    from odoo.tests.common import TransactionCase, tagged
    from odoo.exceptions import UserError
except ImportError:
    raise unittest.SkipTest('Odoo 19 runtime is not available')


@tagged('post_install', '-at_install')
class TestShopifyRecovery(TransactionCase):
    """Validate state transitions and protection using real Odoo records."""
    @classmethod
    def setUpClass(cls):
        """Create an isolated synthetic instance without making API requests."""
        super().setUpClass()
        cls.store=cls.env['shopify.instance.integration'].create({
            'name':'Regression Store','company_id':cls.env.company.id,
            'shopify_url':'regression.myshopify.com','shopify_pwd':'synthetic-token',
            'retry_enabled':False})

    def test_exhausted_manual_retry(self):
        """Exhausted automatic budgets must not prohibit authorized manual retry."""
        queue=self.env['order.data.queue'].create({'instance_id':self.store.id,'order_queue_type':'unshipped'})
        line=self.env['order.data.queue.line'].create({'instance_id':self.store.id,
            'shopify_order_queue_id':queue.id,'order_data_id':'101','state':'failed'})
        from ..graphql.client import GraphQLError
        retry=self.env['shopify.retry.record']._capture(self.store,'order_import','101',line,GraphQLError('Missing mapping'))
        retry.write({'state':'exhausted','automatic_count':99})
        retry.action_queue()
        self.assertEqual(retry.state,'queued')
        self.assertTrue(retry.next_retry)
        self.assertEqual(retry.automatic_count,99)

    def test_completed_queue_protected(self):
        """Deleting a batch must preserve completed line audit history."""
        queue=self.env['order.data.queue'].create({'instance_id':self.store.id})
        line=self.env['order.data.queue.line'].create({'instance_id':self.store.id,
            'shopify_order_queue_id':queue.id,'order_data_id':'102','state':'completed'})
        with self.assertRaises(UserError):queue.unlink()
        self.assertTrue(line.exists())

    def test_failed_queue_deletion(self):
        """A purely failed order batch can be removed without orphaning lines."""
        queue=self.env['order.data.queue'].create({'instance_id':self.store.id})
        line=self.env['order.data.queue.line'].create({'instance_id':self.store.id,
            'shopify_order_queue_id':queue.id,'order_data_id':'103','state':'failed'})
        queue.unlink()
        self.assertFalse(line.exists())

    def test_log_company_and_payload_access(self):
        """Diagnostic fields are restricted and their company comes from the store."""
        log=self.env['shopify.log'].create({'instance_id':self.store.id})
        line=self.env['shopify.log.line'].create({'instance_id':self.store.id,'shopify_operation_id':log.id})
        self.assertEqual(line.company_id,self.store.company_id)
        self.assertEqual(line._fields['process_request_message'].groups,'base.group_system')
        self.assertEqual(line._fields['process_response_message'].groups,'base.group_system')

    def test_existing_sku_product_updates(self):
        """Existing unique SKU matches receive the new native name, plain description and price."""
        product=self.env['product.product'].create({'name':'Before','default_code':'QA-SAME-SKU','list_price':10,'company_id':self.store.company_id.id})
        data={'id':'gid://shopify/Product/901','title':'After','descriptionHtml':'<p>Plain description</p>',
              'options':[],'variants':[{'id':'gid://shopify/ProductVariant/902','sku':'QA-SAME-SKU','title':'Default Title','price':'25.00',
              'selectedOptions':[],'inventoryItem':{'id':'gid://shopify/InventoryItem/903','tracked':True}}]}
        listing,warnings=self.env['shopify.product.listing']._graphql_import(self.store,data)
        self.assertEqual(listing.product_tmpl_id,product.product_tmpl_id)
        self.assertEqual(product.name,'After')
        self.assertEqual(product.description_sale,'Plain description')
        self.assertEqual(product.list_price,25)

    def test_all_24_variant_skus(self):
        """Every returned remote variant maps to a distinct native variant with its supplied SKU."""
        colors=['C%s'%i for i in range(4)];sizes=['S%s'%i for i in range(6)]
        variants=[]
        for i,(color,size) in enumerate((c,s) for c in colors for s in sizes):
            variants.append({'id':'gid://shopify/ProductVariant/%s'%(9100+i),'sku':'QA-VARIANT-%s'%i,
                'title':color+' / '+size,'price':'10','selectedOptions':[{'name':'Color','value':color},{'name':'Size','value':size}],
                'inventoryItem':{'id':'gid://shopify/InventoryItem/%s'%(9200+i),'tracked':True}})
        data={'id':'gid://shopify/Product/910','title':'QA 24 variants','options':[{'name':'Color','values':colors},{'name':'Size','values':sizes}],
              'variants':variants,'descriptionHtml':'<p>Variant test</p>'}
        listing,_=self.env['shopify.product.listing']._graphql_import(self.store,data)
        self.assertEqual(len(listing.shopify_product_listing_items),24)
        self.assertEqual(set(listing.shopify_product_listing_items.product_id.mapped('default_code')),{'QA-VARIANT-%s'%i for i in range(24)})

    def test_customer_default_address_and_tags(self):
        """A single-address customer remains one contact and retains Shopify tags on re-import."""
        address={'id':'gid://shopify/MailingAddress/991?model_name=CustomerAddress','firstName':'Test','lastName':'Buyer',
                 'address1':'Test street','city':'Test city','zip':'12345','countryCodeV2':'US'}
        data={'id':'gid://shopify/Customer/990','displayName':'Test Buyer','firstName':'Test','lastName':'Buyer',
              'defaultEmailAddress':{'emailAddress':'qa-buyer@example.invalid'},'defaultAddress':address,'addresses':[address],'tags':['VIP','Manager']}
        partner=self.env['res.partner']._graphql_import_customer(self.store,data)
        self.assertEqual(partner.street,'Test street')
        self.assertEqual(partner.shopify_address_id,'991')
        self.assertFalse(partner.child_ids)
        self.assertTrue({'VIP','Manager'} <= set(partner.category_id.mapped('name')))
        self.assertEqual(self.env['res.partner']._graphql_import_customer(self.store,data),partner)

    def test_bundle_disabled_dialog(self):
        """All three bundle buttons report the missing opt-in as an Odoo validation dialog."""
        bundle=self.env['shopify.bundle'].sudo().create({'instance_id':self.store.id,'product_ref':'1','variant_ref':'2'})
        self.store.bundle_enabled=False
        for method in ('action_approve','action_create_bom','action_availability'):
            with self.assertRaisesRegex(UserError,'Enable Native Bundles'):
                getattr(bundle,method)()
