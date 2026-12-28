"""Shared deletion guard for queue/job records; business records are never removed."""
from odoo.exceptions import UserError


def guard_delete(records):
    """Protect completed effects, current claims and uncertain remote writes under store locks."""
    for record in records:
        store=record.instance_id
        if store and not store._graphql_lock():
            raise UserError('This store is processing work. Retry deletion later.')
        retries=record.env['shopify.retry.record'].search([
            ('target_model','=',record._name),('target_id','=',record.id)])
        if record.state not in ('draft','failed') or retries.filtered(lambda x:x.state=='processing' or x.verification_required):
            raise UserError('Completed, processing or uncertain work cannot be deleted. Use Retry or remote verification.')
        if 'retry_dispatch_claim' in record._fields and record.retry_dispatch_claim:
            raise UserError('This job has an active or unresolved processing claim.')
        if 'sale_order_id' in record._fields and record.sale_order_id:
            raise UserError('This line has an Odoo sales order. Resume its pending workflow instead of deleting history.')
        if record._name=='order.data.queue.line' and record.env['sale.order'].search_count([
            ('instance_id','=',store.id),('shopify_order_reference_id','=',record.order_data_id)]):
            raise UserError('An order already exists for this reference. Preserve its queue history.')
        if record._name=='shopify.graphql.outbound.job' and record.attempts and not retries:
            raise UserError('Historical outbound attempts need remote verification before deletion.')
        if record._name=='shopify.graphql.inbound.job' and record.attempts:
            raise UserError('An attempted inbound job may have business effects. Retry it instead of deleting audit history.')
        retries.sudo().write({'state':'cancelled','next_retry':False})
        for retry in retries:
            retry.sudo()._history('cancel','Original unprocessed/failed target safely deleted',record.env.uid)
