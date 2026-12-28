"""Odoo model: shopify.order.payment.transactions. All connector implementations are maintained here."""
from odoo import models, fields
from ..graphql.client import GraphQLError

class ShopifyOrderPaymentTransactions(models.Model):
    _name = 'shopify.order.payment.transactions'
    _description = "Shopify Order Payment Transactions"

    sale_order_id = fields.Many2one("sale.order", string="Sale Order", copy=False)
    payment_transaction_id = fields.Char(string="Payment Transaction")
    auto_workflow_id = fields.Many2one("order.workflow.automation", string="Auto Sales Workflow",
                                       copy=False)
    payment_gateway_id = fields.Many2one("shopify.payment.gateway", string="Payment Gateway", copy=False)
    amount = fields.Float(string="Amount")


class ShopifyOrderPaymentTransactionsGraphQLAccounting(models.Model):
    _inherit = 'shopify.order.payment.transactions'

    graphql_payment_id = fields.Many2one('account.payment', copy=False, ondelete='restrict',
                                          help='Odoo payment registered for this Shopify transaction.')
    graphql_transaction_state = fields.Selection([('recorded', 'Recorded'), ('registered', 'Registered')],
                                                 default='recorded', copy=False)
    graphql_currency_id = fields.Many2one('res.currency')
    graphql_transaction_kind = fields.Char()
    graphql_processed_at = fields.Datetime()


class ShopifyOrderPaymentTransactionsGraphQLPayments(models.Model):
    _inherit = 'shopify.order.payment.transactions'

    graphql_instance_id = fields.Many2one(related='sale_order_id.instance_id', store=True, index=True)
    graphql_company_id = fields.Many2one(related='sale_order_id.company_id', store=True, index=True)
    graphql_remote_status = fields.Char(help='Original Shopify transaction status.')
    graphql_parent_ref = fields.Char(help='Parent authorization/capture reference.')
    graphql_phase3_imported = fields.Boolean(copy=False, help='Transaction created through Phase 3 mapping, not legacy accounting.')
    graphql_refund_id = fields.Many2one('shopify.graphql.refund', copy=False, ondelete='restrict')
    graphql_accounting_message = fields.Char(copy=False, help='Safe transaction processing or reconciliation review status.')

    def _graphql_reconcile_payment(self, invoices):
        """Use native receivable reconciliation in oldest-invoice order, retaining unmatched credit."""
        self.ensure_one()
        order = self.sale_order_id
        payment = self.graphql_payment_id
        if not payment or not payment.move_id or payment.move_id.state != 'posted':
            raise GraphQLError('Posted payment receivable is not available.')
        allowed = self.graphql_refund_id.credit_note_ids if self.graphql_transaction_kind == 'REFUND' else order.invoice_ids.filtered(lambda inv: inv.move_type == 'out_invoice')
        if invoices - allowed:
            raise GraphQLError('Invoice is not linked to this order/refund.')
        if payment.company_id != order.company_id or payment.currency_id != order.currency_id or payment.partner_id.commercial_partner_id != order.partner_id.commercial_partner_id:
            raise GraphQLError('Existing payment company, currency or customer differs.')
        lines = payment.move_id.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable' and not line.reconciled)
        for invoice in invoices.sorted(lambda rec: (rec.invoice_date or fields.Date.today(), rec.id)):
            if (invoice.company_id != order.company_id or invoice.commercial_partner_id != order.partner_id.commercial_partner_id
                    or invoice.currency_id != order.currency_id or invoice.state != 'posted'):
                raise GraphQLError('Invoice currency/company/partner mismatch.')
            for receivable in invoice.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable' and not line.reconciled):
                remaining = lines.filtered(lambda line: not line.reconciled and line.account_id == receivable.account_id
                                           and line.partner_id.commercial_partner_id == receivable.partner_id.commercial_partner_id
                                           and line.amount_residual * receivable.amount_residual < 0)
                if remaining:
                    (remaining[:1] | receivable).reconcile()
        self.graphql_accounting_message = 'Posted payment reconciled where possible; remaining balance retained.'

    def _graphql_post_payment(self, invoices=False, refund=False):
        """Create one native payment per successful transaction, then reconcile permitted invoices."""
        self.ensure_one()
        order = self.sale_order_id
        if not order.graphql_managed_order or order.graphql_historical_shipment or order.graphql_historical_cancelled:
            raise GraphQLError('Historical or legacy orders require explicit manual accounting review.')
        if self.graphql_remote_status != 'SUCCESS' or self.graphql_transaction_kind not in (('REFUND',) if refund else ('SALE', 'CAPTURE')):
            return
        if self.graphql_currency_id != order.currency_id or self.amount <= 0:
            raise GraphQLError('Transaction amount or currency is not eligible for payment posting.')
        if self.graphql_payment_id:
            payment = self.graphql_payment_id
            if (payment.company_id != order.company_id or payment.currency_id != order.currency_id
                    or payment.partner_id.commercial_partner_id != order.partner_id.commercial_partner_id
                    or payment.payment_type != ('outbound' if refund else 'inbound')
                    or not order.currency_id.is_zero(payment.amount - self.amount)):
                raise GraphQLError('Existing linked payment does not match this transaction.')
        if not self.graphql_payment_id:
            if not self.graphql_phase3_imported:
                raise GraphQLError('Legacy transaction has no linked payment; reconcile manually to avoid duplicates.')
            gateway = self.payment_gateway_id
            journal, method, workflow = gateway._graphql_payment_settings(order, outbound=refund)
            values = {'payment_type': 'outbound' if refund else 'inbound', 'partner_type': 'customer',
                      'partner_id': order.partner_id.id, 'amount': self.amount, 'currency_id': self.graphql_currency_id.id,
                      'journal_id': journal.id, 'payment_method_line_id': method.id,
                      'date': self.graphql_processed_at.date() if self.graphql_processed_at else fields.Date.context_today(self)}
            payment_model = self.env['account.payment'].with_company(order.company_id)
            if 'memo' in payment_model._fields:
                values['memo'] = 'Shopify transaction ' + self.payment_transaction_id
            elif 'ref' in payment_model._fields:
                values['ref'] = 'Shopify transaction ' + self.payment_transaction_id
            payment = payment_model.create(values)
            payment.action_post()
            if not payment.move_id or payment.move_id.state != 'posted':
                raise GraphQLError('Clearing payment did not produce a posted journal entry.')
            self.write({'graphql_payment_id': payment.id, 'graphql_transaction_state': 'registered', 'auto_workflow_id': workflow.id})
        if invoices:
            self._graphql_reconcile_payment(invoices)
