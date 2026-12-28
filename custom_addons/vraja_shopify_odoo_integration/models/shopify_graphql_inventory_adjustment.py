"""Odoo model: shopify.graphql.inventory.adjustment. All connector implementations are maintained here."""
from ..graphql.alerts import report
from ..graphql.retry import outcome, managed
from odoo import api, fields, models
from ..graphql import inbound as phase3, imports
from ..graphql.client import GraphQLError, legacy_id
from ..graphql.model_helpers import one

class Adjustment(models.Model):
    _name = 'shopify.graphql.inventory.adjustment'
    _description = 'Shopify GraphQL Inventory Adjustment'
    _rec_name = 'inventory_ref'

    instance_id = fields.Many2one('shopify.instance.integration', required=True, ondelete='restrict', index=True)
    company_id = fields.Many2one(related='instance_id.company_id', store=True, index=True)
    mapping_id = fields.Many2one('shopify.location', required=True, ondelete='restrict')
    location_id = fields.Many2one('stock.location', readonly=True)
    product_id = fields.Many2one('product.product', readonly=True)
    inventory_ref = fields.Char(required=True, index=True)
    remote_qty = fields.Float(readonly=True)
    available_qty = fields.Float(readonly=True)
    previous_qty = fields.Float(readonly=True)
    difference_qty = fields.Float(compute='_compute_difference_qty', store=True)
    state = fields.Selection([('draft', 'Count Prepared'), ('applied', 'Applied'), ('unchanged', 'No Change'), ('review', 'Review')], default='draft', required=True)
    error = fields.Text()

    @api.depends('remote_qty', 'previous_qty')
    def _compute_difference_qty(self):
        """Display the physical quantity difference in Odoo stock units."""
        for record in self:
            record.difference_qty = record.remote_qty - record.previous_qty

    def action_review_quants(self):
        """Open the native stock quant list for manual tracked or complex allocation."""
        self.ensure_one()
        if not self.product_id or not self.location_id:
            raise GraphQLError('Resolve the product and location mapping first.')
        return {'type': 'ir.actions.act_window', 'name': 'Review Odoo Physical Inventory',
                'res_model': 'stock.quant', 'view_mode': 'list,form',
                'domain': [('product_id', '=', self.product_id.id), ('location_id', '=', self.location_id.id)],
                'context': {'inventory_mode': True, 'default_product_id': self.product_id.id,
                            'default_location_id': self.location_id.id}}

    def _quant(self, product, location):
        """Allow only exact untracked, unpackaged, unowned physical stock quantities."""
        if not product or not product.is_storable or product.tracking != 'none':
            raise GraphQLError('Tracked or non-stockable product requires manual count.')
        if product.company_id and product.company_id != location.company_id:
            raise GraphQLError('Product belongs to another company.')
        quant_model = self.env['stock.quant'].with_company(location.company_id)
        if quant_model.search_count([('product_id', '=', product.id), ('location_id', 'child_of', location.id),
                                    ('location_id', '!=', location.id), '|', ('quantity', '!=', 0), ('reserved_quantity', '!=', 0)]):
            raise GraphQLError('Mapped location has stock in child bins; allocate physical count manually.')
        quant = one(quant_model.search([
            ('product_id', '=', product.id), ('location_id', '=', location.id)]), 'inventory quant')
        if quant and (quant.lot_id or quant.owner_id or quant.package_id or quant.inventory_quantity_set):
            raise GraphQLError('Existing lot/package/owner or pending count requires manual review.')
        return quant

    def _product_levels(self, client, instance, mapping, products):
        """Read only the imported variants rather than rescanning the entire location catalog."""
        listings = self.env['shopify.product.listing.item'].search([
            ('shopify_instance_id','=',instance.id),('product_id','in',products.ids)])
        for item in listings:
            if not item.inventory_item_id or item.inventory_management != 'shopify':
                continue
            quantities = phase3.inventory_snapshot(client,item.inventory_item_id,mapping.shopify_location_id)
            yield {'item':{'id':item.inventory_item_id,'tracked':True},
                   'quantities':[{'name':name,'quantity':qty} for name,qty in quantities.items()]}

    def prepare(self, instance, locations=False, products=False, auto=False):
        """Stream location snapshots and retain review records if mapping or count is unsafe."""
        if not instance._graphql_lock():
            raise GraphQLError('Store is busy.')
        self.env.cr.execute('SELECT pg_advisory_xact_lock(%s, %s)', (190621, instance.company_id.id))
        locations = locations or self.env['shopify.location'].search([('instance_id', '=', instance.id),
            ('graphql_sync_direction', 'in', ['import', 'controlled']), ('is_import_stock', '=', True)])
        if not locations:
            raise GraphQLError('Configure at least one Shopify-owned inventory location.')
        client = instance._graphql_client()
        result = self.browse()
        item_model = self.env['shopify.product.listing.item']
        for mapping in locations:
            if mapping.instance_id != instance or not mapping.is_import_stock or mapping.graphql_sync_direction not in ('import', 'controlled'):
                raise GraphQLError('Inventory import is not enabled for selected location.')
            source = mapping._graphql_stock_source()
            mapping._graphql_check_ownership(source)
            for level in (self._product_levels(client, instance, mapping, products) if products else phase3.inventory_levels(client, mapping.shopify_location_id)):
                item = level['item']
                if not item.get('tracked'):
                    continue
                ref = legacy_id(item['id'])
                quantities = {q['name']: q['quantity'] for q in level['quantities']}
                if 'on_hand' not in quantities:
                    raise GraphQLError('Shopify physical quantity not available.')
                vals = {'instance_id': instance.id, 'mapping_id': mapping.id, 'location_id': source.id,
                        'inventory_ref': ref, 'remote_qty': quantities['on_hand'], 'available_qty': quantities.get('available', 0)}
                try:
                    with self.env.cr.savepoint():
                        variant = item.get('variant') or {}
                        listing = one(item_model.search([('shopify_instance_id', '=', instance.id), ('inventory_item_id', '=', ref)]), 'inventory item')
                        if not listing and variant.get('id'):
                            listing = one(item_model.search([('shopify_instance_id', '=', instance.id), ('shopify_product_variant_id', '=', legacy_id(variant['id']))]), 'inventory variant')
                        if not listing and not products and instance.create_product_if_not_found and (variant.get('product') or {}).get('id'):
                            self.env['shopify.product.listing']._graphql_import(instance, imports.product(client, variant['product']['id'], False))
                            listing = one(item_model.search([('shopify_instance_id', '=', instance.id), ('shopify_product_variant_id', '=', legacy_id(variant['id']))]), 'inventory variant')
                        if products and (not listing or listing.product_id not in products):
                            continue
                        if not listing or not listing.product_id:
                            raise GraphQLError('No verified Shopify product mapping.')
                        if listing.inventory_item_id and listing.inventory_item_id != ref:
                            raise GraphQLError('Inventory item mapping conflicts with variant.')
                        if listing.shopify_virtual_bundle or self.env['shopify.bundle'].search_count([('instance_id','=',instance.id),('variant_ref','=',listing.shopify_product_variant_id)]):
                            raise GraphQLError('Virtual bundle parent stock cannot be imported as a physical quantity.')
                        listing.inventory_item_id = ref
                        vals['product_id'] = listing.product_id.id
                        # Preserve real baseline even when lot/serial/package requires manual review.
                        vals['previous_qty'] = sum(self.env['stock.quant'].with_company(instance.company_id).search([
                            ('product_id', '=', listing.product_id.id), ('location_id', '=', source.id)]).mapped('quantity'))
                        quant = self._quant(listing.product_id, source)
                        vals['previous_qty'] = quant.quantity if quant else 0
                        if vals['remote_qty'] < 0 or (quant and quant.reserved_quantity > vals['remote_qty']):
                            raise GraphQLError('Negative stock or reservations exceed Shopify on-hand quantity.')
                        same = listing.product_id.uom_id.compare(vals['previous_qty'], vals['remote_qty']) == 0 if hasattr(listing.product_id.uom_id, 'compare') else abs(vals['previous_qty'] - vals['remote_qty']) < 1e-8
                        vals['state'] = 'unchanged' if same else 'draft'
                except Exception as exc:
                    vals.update(state='review', error=str(exc) if isinstance(exc, GraphQLError) else 'Count preparation failed (%s).' % type(exc).__name__)
                existing = self.search([('instance_id', '=', instance.id), ('mapping_id', '=', mapping.id),
                    ('inventory_ref', '=', ref), ('state', 'in', ['draft', 'review', 'unchanged']), ('remote_qty', '=', vals['remote_qty']),
                    ('previous_qty', '=', vals.get('previous_qty', 0)), ('product_id', '=', vals.get('product_id', False))], limit=1)
                record = existing or self.create(vals)
                if existing:
                    record.write(dict(vals, error=vals.get('error', False)))
                result |= record
                if auto and mapping.graphql_auto_apply_import and mapping.graphql_sync_direction == 'import' and record.state == 'draft':
                    record.action_apply()
        if result:
            log = self.env['shopify.log'].with_context(company_id=instance.company_id.id).generate_shopify_logs('inventory', 'import', instance, 'GraphQL inventory snapshot')
            for record in result:
                self.env['shopify.log.line'].create({'shopify_operation_id': log.id, 'instance_id': instance.id,
                    'shopify_operation_name': 'inventory', 'shopify_operation_type': 'import',
                    'shopify_operation_message': 'Inventory item %s: %s, previous=%s remote=%s. %s' % (record.inventory_ref, record.state, record.previous_qty, record.remote_qty, record.error or ''),
                    'fault_operation': record.state == 'review'})
                report(instance, 'inventory_import', '%s:%s' % (record.mapping_id.id, record.inventory_ref), record.error if record.state == 'review' else False, log)
        return result

    def action_apply(self):
        """Recheck the latest Shopify count and quant before applying native inventory adjustment."""
        for record in self.filtered(lambda r: r.state == 'draft'):
            instance = record.instance_id
            if not instance.active or managed(record) or not instance._graphql_lock():
                continue
            failure = False
            self.env.cr.execute('SELECT pg_advisory_xact_lock(%s, %s)', (190621, instance.company_id.id))
            try:
                with self.env.cr.savepoint():
                    mapping = record.mapping_id
                    if mapping.instance_id != instance or mapping.graphql_sync_direction not in ('import', 'controlled') or not mapping.is_import_stock:
                        raise GraphQLError('Inventory ownership changed.')
                    source = mapping._graphql_stock_source()
                    mapping._graphql_check_ownership(source)
                    if source != record.location_id:
                        raise GraphQLError('Location mapping changed; prepare a new snapshot.')
                    listing = one(self.env['shopify.product.listing.item'].search([
                        ('shopify_instance_id', '=', instance.id), ('inventory_item_id', '=', record.inventory_ref)]), 'inventory item')
                    if not listing or listing.product_id != record.product_id:
                        raise GraphQLError('Inventory item/product mapping changed; prepare a new snapshot.')
                    if listing.shopify_virtual_bundle or self.env['shopify.bundle'].search_count([('instance_id','=',instance.id),('variant_ref','=',listing.shopify_product_variant_id)]):
                        raise GraphQLError('Virtual bundle parent stock adjustment blocked.')
                    fresh = phase3.inventory_snapshot(instance._graphql_client(), record.inventory_ref, mapping.shopify_location_id)
                    if fresh.get('on_hand') != record.remote_qty:
                        raise GraphQLError('Shopify stock changed; prepare a new snapshot.')
                    quant = record._quant(record.product_id, source)
                    if quant:
                        self.env.cr.execute('SELECT id FROM stock_quant WHERE id = %s FOR UPDATE NOWAIT', (quant.id,))
                        quant.invalidate_recordset(['quantity', 'reserved_quantity', 'inventory_quantity_set'])
                        if quant.inventory_quantity_set:
                            raise GraphQLError('Odoo count is already being edited; review manually.')
                    if abs((quant.quantity if quant else 0) - record.previous_qty) > 1e-8:
                        raise GraphQLError('Odoo stock changed; prepare a new snapshot.')
                    if record.remote_qty < 0 or (quant and quant.reserved_quantity > record.remote_qty):
                        raise GraphQLError('Count would conflict with reserved stock.')
                    if not quant:
                        quant = self.env['stock.quant'].with_company(instance.company_id).with_context(inventory_mode=True).create({
                            'product_id': record.product_id.id, 'location_id': source.id})
                    quant.with_context(inventory_mode=True).inventory_quantity = record.remote_qty
                    action = quant.with_context(inventory_mode=True).action_apply_inventory()
                    if abs(quant.quantity - record.remote_qty) > 1e-8 or quant.inventory_quantity_set:
                        raise GraphQLError('Odoo requires additional inventory confirmation; review manually.')
                    record.write({'state': 'applied', 'error': False})
            except Exception as exc:
                failure = exc
                record.write({'state': 'review', 'error': str(exc) if isinstance(exc, GraphQLError) else 'Inventory apply failed (%s).' % type(exc).__name__})
            outcome(instance, 'inventory_import', '%s:%s' % (record.mapping_id.id, record.inventory_ref), record, failure)
        return True

    def action_queue_retry(self):
        """Queue failed existing stock-count records for fresh verification."""
        return self.env['shopify.retry.record']._queue_targets(self)
