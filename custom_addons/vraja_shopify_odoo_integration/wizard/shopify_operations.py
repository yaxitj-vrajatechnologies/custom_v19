from ..graphql.diagnostics import operation_logged
"""Odoo model: shopify.operations. All connector implementations are maintained here."""
from ..graphql.alerts import report
from odoo import models, fields
from datetime import timedelta
from ..graphql.action_helpers import job_action
from odoo.exceptions import UserError
from ..graphql.client import GraphQLError
from ..graphql.model_helpers import one

OPS = [('import_cancelled', 'Import Cancelled Orders'), ('import_refunds', 'Import Refunds'),
       ('import_returns', 'Import Returns'), ('import_gateways', 'Import Payment Gateways'),
       ('import_risk', 'Import Order Risk'), ('import_transactions', 'Import Payment Transactions'),
       ('reconcile_payments', 'Reconcile Payments'), ('process_inventory_adjustments', 'Process Inventory Adjustments')]

def open_records(records, name):
    """Navigate to the durable results for the selected operation."""
    if not records:
        return {'type':'ir.actions.client','tag':'display_notification','params':{
            'title':name,'message':'No eligible records were found for the selected store and date range. Check dates, order mappings and API permissions.',
            'type':'info','sticky':True}}
    return {'type': 'ir.actions.act_window', 'name': name, 'res_model': records._name,
            'view_mode': 'list,form', 'context': {}, 'domain': [('id', 'in', records.ids)]}


class ShopifyOperations(models.TransientModel):
    _name = 'shopify.operations'
    _description = 'Shopify Import Export'

    def _get_default_marketplace(self):
        instance_id = self._context.get('active_id')
        return instance_id

    def _get_default_from_date_order(self):
        instance_id = self.env.context.get('active_id')
        instance_id = self.env['shopify.instance.integration'].search([('id', '=', instance_id)], limit=1)
        from_date_order = instance_id.last_order_synced_date if instance_id.last_order_synced_date else fields.Datetime.now() - timedelta(
            30)
        from_date_order = fields.Datetime.to_string(from_date_order)
        return from_date_order

    def _get_default_to_date(self):
        to_date = fields.Datetime.now()
        to_date = fields.Datetime.to_string(to_date)
        return to_date

    def _get_default_from_date_product(self):
        instance_id = self.env.context.get('active_id')
        instance_id = self.env['shopify.instance.integration'].search([('id', '=', instance_id)], limit=1)
        from_date = instance_id.last_product_synced_date if instance_id.last_product_synced_date else fields.Datetime.now() - timedelta(
            30)
        from_date = fields.Datetime.to_string(from_date)
        return from_date

    instance_id = fields.Many2one('shopify.instance.integration', string='Instance', default=_get_default_marketplace)
    shopify_operation = fields.Selection([('import', 'Import')],
                                         string='Shopify Operations', default='import')
    import_operations = fields.Selection(
        selection=[('import_order', 'Import Order (Unshipped)'), ('import_shipped_order', 'Import Order (Shipped)'),
                   ("import_product", "Import Product"), ("import_customers", "Import Customer"),
                   ("import_stock", "Import Stock")],
        string='Import Operations', default='import_order'
    )
    # Import Order fields
    from_date_order = fields.Datetime(string='From OrderDate', default=_get_default_from_date_order)
    to_date_order = fields.Datetime(string='To OrderDate', default=_get_default_to_date)
    shopify_order_id = fields.Char(string='Order IDs')

    # Import Product fields
    from_date_product = fields.Datetime(string='From Date', default=_get_default_from_date_product)
    to_date_product = fields.Datetime(string='To Date', default=_get_default_to_date)
    shopify_product_id = fields.Char(string='Product IDs')

    # Import Stock
    auto_validate_inventory_in_odoo = fields.Boolean(default=False, string='Auto Validate Inventory in Odoo?',
                                                     help="If you select it, the inventory in odoo will be validate automatically.")

    @operation_logged
    def execute_process_of_shopify(self):
        instance = self.instance_id
        queue_ids = False
        model_action = False
        model_form = False
        if self.import_operations == "import_order":
            order_queue_ids = self.env['order.data.queue'].import_orders_from_shopify_to_odoo(instance,
                                                                                              self.from_date_order,
                                                                                              self.to_date_order,
                                                                                              self.shopify_order_id)
            if order_queue_ids:
                queue_ids = order_queue_ids
                model_action = "vraja_shopify_odoo_integration.action_shopify_order_process"
                model_form = "vraja_shopify_odoo_integration.view_form_shopify_order_queue_form"

        if self.import_operations == "import_shipped_order":
            order_queue_ids = self.env['order.data.queue'].import_orders_from_shopify_to_odoo(instance,
                                                                                              self.from_date_order,
                                                                                              self.to_date_order,
                                                                                              self.shopify_order_id,
                                                                                              order_queue_type='shipped')
            if order_queue_ids:
                queue_ids = order_queue_ids
                model_action = "vraja_shopify_odoo_integration.action_shopify_shipped_order_process"
                model_form = "vraja_shopify_odoo_integration.view_form_shopify_order_queue_form"

        if self.import_operations == "import_product":
            product_queue_ids = self.env['product.data.queue'].import_product_from_shopify_to_odoo(instance,
                                                                                                   self.from_date_product,
                                                                                                   self.to_date_product,
                                                                                                   self.shopify_product_id)
            if product_queue_ids:
                queue_ids = product_queue_ids
                model_action = "vraja_shopify_odoo_integration.action_shopify_product_process"
                model_form = "vraja_shopify_odoo_integration.view_shopify_product_queue_form"

        if self.import_operations == "import_customers":
            from_date = instance.last_synced_customer_date
            to_date = fields.Datetime.now()
            if not from_date:
                from_date = fields.Datetime.now() - timedelta(10)
            customer_queue_ids = self.env['customer.data.queue'].import_customers_from_shopify_to_odoo(instance, from_date, to_date)

            if customer_queue_ids:
                queue_ids = customer_queue_ids
                model_action = "vraja_shopify_odoo_integration.action_shopify_customer_queue"
                model_form = "vraja_shopify_odoo_integration.shopify_customer_data_form"

        if self.import_operations == "import_stock":
            shopify_product_listing_item = self.env['shopify.product.listing.item']
            shopify_product_listing_item.import_stock_from_shopify_to_odoo(instance,
                                                                           self.auto_validate_inventory_in_odoo)

        # Based on queue ids, action & form view open particular model with created queue records.
        if queue_ids and model_action and model_form:
            action = self.env.ref(model_action).sudo().read()[0]
            form_view = self.sudo().env.ref(model_form)

            if len(queue_ids) != 1:
                action["domain"] = [("id", "in", queue_ids)]
            else:
                action.update({"view_id": (form_view.id, form_view.name), "res_id": queue_ids[0],
                               "views": [(form_view.id, "form")]})
            return action


class ShopifyOperationsGraphQLExport(models.TransientModel):
    _inherit = 'shopify.operations'

    import_operations = fields.Selection(selection_add=[
        ('export_products', 'Export / Update Products'), ('update_images', 'Export / Update Product Images'),
        ('import_locations', 'Import Shopify Locations'), ('export_inventory', 'Export Inventory'),
        ('export_fulfillment', 'Export Fulfillment'), ('update_tracking', 'Update Tracking')],
        ondelete={key: 'set default' for key in ['export_products',
                                                'update_images', 'import_locations', 'export_inventory',
                                                'export_fulfillment', 'update_tracking']})
    graphql_template_ids = fields.Many2many('product.template', string='Product Templates')
    graphql_listing_ids = fields.Many2many('shopify.product.listing', string='Shopify Listings')
    graphql_location_ids = fields.Many2many('shopify.location', string='Shopify Locations')
    graphql_picking_ids = fields.Many2many('stock.picking', string='Delivery Orders')

    @operation_logged
    def execute_process_of_shopify(self):
        """Enqueue selected store-specific operations using existing wizard."""
        self.ensure_one()
        operation = self.import_operations
        if operation not in {'export_products', 'update_product_details', 'update_prices', 'update_images',
                             'import_locations', 'export_inventory', 'export_fulfillment', 'update_tracking'}:
            return super().execute_process_of_shopify()
        store = self.instance_id
        store._graphql_client()
        if operation == 'import_locations':
            try:
                refs = self.env['shopify.location'].import_shopify_locations(store)
            except GraphQLError as error:
                raise UserError(str(error)) from None
            return {'type': 'ir.actions.act_window', 'name': 'Shopify Locations', 'res_model': 'shopify.location',
                    'view_mode': 'list,form', 'domain': [('id', 'in', refs)]}
        if operation == 'export_inventory':
            refs = store._graphql_queue_inventory(self.graphql_template_ids.product_variant_ids, self.graphql_location_ids)
            return {'type': 'ir.actions.act_window', 'name': 'Shopify Inventory Queues', 'res_model': 'inventory.data.queue',
                    'view_mode': 'list,form', 'domain': [('id', 'in', refs)]}
        jobs = self.env['shopify.graphql.outbound.job']
        if operation in {'export_fulfillment', 'update_tracking'}:
            if not self.graphql_picking_ids:
                raise UserError('Select at least one completed delivery.')
            for picking in self.graphql_picking_ids:
                if picking.instance_id != store:
                    raise UserError('Selected picking belongs to another Shopify store.')
                jobs |= jobs.enqueue(store, 'fulfillment' if operation == 'export_fulfillment' else 'tracking', picking=picking)
            return job_action(jobs)
        listings = self.graphql_listing_ids
        if operation == 'export_products':
            listing_model = self.env['shopify.product.listing']
            for template in self.graphql_template_ids:
                if template.company_id and template.company_id != store.company_id:
                    raise UserError('Selected template belongs to another company.')
                listing = one(listing_model.search([('shopify_instance_id', '=', store.id),
                            ('product_tmpl_id', '=', template.id)]), 'product template')
                if not listing:
                    listing = listing_model.create({'name': template.name, 'shopify_instance_id': store.id,
                        'product_tmpl_id': template.id, 'product_catg_id': template.categ_id.id,
                        'description': template.description_sale or ''})
                for product in template.product_variant_ids:
                    self.env['shopify.product.listing.item'].create_or_update_shopify_listing_item_from_odoo_product_variant(
                        product, listing.id, store, listing)
                listings |= listing
        if not listings or any(listing.shopify_instance_id != store for listing in listings):
            raise UserError('Select Shopify listings belonging to the selected store.')
        mode = {'export_products': 'product', 'update_product_details': 'metadata', 'update_prices': 'prices',
                'update_images': 'images'}[operation]
        for listing in listings:
            jobs |= jobs.enqueue(store, mode, listing=listing, set_price=mode in {'product', 'prices'},
                                 set_images=mode == 'images')
        return job_action(jobs)


class ShopifyOperationsGraphQLInbound(models.TransientModel):
    _inherit = 'shopify.operations'

    import_operations = fields.Selection(selection_add=OPS, ondelete={key: 'set default' for key, _ in OPS})

    def _execute_existing_operations(self):
        """Route Phase 3 operations through the same store wizard without legacy REST calls."""
        self.ensure_one()
        op = self.import_operations
        if op not in dict(OPS) and op != 'import_stock':
            return super().execute_process_of_shopify()
        if not self.instance_id:
            raise UserError('Select a Shopify instance.')
        instance = self.instance_id
        try:
            if op == 'import_gateways':
                return open_records(self.env['shopify.payment.gateway'].import_payment_gateway(instance, self.from_date_order, self.to_date_order), 'Payment Gateways')
            if op == 'import_stock':
                records = self.env['shopify.graphql.inventory.adjustment'].prepare(instance, self.graphql_location_ids,
                    self.graphql_template_ids.product_variant_ids, auto=self.auto_validate_inventory_in_odoo)
                return open_records(records, 'Inventory Import')
            if op == 'process_inventory_adjustments':
                records = self.env['shopify.graphql.inventory.adjustment'].search([('instance_id', '=', instance.id), ('state', 'in', ['draft', 'review'])])
                return open_records(records, 'Review Inventory Adjustments')
            kind = {'import_cancelled': 'cancel', 'import_refunds': 'refund', 'import_returns': 'return',
                    'import_risk': 'risk', 'import_transactions': 'payment', 'reconcile_payments': 'reconcile'}[op]
            records = self.env['shopify.graphql.inbound.job'].discover(instance, kind, self.from_date_order, self.to_date_order, self.shopify_order_id)
            return open_records(records, 'Shopify Inbound Jobs')
        except GraphQLError as error:
            raise UserError(str(error)) from None


    @operation_logged
    def execute_process_of_shopify(self):
        """Isolate manual failures and retain alert history instead of rolling it back."""
        return self._execute_with_alerts()

    def _execute_with_alerts(self):
        """Dispatch the original operation with a common alert boundary."""
        self.ensure_one()
        store = self.instance_id
        op = self.import_operations or 'other'
        mapping = {'import_product': 'product_import', 'import_customers': 'customer_import', 'import_order': 'order_import', 'import_shipped_order': 'shipped_import', 'export_stock': 'inventory_export', 'import_gateways': 'gateway', 'import_stock': 'inventory_import',
                   'import_cancelled': 'cancel', 'import_refunds': 'refund', 'import_returns': 'return',
                   'import_risk': 'risk', 'import_transactions': 'payment', 'reconcile_payments': 'reconcile'}
        operation = mapping.get(op, 'other')
        try:
            with self.env.cr.savepoint():
                result = self._execute_existing_operations()
        except (GraphQLError, UserError) as error:
            if store:
                store._graphql_audit({'operation':op,'status':'local_failure','local_error':str(error),
                                     'exception_type':type(error).__name__})
            if not store or not store.graphql_alert_enabled:
                raise
            report(store, operation, 'wizard:' + op, str(error))
            return {'type': 'ir.actions.client', 'tag': 'display_notification', 'params': {
                'title': 'Shopify operation failed', 'message': 'Check Shopify failure alerts.', 'type': 'danger', 'sticky': True}}
        report(store, operation, 'wizard:' + op)
        return result


class ShopifyOperationsSettlementBundle(models.TransientModel):
    _inherit = 'shopify.operations'

    import_operations = fields.Selection(selection_add=[
        ('import_payouts','Import Shopify Payments payouts'),('import_settlement','Import settlement transactions'),
        ('import_disputes','Import chargebacks and disputes'),('import_bundles','Import native bundle definitions')],
        ondelete={'import_payouts':'set default','import_settlement':'set default','import_disputes':'set default','import_bundles':'set default'})

    @operation_logged
    def execute_process_of_shopify(self):
        """Queue new import stages without accounting or stock side effects."""
        self.ensure_one()
        operations = {'import_payouts':'payout_import','import_settlement':'settlement_import',
                      'import_disputes':'dispute_import','import_bundles':'bundle_import'}
        if self.import_operations not in operations:
            return super().execute_process_of_shopify()
        job = self.env['shopify.settlement.job']._enqueue(self.instance_id,operations[self.import_operations],
                    self.from_date_order if self.import_operations in ('import_payouts','import_settlement') else False,
                    self.to_date_order if self.import_operations in ('import_payouts','import_settlement') else False)
        return open_records(job,'Shopify Settlement and Bundle Jobs')
