from .normalization import customer_label, digital_order
from .diagnostics import formatted, sanitize
from .diagnostics import operation_context
"""Shared connector utility functions; no Odoo model declarations."""
from .alerts import report
from .retry import outcome, managed
import json
import re
import logging
from datetime import timedelta
from odoo import fields
from odoo.exceptions import UserError
from .client import GraphQLError, legacy_id
from . import imports


_logger = logging.getLogger(__name__)


CONFIG = {
    'product': ('product.data.queue', 'shopify_product_queue_line_ids', 'product_data_id',
                'product_data_to_process', 'shopify_product_queue_id', 'last_product_synced_date'),
    'customer': ('customer.data.queue', 'customer_queue_line_ids', 'customer_id',
                 'customer_data_to_process', 'customer_queue_id', 'last_synced_customer_date'),
    'order': ('order.data.queue', 'shopify_order_queue_line_ids', 'order_data_id',
              'order_data_to_process', 'shopify_order_queue_id', 'last_order_synced_date'),
}


class _ShopDetails:
    """Minimal compatibility wrapper for existing shop detail calls."""

    def __init__(self, data):
        """Keep non-sensitive shop metadata."""
        self.data = data

    def to_dict(self):
        """Expose the existing timezone key."""
        return {'name': self.data['name'], 'iana_timezone': self.data['ianaTimezone']}


def _enqueue(instance, kind, start=False, end=False, explicit=False, shipped=False):
    """Stream remote IDs into deduplicated batches; advance only complete fetch checkpoints."""
    client = instance._graphql_client()
    if not instance._graphql_lock():
        raise UserError('Another Shopify synchronization is running for this instance.')
    model_name, lines, id_field, payload_field, parent_field, checkpoint = CONFIG[kind]
    queue_model = instance.env[model_name].with_company(instance.company_id)
    line_model = queue_model.env[queue_model._fields[lines].comodel_name]
    if shipped:
        checkpoint = 'graphql_last_shipped_sync'
    end = fields.Datetime.to_datetime(end or fields.Datetime.now())
    start = fields.Datetime.to_datetime(start or instance[checkpoint] or end - timedelta(days=10))
    if start > end:
        raise UserError('From date must precede To date.')
    query = 'updated_at:>="%s" updated_at:<="%s"' % (start.isoformat() + 'Z', end.isoformat() + 'Z')
    if kind == 'order':
        query += ' fulfillment_status:shipped' if shipped else ' status:any (fulfillment_status:unshipped OR fulfillment_status:partial OR financial_status:paid OR financial_status:partially_paid)'
    if explicit:
        ids = re.split(r'[\s,;]+', explicit.strip())
        if not all(value.isdecimal() for value in ids):
            raise UserError('Enter comma-separated numeric Shopify IDs.')
        refs = iter(dict.fromkeys(ids))
    else:
        refs = imports.named_refs(client, {'product': 'products', 'customer': 'customers', 'order': 'orders'}[kind], query)
    if not explicit and instance.env.context.get('shopify_manual_import'):
        # A corrected Odoo mapping does not update Shopify's updatedAt timestamp.
        # Include retained failures independently of the advanced discovery checkpoint.
        from itertools import chain
        failed = line_model.search([('instance_id','=',instance.id),('state','=','failed')], limit=200, order='id')
        if kind == 'order':
            failed = failed.filtered(lambda line: not line[parent_field] or line[parent_field].order_queue_type == ('shipped' if shipped else 'unshipped'))
        refs = chain(refs, failed.mapped(id_field))
    queue = queue_model.browse()
    queue_ids = []
    count = 0
    try:
        for remote in refs:
            if kind == 'order' and not shipped and isinstance(remote, dict) and remote.get('displayFulfillmentStatus') == 'FULFILLED':
                # Paid digital orders can be remotely fulfilled without any shipment.
                # Exclude fulfilled physical orders before staging them as unshipped.
                lines = imports.nested(client, 'order', remote['id'], 'lineItems', 'requiresShipping currentQuantity')
                if not digital_order({'lineItems':lines}):
                    continue
            label = (customer_label(remote) if kind == 'customer' else remote.get('name') or remote.get('title')) if isinstance(remote, dict) else None
            remote = legacy_id(remote['id'] if isinstance(remote, dict) else remote)
            if not label and kind in ('order', 'product', 'customer'):
                node = imports.detail(client, kind, kind.title(), remote, 'id name' if kind == 'order' else 'id title' if kind == 'product' else 'id displayName firstName lastName')
                label = customer_label(node) if kind == 'customer' else node.get('name') or node.get('title')
            domain = [('instance_id', '=', instance.id), (id_field, '=', remote),
                      ('state', 'in', ['draft', 'partially_completed', 'failed'])]
            if kind == 'order':
                domain.append(('shopify_order_queue_id.order_queue_type', '=', 'shipped' if shipped else 'unshipped'))
            pending = line_model.search(domain, limit=1)
            if pending:
                if not pending[parent_field]:
                    # Legacy parent deletion left a recoverable line: attach it below.
                    pass
                else:
                    if pending.state in ('failed', 'partially_completed'):
                        pending.action_queue_retry()
                    if label:
                        pending.name = label
                    if pending[parent_field].id not in queue_ids:
                        queue_ids.append(pending[parent_field].id)
                    continue
            if not queue or count >= 50:
                vals = {'instance_id': instance.id}
                if kind == 'order':
                    vals['order_queue_type'] = 'shipped' if shipped else 'unshipped'
                queue = queue_model.create(vals)
                queue_ids.append(queue.id)
                count = 0
            values = {'name': label or remote, 'instance_id': instance.id, id_field: remote,
                      parent_field: queue.id, payload_field: json.dumps({'graphql_ref': remote})}
            if pending:
                pending.write(values)
                if pending.state in ('failed', 'partially_completed'):
                    pending.action_queue_retry()
            else:
                line_model.create(values)
            count += 1
    except GraphQLError as error:
        raise UserError(str(error)) from None
    if not explicit and (not instance[checkpoint] or end > instance[checkpoint]):
        # Explicit historical windows must not create a gap ahead of an existing checkpoint.
        if not instance[checkpoint] or start <= instance[checkpoint]:
            instance[checkpoint] = end
    return queue_ids


def _process(queues, kind, instance=False):
    """Use savepoints for individual records, safe logs, bounded cron batches and retryable failures."""
    model_name, line_field, id_field, payload_field, _, _ = CONFIG[kind]
    if instance:
        queues = queues.search([('instance_id', '=', instance.id), ('state', '!=', 'completed')], order='id')
    remaining = 50 if queues.env.context.get('from_cron') else None
    for queue in queues:
        store = queue.instance_id
        if not store or not store.active:
            continue
        store = store.with_company(store.company_id)
        if not store._graphql_lock():
            continue
        queue = queue.with_company(store.company_id)
        log = queue.shopify_log_id or queue.env['shopify.log'].with_context(
            company_id=store.company_id.id).generate_shopify_logs(kind, 'import', store, 'GraphQL processing')
        queue.shopify_log_id = log
        states = ['draft', 'partially_completed'] if remaining is not None else ['draft', 'partially_completed', 'failed']
        for line in queue[line_field].filtered(lambda rec: rec.state in states):
            if remaining is not None:
                if remaining <= 0:
                    return
                remaining -= 1
            if line.instance_id != store or managed(line) or (queue.env.context.get("shopify_retry_target") and line.id != queue.env.context["shopify_retry_target"]):
                continue
            # Global short transaction lock also protects cross-store SKU/email matching.
            queue.env.cr.execute('SELECT pg_advisory_xact_lock(%s)', (190620,))
            diagnostics = []
            try:
                with operation_context(source_model=line._name, source_id=line.id, business_attempt=line.number_of_fails+1, operation=kind+"_import", reference=line[id_field], _diagnostic_events=diagnostics), queue.env.cr.savepoint():
                    client = store._graphql_client()
                    ref = line[id_field]
                    if kind == 'product':
                        data = imports.product(client, ref, store.is_sync_images)
                        record, warnings = queue.env['shopify.product.listing']._graphql_import(store, data)
                        record.product_data_queue_id = queue
                        if store.graphql_import_stock_with_products:
                            try:
                                with queue.env.cr.savepoint():
                                    counts = queue.env['shopify.graphql.inventory.adjustment'].prepare(
                                        store, products=record.shopify_product_listing_items.product_id, auto=False)
                                    warnings.append('Stock import prepared %s count records; review Inventory Adjustments.' % len(counts))
                            except Exception as error:
                                warnings.append('Product imported; stock preparation failed: %s' % str(error))
                                store._graphql_audit({'status':'local_failure','operation':'product_stock_import',
                                    'local_error':str(error),'exception_type':type(error).__name__})
                    elif kind == 'customer':
                        data = imports.customer(client, ref)
                        record = queue.env['res.partner']._graphql_import_customer(store, data)
                        line.res_partner_id = record
                        warnings = []
                    else:
                        from ..graphql import inbound as phase3
                        data = phase3.order_summary(client, ref)
                        if data.get('cancelledAt'):
                            record, warnings = queue.env['sale.order']._graphql_cancel_order(store, data, client)
                        else:
                            data = imports.order(client, ref)
                            record, warnings = queue.env['sale.order']._graphql_import_order(
                                store, data, client, shipped=queue.order_queue_type == 'shipped')
                        if not record:
                            raise GraphQLError('No sales order created: ' + '; '.join(warnings))
                        line.sale_order_id = record
                    line.name = customer_label(data) if kind == 'customer' else data.get('name') or data.get('title') or line.name
                    line[payload_field] = json.dumps(data, ensure_ascii=False)
                    line.state = 'completed'
                    _log_line(log, kind, line, 'Reference %s processed.' % ref, False, diagnostics)
                    for warning in warnings:
                        _log_line(log, kind, line, warning, not warning.startswith('Stock import prepared'), diagnostics)
                operation = ('shipped_import' if queue.order_queue_type == 'shipped' else 'order_import') if kind == 'order' else kind + '_import'
                # Order workflow warnings are handled independently; completed import is not replayed.
                outcome(store, operation, line[id_field], line, False, log)
                errors = [warning for warning in warnings if not warning.startswith('Stock import prepared')]
                if errors:
                    report(store, operation, line[id_field], '; '.join(errors), log)
            except Exception as error:
                line.write({'state': 'failed', 'number_of_fails': line.number_of_fails + 1})
                message = '%s: %s' % (type(error).__name__, sanitize(str(error), (store.shopify_pwd,store.shopify_secret_key),key='local_error'))
                _log_line(log, kind, line, message, True, diagnostics)
                operation = ('shipped_import' if queue.order_queue_type == 'shipped' else 'order_import') if kind == 'order' else kind + '_import'
                outcome(store, operation, line[id_field], line, error, log)
                _logger.warning('Shopify %s reference %s failed: %s', kind, line[id_field], type(error).__name__)
        log.shopify_operation_message = 'GraphQL processing finished; review failed lines and warnings.'


def _log_line(log, kind, line, message, fault, diagnostics=None):
    """Attach sanitized attempt data to the exact log line users open from their queue."""
    message = sanitize(str(message), (log.instance_id.shopify_pwd,log.instance_id.shopify_secret_key), key='local_error')
    vals = {'shopify_operation_id': log.id, 'shopify_operation_name': kind,
            'shopify_operation_type': 'import', 'instance_id': log.instance_id.id,
            'shopify_operation_message': message, 'fault_operation': fault,
            'diagnostic_source_model':line._name,'diagnostic_source_id':line.id,
            'process_request_message':formatted([event.get('request') for event in diagnostics or [] if event.get('request') is not None] or {'notice':'No API request was made in this processing attempt.'},(log.instance_id.shopify_pwd,log.instance_id.shopify_secret_key)),
            'process_response_message':formatted([event.get('response') for event in diagnostics or [] if event.get('response') is not None] or {'notice':'No HTTP response received in this processing attempt.','local_error':message},(log.instance_id.shopify_pwd,log.instance_id.shopify_secret_key)),
            'diagnostic_details':formatted({'message':message,'attempts':[{k:v for k,v in event.items() if k not in ('request','response')} for event in diagnostics or []]},(log.instance_id.shopify_pwd,log.instance_id.shopify_secret_key))}
    vals[{'product': 'product_queue_line', 'customer': 'graphql_customer_queue_line_id',
          'order': 'graphql_order_queue_line_id'}[kind]] = line.id
    log.env['shopify.log.line'].sudo().create(vals)
