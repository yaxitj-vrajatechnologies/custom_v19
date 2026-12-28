from ..graphql.diagnostics import operation_context
"""Odoo model: shopify.graphql.inbound.job. All connector implementations are maintained here."""
from ..graphql.alerts import report
from ..graphql.retry import outcome, managed
import logging
from ..graphql.operation_constants import OPERATIONS
from datetime import timedelta
from odoo import api, fields, models
from ..graphql import imports, inbound as phase3
from ..graphql.client import GraphQLError, gid, legacy_id
from ..graphql.model_helpers import one

_logger = logging.getLogger(__name__)


class Job(models.Model):
    _name = 'shopify.graphql.inbound.job'
    _description = 'Shopify GraphQL Inbound Job'
    _rec_name = 'order_ref'
    _order = 'id desc'

    instance_id = fields.Many2one('shopify.instance.integration', required=True, index=True, ondelete='restrict')
    company_id = fields.Many2one(related='instance_id.company_id', store=True, index=True)
    operation = fields.Selection(OPERATIONS, required=True, index=True)
    order_ref = fields.Char(required=True, index=True)
    order_id = fields.Many2one('sale.order', ondelete='restrict')
    state = fields.Selection([('draft', 'Pending'), ('completed', 'Completed'), ('failed', 'Failed'), ('review', 'Review')],
                            default='draft', required=True, index=True)
    attempts = fields.Integer()
    error = fields.Text()
    log_id = fields.Many2one('shopify.log', ondelete='set null')

    def enqueue(self, instance, operation, ref):
        """Deduplicate outstanding work under the instance transaction lock."""
        if not instance._graphql_lock():
            raise GraphQLError('Store busy; retry later.')
        ref = legacy_id(gid('Order', ref))
        pending = self.search([('instance_id', '=', instance.id), ('operation', '=', operation),
                               ('order_ref', '=', ref), ('state', 'in', ['draft', 'failed', 'review'])], limit=1)
        if pending:
            return pending
        return self.create({'instance_id': instance.id, 'operation': operation, 'order_ref': ref})

    def discover(self, instance, operation, start=False, end=False, explicit=False, scheduled=False):
        """Enumerate changed orders with an independent checkpoint; enqueue before advancing it."""
        if not instance._graphql_lock():
            raise GraphQLError('Store busy; retry later.')
        client = instance._graphql_client()
        checkpoint_model = self.env['shopify.graphql.sync.checkpoint']
        checkpoint = checkpoint_model.search([('instance_id', '=', instance.id), ('operation', '=', operation)], limit=1)
        end = fields.Datetime.to_datetime(end or fields.Datetime.now())
        start = fields.Datetime.to_datetime(start or (checkpoint.last_sync - timedelta(minutes=5) if scheduled and checkpoint.last_sync else end - timedelta(days=30)))
        if start > end:
            raise GraphQLError('Invalid order date range.')
        if explicit:
            refs = [x.strip() for x in explicit.replace(';', ',').split(',') if x.strip()]
        else:
            search = 'updated_at:>="%s" updated_at:<="%s"' % (start.isoformat() + 'Z', end.isoformat() + 'Z')
            if operation == 'cancel':
                search += ' status:cancelled'
            if operation == 'reconcile':
                refs = self.env['sale.order'].search([('instance_id', '=', instance.id), ('shopify_order_reference_id', '!=', False),
                                                       ('write_date', '>=', start), ('write_date', '<=', end)]).mapped('shopify_order_reference_id')
            else:
                refs = imports.refs(client, 'orders', search)
        jobs = self.browse()
        for ref in refs:
            job = self.enqueue(instance, operation, ref)
            if not scheduled and job.state in ('failed', 'review'):
                job.action_retry()
            jobs |= job
        if scheduled and not explicit:
            if checkpoint:
                checkpoint.last_sync = end
            else:
                checkpoint_model.create({'instance_id': instance.id, 'operation': operation, 'last_sync': end})
        return jobs

    def _run(self):
        """Refetch the current authoritative remote state and execute one operation."""
        self.ensure_one()
        instance = self.instance_id
        client = instance._graphql_client()
        data = phase3.order_summary(client, self.order_ref)
        if data.get('test') and not instance.graphql_allow_test_orders:
            return ['Shopify test order skipped.']
        orders = self.env['sale.order'].with_company(instance.company_id)
        if self.operation == 'cancel':
            order, warnings = orders._graphql_cancel_order(instance, data, client)
            self.order_id = order
            return warnings
        order = one(orders.search([('instance_id', '=', instance.id), ('shopify_order_reference_id', '=', self.order_ref)]), 'order')
        if not order:
            # Date scans cover orders not yet imported, without creating unrelated sales records.
            return ['Order not mapped in Odoo; import its order first.']
        self.order_id = order
        order._graphql_sync_risk(client)
        if self.operation == 'risk':
            return ['Risk assessment requires authorized review.'] if order.graphql_risk_state in ('review', 'unknown', 'rejected') else []
        if self.operation == 'refund':
            return self.env['shopify.graphql.refund'].sync_order(order, client)
        if self.operation == 'return':
            return self.env['shopify.graphql.return'].sync_order(order, client)
        order._graphql_import_transactions(data)
        try:
            with self.env.cr.savepoint():
                if self.operation == 'payment':
                    return order._graphql_reconcile_transactions(data) if instance.graphql_auto_payments else []
                return order._graphql_reconcile_transactions(data, register=False)
        except GraphQLError as error:
            # Keep imported financial evidence even when accounting policy blocks posting.
            return [str(error)]

    def action_process(self):
        """Execute independently and preserve safe log messages and failure/review states."""
        for job in self.filtered(lambda j: j.state == 'draft'):
            instance = job.instance_id
            if not instance.active or managed(job) or not instance._graphql_lock():
                continue
            job = job.with_company(instance.company_id)
            log = job.log_id or self.env['shopify.log'].with_context(company_id=instance.company_id.id).generate_shopify_logs('order', 'import', instance, 'GraphQL Phase 3: ' + job.operation)
            job.write({'log_id': log.id, 'attempts': job.attempts + 1})
            failure = False
            try:
                with operation_context(source_model=job._name, source_id=job.id, business_attempt=job.attempts, operation=job.operation, reference=job.order_ref), self.env.cr.savepoint():
                    warnings = job._run()
                message = '\n'.join(warnings) or 'Operation completed.'
                job.write({'state': 'review' if warnings else 'completed', 'error': message if warnings else False})
                failure = GraphQLError(message) if warnings else False
            except Exception as error:
                failure = error
                message = str(error) if isinstance(error, GraphQLError) else 'Processing failed (%s).' % type(error).__name__
                job.write({'state': 'failed', 'error': message})
                _logger.warning('Shopify inbound job %s failed: %s', job.id, type(error).__name__)
            self.env['shopify.log.line'].create({'shopify_operation_id': log.id, 'instance_id': instance.id,
                'shopify_operation_name': 'order', 'shopify_operation_type': 'import',
                'shopify_operation_message': '%s %s: %s' % (job.operation, job.order_ref, message),
                'fault_operation': job.state != 'completed'})
            outcome(instance, job.operation, job.order_ref, job, failure, log)
            log.shopify_operation_message = 'Phase 3 operation: ' + job.state
        return True

    def action_retry(self):
        """Explicitly retry failed and review jobs with fresh Shopify data."""
        return self.env['shopify.retry.record']._queue_targets(self.filtered(lambda j: j.state in ('failed', 'review')))

    @api.model
    def _cron_discover(self):
        """Independently discover configured operations; checkpoints survive successful enumeration only."""
        for instance in self.env['shopify.instance.integration'].search([]):
            for operation, enabled in [('cancel', instance.graphql_auto_cancel), ('refund', instance.graphql_auto_refunds),
                ('return', instance.graphql_auto_returns), ('risk', instance.graphql_auto_risk), ('payment', instance.graphql_auto_payments),
                ('reconcile', instance.graphql_auto_payments)]:
                if enabled:
                    try:
                        with self.env.cr.savepoint():
                            self.discover(instance, operation, scheduled=True)
                        report(instance, operation, 'discovery')
                    except Exception as error:
                        report(instance, operation, 'discovery', str(error) if isinstance(error, GraphQLError) else type(error).__name__)
                        _logger.warning('Shopify discovery %s/%s: %s', instance.id, operation, type(error).__name__)
            if instance.graphql_auto_import_inventory:
                try:
                    with self.env.cr.savepoint():
                        self.env['shopify.graphql.inventory.adjustment'].prepare(instance, auto=True)
                    report(instance, 'inventory_import', 'discovery')
                except Exception as error:
                    report(instance, 'inventory_import', 'discovery', str(error) if isinstance(error, GraphQLError) else type(error).__name__)
                    _logger.warning('Shopify inventory import %s: %s', instance.id, type(error).__name__)

    @api.model
    def _cron_process(self):
        """Use the configured store batch size without blocking unrelated instances."""
        for instance in self.env['shopify.instance.integration'].search([]):
            try:
                with self.env.cr.savepoint():
                    self.search([('instance_id', '=', instance.id), ('state', '=', 'draft')],
                                order='id', limit=max(1, min(100, instance.graphql_outbound_batch or 25))).action_process()
            except Exception as error:
                _logger.warning('Shopify job batch %s: %s', instance.id, type(error).__name__)


class ShopifySafeDeletion(models.Model):
    _inherit = 'shopify.graphql.inbound.job'

    def unlink(self):
        """Keep completed, claimed and remotely uncertain audit targets intact."""
        from ..graphql.recovery import guard_delete
        guard_delete(self)
        return super().unlink()
