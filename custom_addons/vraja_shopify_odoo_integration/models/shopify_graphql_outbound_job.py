from ..graphql.diagnostics import operation_context
"""Odoo model: shopify.graphql.outbound.job. All connector implementations are maintained here."""
from ..graphql.alerts import report
from ..graphql.retry import outcome, managed
from datetime import timedelta
import logging
from odoo import api, fields, models
from odoo.exceptions import UserError
from ..graphql.client import GraphQLError, legacy_id, trace_mutations
from ..graphql import outbound, imports

_logger = logging.getLogger(__name__)


class OutboundJob(models.Model):
    _name = 'shopify.graphql.outbound.job'
    _description = 'Shopify GraphQL Outbound Job'
    _order = 'id desc'

    instance_id = fields.Many2one('shopify.instance.integration', required=True, index=True, ondelete='cascade')
    company_id = fields.Many2one(related='instance_id.company_id', store=True, index=True)
    operation = fields.Selection([('product', 'Export / update product'), ('metadata', 'Update product details'),
                                  ('prices', 'Update prices'), ('images', 'Update images'),
                                  ('fulfillment', 'Export fulfillment'), ('tracking', 'Update tracking')],
                                 required=True, index=True)
    listing_id = fields.Many2one('shopify.product.listing', ondelete='restrict')
    picking_id = fields.Many2one('stock.picking', ondelete='restrict')
    set_price = fields.Boolean(default=True)
    set_images = fields.Boolean()
    publish = fields.Selection([('publish_product_web', 'Active (web)'), ('publish_product_global', 'Active (global)'),
                                ('unpublish_product', 'Draft')])
    state = fields.Selection([('draft', 'Pending'), ('completed', 'Completed'), ('failed', 'Failed'),
                              ('review', 'Remote reconciliation required')], default='draft', required=True, index=True)
    attempts = fields.Integer()
    retry_dispatch_requested = fields.Boolean(copy=False, index=True)
    retry_dispatch_claim = fields.Datetime(copy=False, index=True)
    error = fields.Char()
    log_id = fields.Many2one('shopify.log', copy=False)

    @api.model
    def enqueue(self, instance, operation, listing=False, picking=False, **options):
        """Create or reuse one pending operation per store and target."""
        if not instance.active or instance.company_id not in self.env.companies:
            raise UserError("Select an active Shopify store in an allowed company.")
        if not instance._graphql_lock():
            raise UserError('Another Shopify synchronization is running for this store.')
        domain = [('instance_id', '=', instance.id), ('operation', '=', operation),
                  ('listing_id', '=', listing.id if listing else False),
                  ('picking_id', '=', picking.id if picking else False), ('state', 'in', ['draft', 'review', 'failed'])]
        job = self.search(domain, limit=1)
        if job:
            if job.state == 'draft':
                job.write(options)
            elif job.state in ('failed', 'review'):
                job.action_retry()
            return job
        return self.create(dict(options, instance_id=instance.id, operation=operation,
                                listing_id=listing.id if listing else False, picking_id=picking.id if picking else False))

    def action_process(self):
        """Process pending jobs independently, retaining uncertain fulfillment failures for review."""
        if not self.env.su or not self.env.context.get('shopify_retry_dispatch'):
            for job in self.filtered(lambda j: j.state == 'draft'):
                if job.instance_id.active and job.instance_id._graphql_lock() and not managed(job) and not job.retry_dispatch_claim:
                    job.retry_dispatch_requested = True
            return True
        for job in self:
            if job.state != 'draft' or managed(job):
                continue
            instance = job.instance_id.with_company(job.company_id)
            if not instance.active or not instance._graphql_lock():
                continue
            kind = 'product' if job.listing_id else 'order_status'
            log = job.log_id or self.env['shopify.log'].with_context(company_id=job.company_id.id).generate_shopify_logs(
                kind, 'export', instance, 'GraphQL outbound processing')
            job.log_id = log
            job.attempts += 1
            failure = False
            trace = {'sent': False}
            try:
                with operation_context(source_model=job._name, source_id=job.id, business_attempt=job.attempts, operation=job.operation), trace_mutations() as trace, self.env.cr.savepoint():
                    if job.listing_id:
                        if job.listing_id.shopify_instance_id != instance:
                            raise GraphQLError('Listing store mismatch.')
                        job.listing_id.with_company(job.company_id)._graphql_export(
                            'all' if job.operation == 'product' else job.operation,
                            job.set_price, job.set_images, job.publish)
                    elif job.picking_id:
                        if job.picking_id.instance_id != instance:
                            raise GraphQLError('Shipment store mismatch.')
                        job.picking_id.with_company(job.company_id)._graphql_send_shipment(tracking_only=job.operation == 'tracking')
                    else:
                        raise GraphQLError('Missing outbound target.')
                job.write({'state': 'completed', 'error': False})
                message = 'Outbound job %s successfully processed.' % job.id
            except Exception as error:
                failure = error
                message = str(error) if isinstance(error, GraphQLError) else 'Operation failed (%s).' % type(error).__name__
                # A fulfillment mutation is irreversible: require explicit remote checking before retry.
                job.write({'state': 'review' if job.operation == 'fulfillment' else 'failed', 'error': message})
                _logger.warning('Shopify outbound job %s failed: %s', job.id, type(error).__name__)
            self.env['shopify.log.line'].create({'shopify_operation_id': log.id, 'instance_id': instance.id,
                'shopify_operation_name': 'product' if job.listing_id else 'order',
                'shopify_operation_type': 'export', 'shopify_operation_message': message,
                'fault_operation': job.state != 'completed'})
            operation = ('product_export' if job.operation == 'product' else 'product_update') if job.listing_id else job.operation
            outcome(instance, operation, str(job.listing_id.id or job.picking_id.id or job.id), job, failure, log, outbound=trace['sent'])
            job.write({'retry_dispatch_requested':False,'retry_dispatch_claim':False})
            log.shopify_operation_message = message
        return True

    def action_retry(self):
        """Retry ordinary failures; never replay an uncertain fulfillment without reconciliation."""
        return self.env['shopify.retry.record']._queue_targets(self.filtered(lambda j: j.state in ('failed','review')))

    def action_reconciled_retry(self):
        """Historical uncertainty is verified; an operator cannot blindly replay a shipment."""
        return self.action_retry()

    def _retry_verify(self):
        """Read remote state and repair only unambiguous identity; never write to Shopify."""
        self.ensure_one()
        store = self.instance_id
        client = store._graphql_client()
        if self.listing_id:
            listing = self.listing_id
            items = listing.shopify_product_listing_items.filtered('active')
            # Only a mapped ID or exact deterministic marker proves recovery identity.
            if listing.shopify_product_id:
                remote = imports.product(client, listing.shopify_product_id)
            else:
                marker = listing._graphql_export_handle()
                found = outbound.product_by_handle(client, marker)
                if not found or marker not in found.get('tags', []):
                    return 'Product creation outcome unverified; review remote catalog'
                remote = imports.product(client, found['id'])
            mapping = listing._graphql_variant_map(remote, items)
            listing.shopify_product_id = legacy_id(remote['id'])
            for item in items:
                variant = mapping[item.id]
                item.write({'shopify_product_variant_id':legacy_id(variant['id']),
                    'inventory_item_id':legacy_id(variant['inventoryItem']['id'])})
            return 'Product identity repaired; review metadata, prices, media and publications before a new export'
        picking = self.picking_id
        if not picking or picking.state != 'done' or picking.instance_id != store:
            return 'Shipment target invalid'
        shipments = outbound.fulfillment_details(client,picking.sale_id.shopify_order_reference_id)
        tracking = picking._graphql_tracking()
        def tracking_matches(ship):
            """Require exact nonempty tracking identity for an unmapped fulfillment."""
            return bool(tracking.get('number') and any(t.get('number') == tracking['number'] and
                (not tracking.get('company') or t.get('company') == tracking['company']) for t in ship.get('trackingInfo',[])))
        matches = [ship for ship in shipments if ship.get('status') == 'SUCCESS' and
                   legacy_id(ship['id']) == picking.shopify_fulfillment_id]
        if not picking.shopify_fulfillment_id and self.operation == 'fulfillment':
            from collections import Counter
            expected = Counter()
            locations = set()
            for move in picking.move_ids.filtered(lambda m:m.state=='done' and m.location_dest_usage != 'inventory'):
                line = move.sale_line_id
                if not line.shopify_order_line_id or not line.shopify_location_id:
                    return 'Delivery mapping incomplete'
                qty = move.product_uom._compute_quantity(move.quantity, line.product_uom_id if 'product_uom_id' in line._fields else line.product_uom)
                expected[line.shopify_order_line_id] += qty
                locations.add(line.shopify_location_id.shopify_location_id)
            for ship in shipments:
                actual = Counter()
                for line in ship['lines']:
                    actual[legacy_id(line['lineItem']['id'])] += line['quantity']
                if ship.get('status')=='SUCCESS' and expected and actual==expected and locations=={legacy_id((ship.get('location') or {}).get('id'))} and tracking_matches(ship):
                    matches.append(ship)
        if len(matches) != 1:
            return 'Fulfillment ambiguous or absent; verify manually'
        ref = legacy_id(matches[0]['id'])
        other = self.env['stock.picking'].search_count([('instance_id','=',store.id),('shopify_fulfillment_id','=',ref),('id','!=',picking.id)])
        if other:
            return 'Fulfillment already linked to another delivery'
        if self.operation=='tracking' and not tracking_matches(matches[0]):
            return 'Remote tracking differs; review before sending a new tracking update'
        picking.write({'shopify_fulfillment_id':ref,'updated_status_in_shopify':True,
                       'graphql_tracking_signature':picking._graphql_tracking_signature() if tracking_matches(matches[0]) else False})
        return 'verified complete'

    @api.model
    def _cron_dispatch_claimed(self):
        """Execute requested original jobs after a durable claim; expired claims are uncertain."""
        self = self.sudo().with_context(allowed_company_ids=self.env.user.company_ids.ids)
        cron = self.env['ir.cron']
        for instance in self.env['shopify.instance.integration'].search([('active','=',True)]):
            if not instance._graphql_lock():
                continue
            now = fields.Datetime.now()
            for job in self.search([('instance_id','=',instance.id),('state','=','draft'),
                    ('retry_dispatch_claim','<=',now-timedelta(minutes=instance.retry_timeout_minutes))],limit=instance.retry_batch_size):
                job.write({'state':'review','retry_dispatch_requested':False,'retry_dispatch_claim':False,
                           'error':'Previous outbound claim expired; remote verification required.'})
                op = ('product_export' if job.operation == 'product' else 'product_update') if job.listing_id else job.operation
                outcome(instance,op,str(job.listing_id.id or job.picking_id.id or job.id),job,GraphQLError(job.error,'uncertain'),job.log_id,True)
            ids=self.search([('instance_id','=',instance.id),('state','=','draft'),('retry_dispatch_requested','=',True),
                ('retry_dispatch_claim','=',False)],limit=instance.retry_batch_size,order='id').ids
            for job in self.browse(ids):
                if not instance._graphql_lock():
                    break
                job.invalidate_recordset()
                if managed(job) or job.state!='draft' or job.retry_dispatch_claim or not job.retry_dispatch_requested:
                    continue
                if instance.retry_enabled and instance.retry_connection_state!='available':
                    break
                job.retry_dispatch_claim=fields.Datetime.now()
                cron._commit_progress(0)
                if not instance._graphql_lock():
                    continue
                try:
                    with self.env.cr.savepoint():
                        job.with_context(shopify_retry_dispatch=True).action_process()
                except Exception:
                    _logger.exception('Shopify outbound claim failed for job %s', job.id)
                if not cron._commit_progress(1):
                    return

    @api.model
    def _cron_process(self):
        """Process a bounded number of outbound jobs per store."""
        for instance in self.env['shopify.instance.integration'].search([]):
            self.search([('instance_id', '=', instance.id), ('state', '=', 'draft')],
                        limit=max(1, min(100, instance.graphql_outbound_batch or 25)), order='id').action_process()


class ShopifySafeDeletion(models.Model):
    _inherit = 'shopify.graphql.outbound.job'

    def unlink(self):
        """Keep completed, claimed and remotely uncertain audit targets intact."""
        from ..graphql.recovery import guard_delete
        guard_delete(self)
        return super().unlink()
