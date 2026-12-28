"""Odoo model: shopify.graphql.refund. All connector implementations are maintained here."""
import json
from collections import defaultdict
from odoo import fields, models, Command
from odoo.exceptions import AccessError
from ..graphql.alerts import report
from ..graphql import inbound as phase3, validation
from ..graphql.client import GraphQLError, legacy_id
from ..graphql.model_helpers import one, remote_date

def currency_amount(value, currency):
    """Read the explicitly matching currency, not a converted Shopify amount."""
    for key in ('presentmentMoney', 'shopMoney'):
        entry = (value or {}).get(key) or {}
        if entry.get('currencyCode') == currency.name:
            return float(validation.decimal_amount(entry['amount']))
    raise GraphQLError('Refund currency does not match order currency.')


class Refund(models.Model):
    _name = 'shopify.graphql.refund'
    _description = 'Shopify GraphQL Refund'
    _rec_name = 'refund_ref'

    instance_id = fields.Many2one('shopify.instance.integration', required=True, ondelete='restrict', index=True)
    company_id = fields.Many2one(related='instance_id.company_id', store=True, index=True)
    order_id = fields.Many2one('sale.order', required=True, ondelete='restrict')
    refund_ref = fields.Char(required=True, index=True)
    currency_id = fields.Many2one(related='order_id.currency_id', store=True)
    amount = fields.Monetary(currency_field='currency_id')
    refunded_at = fields.Datetime()
    snapshot = fields.Text(readonly=True)
    state = fields.Selection([('recorded', 'Recorded'), ('draft', 'Draft credit notes'), ('posted', 'Posted'),
                              ('review', 'Review')], default='recorded', required=True)
    credit_note_ids = fields.One2many('account.move', 'graphql_refund_id')
    transaction_ids = fields.One2many('shopify.order.payment.transactions', 'graphql_refund_id')
    error = fields.Text()
    approved = fields.Boolean(copy=False, readonly=True)
    credit_stage = fields.Selection([('pending','Pending'),('done','Completed'),('failed','Failed')], default='pending')
    posting_stage = fields.Selection([('pending','Pending'),('done','Completed'),('failed','Failed')], default='pending')
    payment_stage = fields.Selection([('pending','Pending'),('done','Completed'),('failed','Failed')], default='pending')
    reconcile_stage = fields.Selection([('pending','Pending'),('done','Completed'),('failed','Failed')], default='pending')
    return_stage = fields.Selection([('pending','Pending'),('done','Completed'),('failed','Failed')], default='pending')
    _unique_ref = models.Constraint('UNIQUE(instance_id, refund_ref)', 'Refund already mapped for this store.')

    def sync_order(self, order, client):
        """Upsert each refund and retain durable review records on accounting failures."""
        warnings = []
        for data in phase3.refunds(client, order.shopify_order_reference_id):
            ref = legacy_id(data['id'])
            record = one(self.search([('instance_id', '=', order.instance_id.id), ('refund_ref', '=', ref)]), 'refund')
            if record and record.order_id != order:
                raise GraphQLError('Refund belongs to another order.')
            values = {'order_id': order.id, 'instance_id': order.instance_id.id, 'refund_ref': ref,
                      'refunded_at': remote_date(data.get('createdAt')), 'snapshot': json.dumps(data)}
            if not record:
                record = self.create(values)
            else:
                record.write(values)
            issues = []
            try:
                with self.env.cr.savepoint():
                    record.amount = currency_amount(data['totalRefundedSet'], order.currency_id)
                    transactions = order._graphql_import_transactions({'transactions': data.get('transactions', [])})
                    for txn in transactions.filtered(lambda t: t.graphql_transaction_kind == 'REFUND'):
                        if txn.graphql_refund_id and txn.graphql_refund_id != record:
                            raise GraphQLError('Refund transaction already belongs to another refund.')
                        txn.graphql_refund_id = record
            except Exception as exc:
                issues.append('Refund data: ' + (str(exc) if isinstance(exc, GraphQLError) else type(exc).__name__))
            store = order.instance_id
            if not issues and store.graphql_prepare_credit:
                if store.graphql_refund_approval and not record.approved:
                    issues.append('Refund approval required.')
                else:
                    record._run_stage('credit_stage', 'refund', lambda: record._prepare_credit(data), issues)
                    if record.credit_stage == 'done' and (store.graphql_post_credit or (record.credit_note_ids and all(n.state == 'posted' for n in record.credit_note_ids))):
                        record._run_stage('posting_stage', 'invoice_post', lambda: record._post_credit(data), issues)
                    if record.posting_stage == 'done' and store.graphql_refund_payment:
                        record._run_stage('payment_stage', 'payment', record._refund_payments, issues)
                        if record.payment_stage == 'done' and store.graphql_refund_reconcile:
                            record._run_stage('reconcile_stage', 'reconcile', record._reconcile_refunds, issues)
            if store.graphql_prepare_returns:
                record._run_stage('return_stage', 'return', lambda: self.env['shopify.graphql.return']._sync_refund_restock(record, data, client), issues)
            record._refresh_state()
            record.error = '\n'.join(issues) or False
            if issues:
                record.state = 'review'
                warnings.extend('Refund %s: %s' % (ref, issue) for issue in issues)
        return warnings

    def _prepare_credit(self, data):
        """Allocate exact product/shipping quantities to original posted invoice lines."""
        self.ensure_one()
        order = self.order_id
        order._graphql_check_risk()
        if not order.graphql_managed_order or order.graphql_historical_shipment or order.graphql_historical_cancelled:
            raise GraphQLError('Historical/legacy order requires manual credit note review.')
        if self.credit_note_ids:
            if any(note.state == 'cancel' for note in self.credit_note_ids) or not order.currency_id.is_zero(sum(self.credit_note_ids.mapped('amount_total')) - self.amount):
                raise GraphQLError('Existing linked credit notes do not match the refund.')
            return
        original = order.invoice_ids.filtered(lambda m: m.move_type == 'out_invoice' and m.state == 'posted')
        if not original or any(m.currency_id != order.currency_id or m.company_id != order.company_id for m in original):
            raise GraphQLError('Matching posted original invoice required.')
        prior = self.env['account.move'].search([('reversed_entry_id', 'in', original.ids), ('state', '!=', 'cancel'), ('move_type', '=', 'out_refund')])
        if any(not note.graphql_refund_id for note in prior) or any(not note.graphql_refund_id for note in order.invoice_ids.filtered(lambda m: m.move_type == 'out_refund' and m.state != 'cancel')):
            raise GraphQLError('Existing unlinked credit notes must be reconciled manually.')
        if self.amount <= 0 or self.currency_id.compare_amounts(sum(prior.mapped('amount_total')) + self.amount, sum(original.mapped('amount_total'))) > 0:
            raise GraphQLError('Cumulative refunds exceed original posted invoices.')
        allocated = defaultdict(list)
        used = defaultdict(float)
        line_model = self.env['account.move.line']
        def allocate(candidates, qty):
            """Allocate only previously uncredited original invoice quantities."""
            for line in candidates.sorted(lambda l: (l.move_id.invoice_date or fields.Date.today(), l.id)):
                if line.quantity <= 0:
                    continue
                previous = line_model.search([('graphql_origin_invoice_line_id', '=', line.id), ('move_id.state', '!=', 'cancel')])
                available = line.quantity - sum(previous.mapped('quantity')) - used[line.id]
                take = min(qty, max(0, available))
                if take:
                    allocated[line.move_id.id].append(Command.create({'product_id': line.product_id.id,
                        'name': line.name, 'account_id': line.account_id.id, 'quantity': take,
                        'product_uom_id': line.product_uom_id.id, 'price_unit': line.price_unit,
                        'discount': line.discount, 'tax_ids': [Command.set(line.tax_ids.ids)],
                        'graphql_origin_invoice_line_id': line.id}))
                    used[line.id] += take
                    qty -= take
                if qty <= 1e-8:
                    return
            if qty > 1e-8:
                raise GraphQLError('Refund quantity exceeds mapped original invoice quantities.')
        for entry in data['lines']:
            ref = legacy_id(entry['lineItem']['id'])
            sale_lines = order.order_line.filtered(lambda l: l.shopify_order_line_id == ref)
            candidates = original.invoice_line_ids.filtered(lambda l: l.sale_line_ids and set(l.sale_line_ids.ids) <= set(sale_lines.ids))
            if not sale_lines or not candidates:
                raise GraphQLError('Refunded Shopify line has no original invoice line.')
            allocate(candidates, entry['quantity'])
        shipping_used = defaultdict(float)
        for entry in data['shipping']:
            ref = legacy_id((entry.get('shippingLine') or {}).get('id'))
            delivery = original.invoice_line_ids.filtered(lambda l: any(l.sale_line_ids.mapped('is_delivery')))
            exact = delivery.filtered(lambda l: ref and ref in l.sale_line_ids.mapped('graphql_shipping_line_ref'))
            if exact:
                delivery = exact
            elif delivery.filtered(lambda l: any(l.sale_line_ids.mapped('graphql_shipping_line_ref'))):
                raise GraphQLError('Shopify shipping charge reference does not match an original invoice line.')
            if len(delivery) != 1 or delivery.quantity <= 0:
                raise GraphQLError('Shipping refund has ambiguous original delivery charge.')
            total = currency_amount(entry['subtotalAmountSet'], order.currency_id) + currency_amount(entry['taxAmountSet'], order.currency_id)
            previously = line_model.search([('graphql_origin_invoice_line_id', '=', delivery.id), ('move_id.state', '!=', 'cancel')])
            # Use gross monetary cap rather than fractional/duplicate delivered quantities.
            used_total = sum(previously.mapped('price_total')) + shipping_used[delivery.id]
            ratio = validation.shipping_credit_ratio(delivery.price_total, used_total, total, order.currency_id.rounding)
            allocated[delivery.move_id.id].append(Command.create({'product_id': delivery.product_id.id,
                'name': delivery.name, 'account_id': delivery.account_id.id, 'quantity': delivery.quantity,
                'product_uom_id': delivery.product_uom_id.id, 'price_unit': delivery.price_unit * ratio,
                'discount': delivery.discount, 'tax_ids': [Command.set(delivery.tax_ids.ids)],
                'graphql_origin_invoice_line_id': delivery.id, 'graphql_shipping_credit': True}))
            shipping_used[delivery.id] += total
        amount_only = not allocated
        if amount_only:
            product = self.instance_id.graphql_refund_adjustment_product_id
            if not product or product.type != 'service' or len(original) != 1 or self.amount <= 0:
                raise GraphQLError('Amount-only refund requires a configured service product and one original invoice.')
            invoice = original
            if product.company_id and product.company_id != order.company_id:
                raise GraphQLError('Refund adjustment product company mismatch.')
            product = product.with_company(order.company_id)
            # Draft only: the accountant must review actual tax and allocation for unexplained refunds.
            accounts = product.product_tmpl_id.get_product_accounts(fiscal_pos=invoice.fiscal_position_id)
            account = accounts.get('income')
            taxes = invoice.fiscal_position_id.map_tax(product.taxes_id.filtered(lambda t: t.company_id == order.company_id)) if invoice.fiscal_position_id else product.taxes_id.filtered(lambda t: t.company_id == order.company_id)
            if not account or taxes.filtered(lambda t: t.amount != 0):
                raise GraphQLError('Amount-only adjustment needs explicit tax/account review.')
            allocated[invoice.id].append(Command.create({'product_id': product.id, 'name': 'Shopify amount-only refund',
                'account_id': account.id, 'quantity': 1, 'price_unit': self.amount, 'tax_ids': [Command.set(taxes.ids)]}))
        notes = self.env['account.move'].with_company(order.company_id)
        for invoice in original.filtered(lambda m: m.id in allocated):
            notes |= notes.create({'move_type': 'out_refund', 'partner_id': invoice.partner_id.id,
                'company_id': invoice.company_id.id, 'currency_id': invoice.currency_id.id,
                'journal_id': invoice.journal_id.id, 'invoice_date': fields.Date.context_today(self),
                'invoice_origin': order.name, 'ref': 'Shopify refund ' + self.refund_ref,
                'reversed_entry_id': invoice.id, 'graphql_refund_id': self.id,
                'invoice_line_ids': allocated[invoice.id]})
        if not order.currency_id.is_zero(sum(notes.mapped('amount_total')) - self.amount):
            raise GraphQLError('Odoo credit note amount/tax differs from Shopify refund; manual allocation required.')
        # Posting is a separate durable stage; a later posting failure preserves drafts.

    def _post_credit(self, data):
        """Post exact allocated notes; amount-only adjustments require manual review."""
        if not self.credit_note_ids or self.credit_note_ids.filtered(lambda n: n.state == 'cancel'):
            raise GraphQLError('Valid credit notes required.')
        if not data['lines'] and not data['shipping'] and self.credit_note_ids.filtered(lambda n: n.state == 'draft'):
            raise GraphQLError('Amount-only refund must be posted manually.')
        if self.credit_note_ids.filtered(lambda n: n.state == 'draft') and not self.currency_id.is_zero(sum(self.transaction_ids.filtered(lambda t: t.graphql_remote_status == 'SUCCESS' and t.graphql_transaction_kind == 'REFUND').mapped('amount')) - self.amount):
            raise GraphQLError('Successful Shopify refund transactions must match the refund before auto-posting.')
        self.credit_note_ids.filtered(lambda n: n.state == 'draft').action_post()

    def _run_stage(self, field, operation, callback, issues):
        """Retain completed stages when an independent step fails."""
        try:
            with self.env.cr.savepoint():
                result = callback()
                self[field] = 'failed' if result else 'done'
        except Exception as exc:
            self[field] = 'failed'
            message = str(exc) if isinstance(exc, GraphQLError) else 'Processing failed (%s).' % type(exc).__name__
            issues.append(field + ': ' + message)
            report(self.instance_id, operation, 'refund:%s:%s' % (self.refund_ref, field), message)
        else:
            if result:
                issues.extend(result)
            report(self.instance_id, operation, 'refund:%s:%s' % (self.refund_ref, field), '; '.join(result) if result else False)

    def write(self, vals):
        """Restrict direct approval changes to authorized accountants."""
        if 'approved' in vals and not self.env.user.has_group('account.group_account_manager'):
            raise AccessError('Only an accounting manager may approve a Shopify refund.')
        return super().write(vals)

    def action_approve(self):
        """Authorize refund accounting without changing existing posted records."""
        if not self.env.user.has_group('account.group_account_manager'):
            raise AccessError('Only an accounting manager may approve a Shopify refund.')
        self.write({'approved': True})
        return self.action_retry()

    def _reconcile_refunds(self):
        """Reconcile only already registered successful refunds and verify residuals."""
        issues = []
        for txn in self.transaction_ids.filtered(lambda t: t.graphql_remote_status == 'SUCCESS' and t.graphql_transaction_kind == 'REFUND'):
            try:
                with self.env.cr.savepoint():
                    txn._graphql_reconcile_payment(self.credit_note_ids)
            except Exception as exc:
                issues.append(str(exc) if isinstance(exc, GraphQLError) else 'Refund reconciliation failed (%s).' % type(exc).__name__)
        if any(not self.currency_id.is_zero(n.amount_residual) for n in self.credit_note_ids):
            issues.append('Refund credit notes retain an unreconciled balance.')
        return issues

    def _refresh_state(self):
        """Reflect actual native credit note status without automatically reposting."""
        self.ensure_one()
        notes = self.credit_note_ids
        self.state = 'posted' if notes and all(n.state == 'posted' for n in notes) else 'draft' if notes else 'recorded'

    def _refund_payments(self):
        """Register successful external refunds only against the original linked payment and posted credit notes."""
        self.ensure_one()
        notes = self.credit_note_ids
        if not notes or any(n.state != 'posted' or n.currency_id != self.currency_id or n.company_id != self.company_id
                            or n.move_type != 'out_refund' or n.commercial_partner_id != self.order_id.partner_id.commercial_partner_id for n in notes):
            raise GraphQLError('Matching posted credit notes are required.')
        if not self.currency_id.is_zero(sum(notes.mapped('amount_total')) - self.amount):
            raise GraphQLError('Posted credit notes do not match the Shopify refund total.')
        txns = self.transaction_ids.filtered(lambda t: t.graphql_remote_status == 'SUCCESS' and t.graphql_transaction_kind == 'REFUND')
        if not self.currency_id.is_zero(sum(txns.mapped('amount')) - self.amount):
            raise GraphQLError('Successful refund transactions do not match posted credit notes.')
        issues = []
        for txn in txns:
            try:
                with self.env.cr.savepoint():
                    parent = one(self.env['shopify.order.payment.transactions'].search([
                        ('sale_order_id', '=', self.order_id.id), ('payment_transaction_id', '=', txn.graphql_parent_ref)]), 'refund parent')
                    if not parent or not parent.graphql_payment_id or parent.graphql_transaction_kind not in ('SALE', 'CAPTURE') or parent.graphql_remote_status != 'SUCCESS' or parent.graphql_currency_id != self.currency_id or txn.graphql_currency_id != self.currency_id:
                        raise GraphQLError('Original registered capture/payment is missing or currency differs.')
                    all_refunds = self.env['shopify.order.payment.transactions'].search([
                        ('sale_order_id', '=', self.order_id.id), ('graphql_parent_ref', '=', txn.graphql_parent_ref),
                        ('graphql_transaction_kind', '=', 'REFUND'), ('graphql_remote_status', '=', 'SUCCESS')])
                    if self.currency_id.compare_amounts(sum(all_refunds.mapped('amount')), parent.amount) > 0:
                        raise GraphQLError('Refunds exceed original capture amount.')
                    txn._graphql_post_payment(refund=True)
            except Exception as exc:
                issues.append(str(exc) if isinstance(exc, GraphQLError) else 'Refund payment failed (%s).' % type(exc).__name__)
        return issues

    def action_retry(self):
        """Re-enqueue current Shopify refund data rather than trusting stale snapshots."""
        for rec in self:
            job = self.env['shopify.graphql.inbound.job'].enqueue(rec.instance_id, 'refund', rec.order_id.shopify_order_reference_id)
            if job.state in ('failed', 'review'):
                job.action_retry()
        return True
