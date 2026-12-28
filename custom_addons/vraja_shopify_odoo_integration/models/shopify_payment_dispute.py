"""Read-only Shopify dispute evidence summary; actual deductions are booked from settlement rows."""
from odoo import api, fields, models
from odoo.exceptions import AccessError
from ..graphql.client import GraphQLError, legacy_id
from ..graphql.settlements import account_rows, DISPUTE, decimal_amount
from ..graphql.alerts import report


class ShopifyPaymentDispute(models.Model):
    _name = 'shopify.payment.dispute'
    _description = 'Shopify Payment Dispute'
    _rec_name = 'reference'
    _order = 'initiated_at desc, id desc'

    instance_id = fields.Many2one('shopify.instance.integration', required=True, index=True, ondelete='restrict')
    company_id = fields.Many2one(related='instance_id.company_id', store=True, index=True)
    reference = fields.Char(required=True, index=True)
    remote_status = fields.Char()
    dispute_type = fields.Char()
    reason = fields.Char()
    finalized_at = fields.Date()
    settlement_ids = fields.One2many('shopify.settlement.transaction','dispute_id')
    order_ref = fields.Char(index=True)
    order_id = fields.Many2one('sale.order', ondelete='set null')
    currency_id = fields.Many2one('res.currency', required=True)
    amount = fields.Monetary()
    initiated_at = fields.Date()
    response_deadline = fields.Date()
    responsible_id = fields.Many2one('res.users')
    notes = fields.Text()
    reviewed = fields.Boolean()
    synced_at = fields.Datetime()
    _key = models.Constraint('UNIQUE(instance_id,reference)', 'Dispute already exists.')

    def write(self, vals):
        """Allow finance managers to maintain review notes only."""
        if not self.env.su and set(vals) - {'notes','responsible_id','reviewed'}:
            raise AccessError('Remote dispute source fields cannot be edited manually.')
        return super().write(vals)

    @api.model
    def _import_disputes(self, store):
        """Update dispute status without submitting evidence or guessing accounting treatment."""
        store._check_settlement_enabled()
        if not store._graphql_lock():
            raise GraphQLError('Store busy.', 'contention')
        records = self.browse()
        for row in account_rows(store._graphql_client(), 'disputes', DISPUTE):
            currency = self.env['res.currency'].search([('name','=',row['amount']['currencyCode'])],limit=1)
            if not currency:
                raise GraphQLError('Unknown dispute currency.')
            ref = legacy_id(row['id'])
            order_ref = legacy_id((row.get('order') or {}).get('id'))
            order = self.env['sale.order'].search([('instance_id','=',store.id),('shopify_order_reference_id','=',order_ref)]) if order_ref else self.env['sale.order']
            rec = self.search([('instance_id','=',store.id),('reference','=',ref)],limit=1)
            vals = {'instance_id':store.id,'reference':ref,'remote_status':row['status'],'dispute_type':row.get('type'),
                    'reason':(row.get('reasonDetails') or {}).get('reason'),'finalized_at':(row.get('finalizedOn') or '')[:10] or False,
                    'order_ref':order_ref,'order_id':order.id if len(order)==1 else False,'currency_id':currency.id,
                    'amount':float(decimal_amount(row['amount'])),'initiated_at':(row.get('initiatedAt') or '')[:10] or False,
                    'response_deadline':(row.get('evidenceDueBy') or '')[:10] or False,'synced_at':fields.Datetime.now()}
            if rec:
                if rec.remote_status != row['status']:
                    vals['reviewed'] = False
                rec.write(vals)
            else:
                rec = self.create(vals)
            if not rec.reviewed and (not rec.response_deadline or rec.response_deadline <= fields.Date.add(fields.Date.today(),days=3)):
                report(store,'dispute_import',ref,'Dispute requires review.')
            self.env['shopify.settlement.transaction'].search([('instance_id','=',store.id),('source_type','=','DISPUTE'),('source_id','=',ref)]).write({'dispute_id':rec.id})
            records |= rec
        return records
