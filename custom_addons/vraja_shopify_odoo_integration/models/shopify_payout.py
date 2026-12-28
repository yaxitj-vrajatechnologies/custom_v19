"""Shopify payout header and native accounting/reconciliation orchestration."""
from datetime import timedelta
from odoo import api, fields, models, Command
from odoo.exceptions import AccessError, UserError
from ..graphql.client import GraphQLError, legacy_id
from ..graphql.settlements import account_rows, PAYOUT, decimal_amount
from ..graphql.alerts import report


class ShopifyPayout(models.Model):
    _name = 'shopify.payout'
    _description = 'Shopify Payments Payout'
    _rec_name = 'reference'
    _order = 'issued_at desc, id desc'
    _check_company_auto = True

    instance_id = fields.Many2one('shopify.instance.integration', required=True, index=True, ondelete='restrict')
    company_id = fields.Many2one(related='instance_id.company_id', store=True, index=True)
    reference = fields.Char(required=True, index=True)
    external_gid = fields.Char(required=True)
    issued_at = fields.Date()
    remote_status = fields.Char()
    external_trace_id = fields.Char(copy=False, index=True)
    direction = fields.Char()
    source_created_at = fields.Date()
    currency_id = fields.Many2one('res.currency', required=True)
    net_amount = fields.Monetary()
    transaction_ids = fields.One2many('shopify.settlement.transaction', 'payout_id')
    gross_amount = fields.Monetary(compute='_compute_totals', store=True)
    refund_amount = fields.Monetary(compute='_compute_totals', store=True)
    fee_amount = fields.Monetary(compute='_compute_totals', store=True)
    chargeback_amount = fields.Monetary(compute='_compute_totals', store=True)
    settled_net = fields.Monetary(compute='_compute_totals', store=True)
    discrepancy = fields.Monetary(compute='_compute_totals', store=True)
    unmatched_count = fields.Integer(compute='_compute_totals', store=True)
    state = fields.Selection([('draft','Imported'),('review','Review'),('prepared','Prepared'),('posted','Posted'),
                              ('cleared','Clearing reconciled'),('bank','Bank reconciled')], default='draft', index=True)
    error = fields.Text(copy=False)
    synced_at = fields.Datetime()
    approved = fields.Boolean(copy=False, readonly=True)
    historical = fields.Boolean(copy=False, readonly=True)
    source_changed = fields.Boolean(copy=False, readonly=True)
    transfer_move_id = fields.Many2one('account.move', copy=False, readonly=True, check_company=True)
    bank_statement_line_id = fields.Many2one('account.bank.statement.line', copy=False, readonly=True, check_company=True)
    bank_amount = fields.Monetary(copy=False, readonly=True)
    bank_discrepancy = fields.Monetary(compute='_compute_bank')
    _key = models.Constraint('UNIQUE(instance_id,reference)', 'Shopify payout already exists.')

    @api.depends('transaction_ids.gross','transaction_ids.fee','transaction_ids.net','transaction_ids.category',
                 'transaction_ids.state','net_amount')
    def _compute_totals(self):
        """Calculate only allocated non-transfer rows in the payout currency."""
        for rec in self:
            lines = rec.transaction_ids.filtered(lambda x: x.category != 'transfer')
            rec.gross_amount = sum(lines.filtered(lambda x: x.category == 'receipt').mapped('gross'))
            rec.refund_amount = sum(lines.filtered(lambda x: x.category == 'refund').mapped('gross'))
            rec.fee_amount = sum(lines.mapped('fee'))
            rec.chargeback_amount = sum(lines.filtered(lambda x: x.category == 'dispute').mapped('gross'))
            rec.settled_net = sum(lines.mapped('net'))
            rec.discrepancy = rec.net_amount - rec.settled_net
            rec.unmatched_count = len(lines.filtered(lambda x: x.state not in ('matched','posted')))

    @api.depends('net_amount','bank_amount','bank_statement_line_id')
    def _compute_bank(self):
        """Show discrepancy only if real bank evidence was linked."""
        for rec in self:
            rec.bank_discrepancy = rec.net_amount - rec.bank_amount if rec.bank_statement_line_id else 0

    @api.model
    def _import_payouts(self, store, start=False, end=False):
        """Idempotently import payout headers; filter locally for API-version resilience."""
        store._check_settlement_enabled()
        if not store._graphql_lock():
            raise GraphQLError('Store busy.', 'contention')
        records = self.browse()
        search = ' '.join(filter(None, ['issued_at:>='+str(fields.Date.to_date(start)) if start else '',
                                              'issued_at:<='+str(fields.Date.to_date(end)) if end else '']))
        for row in account_rows(store._graphql_client(), 'payouts', PAYOUT, search):
            issued = fields.Date.to_date(row['issuedAt'][:10])
            if (start and issued < fields.Date.to_date(start)) or (end and issued > fields.Date.to_date(end)):
                continue
            ref = legacy_id(row['id'])
            currency = self.env['res.currency'].search([('name','=',row['net']['currencyCode'])], limit=1)
            if not currency:
                raise GraphQLError('Unknown payout currency.')
            rec = self.search([('instance_id','=',store.id),('reference','=',ref)], limit=1)
            vals = {'instance_id':store.id,'reference':ref,'external_gid':row['id'],'issued_at':issued,
                    'remote_status':row['status'],'external_trace_id':row.get('externalTraceId'),'direction':row.get('transactionType'),
                    'source_created_at':(row.get('createdAt') or '')[:10] or False,'currency_id':currency.id,'net_amount':float(decimal_amount(row['net'])),
                    'synced_at':fields.Datetime.now()}
            if rec:
                if rec.transfer_move_id and (rec.currency_id != currency or not currency.is_zero(rec.net_amount - vals['net_amount'])):
                    rec.write({'source_changed':True,'error':'Posted payout source amount changed; review reversal.'})
                else:
                    if not rec.transfer_move_id and (rec.net_amount != vals['net_amount'] or rec.remote_status != row['status']):
                        vals['approved'] = False
                    rec.write(vals)
                if rec.transfer_move_id and row['status'] != 'PAID':
                    rec.write({'source_changed':True,'error':'Posted payout no longer paid; review reversal.'})
            else:
                rec = self.create(vals)
            records |= rec
        return records

    def _check_accounting(self):
        """Require accounting privileges and explicit configuration before posting."""
        self.ensure_one()
        if not self.env.user.has_group('account.group_account_manager') and not self.env.su:
            raise AccessError('Accounting manager rights required.')
        self.instance_id._check_settlement_enabled()
        if not self.instance_id._graphql_lock():
            raise GraphQLError('Store busy.', 'contention')
        if self.company_id not in self.env.companies:
            raise AccessError('Company not allowed.')
        if self.historical or self.source_changed:
            raise GraphQLError('Historical or changed source requires external reconciliation review.')
        if self.currency_id != self.company_id.currency_id:
            raise GraphQLError('Foreign currency settlement accounting requires manual FX reconciliation.')
        self.instance_id._settlement_validate_accounts()

    def action_approve(self):
        """Explicit finance approval without posting."""
        for rec in self:
            rec._check_accounting()
            rec.sudo().approved = True

    def action_historical(self):
        """Mark previously booked payouts to prevent duplicate historical posting."""
        for rec in self:
            rec._check_accounting()
            if rec.transfer_move_id or rec.transaction_ids.mapped('move_id'):
                raise UserError('Already processed payout cannot be marked historical.')
            rec.sudo().historical = True

    def _prepare(self):
        """Validate source totals and exact payment links before posting any journal."""
        self.ensure_one()
        self._check_accounting()
        if self.remote_status != 'PAID' or not self.transaction_ids or any(t.source_changed for t in self.transaction_ids) or not self.currency_id.is_zero(self.discrepancy):
            raise GraphQLError('Payout is not paid or source net does not match allocated settlement lines.')
        for line in self.transaction_ids.filtered(lambda l: l.category != 'transfer'):
            line._match_and_validate()
        self.state = 'prepared'

    def _post(self):
        """Create per-row fee/adjustment entries and one transfer, never a customer receipt."""
        self.ensure_one()
        self._check_accounting()
        if self.state in ('posted','cleared','bank') and not self.transfer_move_id and self.currency_id.is_zero(self.net_amount):
            return
        if self.transfer_move_id:
            if self.transfer_move_id.state != 'posted':
                raise GraphQLError('Existing transfer is not posted; inspect it.')
            return
        if not self.approved or not self.instance_id.settlement_post:
            raise GraphQLError('Approve payout and enable settlement posting.')
        self._prepare()
        store = self.instance_id
        for line in self.transaction_ids.filtered(lambda l: l.category != 'transfer'):
            line._post_adjustment()
        if not self.currency_id.is_zero(self.net_amount):
            self.transfer_move_id = store._settlement_move('Shopify payout ' + self.reference, self.issued_at,
                [(store.settlement_transit_id, self.net_amount), (store.settlement_clearing_id, -self.net_amount)])
        self.state = 'posted'

    def _clear(self):
        """Reconcile precisely linked, open same-company clearing entries only."""
        self.ensure_one()
        self._check_accounting()
        if self.state in ('cleared','bank'):
            return
        if self.state != 'posted' or not self.instance_id.settlement_reconcile:
            raise GraphQLError('Post the payout and enable clearing reconciliation first.')
        store = self.instance_id
        rows = self.transaction_ids.filtered(lambda x: x.category != 'transfer')
        lines = rows.mapped('payment_line_id') | rows.mapped('move_id.line_ids') | self.transfer_move_id.line_ids
        lines = lines.filtered(lambda l: l.account_id == store.settlement_clearing_id)
        if not lines or any(l.company_id != self.company_id or l.currency_id != self.currency_id or l.reconciled or
                            l.move_id.state != 'posted' for l in lines):
            raise GraphQLError('Clearing lines unavailable, already reconciled or inconsistent.')
        if not self.currency_id.is_zero(sum(lines.mapped('amount_residual'))):
            raise GraphQLError('Clearing journal items do not balance; no write-off performed.')
        lines.reconcile()
        if any(not l.reconciled for l in lines):
            raise GraphQLError('Clearing reconciliation not complete.')
        self.state = 'cleared'

    def _match_bank(self):
        """Find a unique payout reference, reconcile only a native transit counterpart."""
        self.ensure_one()
        self._check_accounting()
        if self.state == 'bank':
            return
        store = self.instance_id
        if self.state != 'cleared' or not store.settlement_bank_match or not self.transfer_move_id:
            raise GraphQLError('Clearing reconciliation and bank matching must be enabled.')
        if not store.settlement_bank_journal_id:
            raise GraphQLError('Configure the bank journal.')
        candidates = self.env['account.bank.statement.line'].search([
            ('company_id','=',self.company_id.id),('journal_id','=',store.settlement_bank_journal_id.id),
            ('date','>=',self.issued_at-timedelta(days=store.settlement_bank_days)),
            ('date','<=',self.issued_at+timedelta(days=store.settlement_bank_days)),
            ('payment_ref','in',[r for r in [self.reference,'Shopify payout '+self.reference,self.external_trace_id] if r])])
        if len(candidates) != 1:
            raise GraphQLError('No unique exact bank payout reference; use native bank reconciliation.')
        stmt = candidates
        if self.search_count([('id','!=',self.id),('bank_statement_line_id','=',stmt.id)]):
            raise GraphQLError('Bank statement already linked to another payout.')
        self.write({'bank_statement_line_id':stmt.id,'bank_amount':stmt.amount})
        if not self.currency_id.is_zero(stmt.amount - self.net_amount):
            self.error = 'Bank deposit differs from payout; review discrepancy.'
            return
        transit = store.settlement_transit_id
        transfer = self.transfer_move_id.line_ids.filtered(lambda l:l.account_id == transit)
        counterpart = stmt.move_id.line_ids.filtered(lambda l:l.account_id == transit)
        if len(transfer) != 1 or len(counterpart) != 1 or transfer.currency_id != self.currency_id or counterpart.currency_id != self.currency_id:
            self.error = 'Classify existing bank statement counterpart to configured transit using native bank reconciliation.'
            return
        if transfer.reconciled and counterpart.reconciled and transfer.full_reconcile_id and transfer.full_reconcile_id == counterpart.full_reconcile_id:
            self.write({'state':'bank','error':False})
            return
        if transfer.reconciled or counterpart.reconciled:
            self.error = 'Existing bank reconciliation must be verified manually.'
            return
        if not self.currency_id.is_zero(transfer.amount_residual + counterpart.amount_residual):
            self.error = 'Bank transit amounts do not balance.'
            return
        (transfer | counterpart).reconcile()
        if transfer.reconciled and counterpart.reconciled:
            self.write({'state':'bank','error':False})

    def action_process(self):
        """Queue explicit accounting work through the shared retry-enabled job."""
        return self.env['shopify.settlement.job']._request_payout(self, 'settlement_post')

    def action_clear(self):
        """Queue clearing only, preserving posted entries."""
        return self.env['shopify.settlement.job']._request_payout(self, 'settlement_clear')

    def action_bank(self):
        """Queue existing-bank match only, never create bank evidence."""
        return self.env['shopify.settlement.job']._request_payout(self, 'settlement_bank')
