"""Immutable-source settlement records and idempotent fee/adjustment accounting."""
from odoo import api, fields, models
from ..graphql.client import GraphQLError, legacy_id
from ..graphql.settlements import account_rows, BALANCE, money_triplet, classification


class ShopifySettlementTransaction(models.Model):
    _name = 'shopify.settlement.transaction'
    _description = 'Shopify Settlement Transaction'
    _rec_name = 'reference'
    _check_company_auto = True
    _order = 'transaction_date desc, id desc'

    instance_id = fields.Many2one('shopify.instance.integration', required=True, index=True, ondelete='restrict')
    company_id = fields.Many2one(related='instance_id.company_id', store=True, index=True)
    reference = fields.Char(required=True, index=True)
    external_gid = fields.Char(required=True)
    payout_ref = fields.Char(index=True)
    payout_id = fields.Many2one('shopify.payout', ondelete='restrict', check_company=True, index=True)
    raw_type = fields.Char(required=True)
    source_type = fields.Char()
    source_id = fields.Char(index=True)
    payout_status = fields.Char()
    dispute_id = fields.Many2one('shopify.payment.dispute',ondelete='set null')
    category = fields.Selection([('receipt','Customer receipt'),('refund','Customer refund'),('dispute','Dispute'),
                                 ('adjustment','Adjustment'),('reserve','Reserve'),('transfer','Payout movement'),
                                 ('fee','Processing fee'),('dispute_fee','Dispute fee'),
                                 ('unknown','Unknown')], required=True, index=True)
    transaction_date = fields.Date()
    order_ref = fields.Char(index=True)
    source_transaction_ref = fields.Char(index=True)
    currency_id = fields.Many2one('res.currency', required=True)
    gross = fields.Monetary()
    fee = fields.Monetary()
    net = fields.Monetary()
    state = fields.Selection([('draft','Imported'),('matched','Matched'),('posted','Accounted'),('review','Review')], default='draft')
    error = fields.Char()
    source_changed = fields.Boolean(copy=False)
    payment_transaction_id = fields.Many2one('shopify.order.payment.transactions', ondelete='restrict', copy=False)
    payment_line_id = fields.Many2one('account.move.line', check_company=True, ondelete='restrict', copy=False)
    move_id = fields.Many2one('account.move', check_company=True, ondelete='restrict', copy=False)
    _key = models.Constraint('UNIQUE(instance_id,reference)', 'Settlement source already exists.')
    _payment_line_key = models.Constraint('UNIQUE(payment_line_id)', 'Payment clearing line already allocated to another settlement.')
    _move_key = models.Constraint('UNIQUE(move_id)', 'Settlement journal entry already linked.')

    @api.model
    def _import_rows(self, store, start=False, end=False):
        """Refresh pending and allocated transactions; never rewrite posted monetary history."""
        store._check_settlement_enabled()
        if not store._graphql_lock():
            raise GraphQLError('Store busy.', 'contention')
        records = self.browse()
        for row in account_rows(store._graphql_client(), 'balanceTransactions', BALANCE):
            if row.get('test'):
                continue
            date = fields.Date.to_date(row['transactionDate'][:10])
            payout_ref = legacy_id((row.get('associatedPayout') or {}).get('id'))
            payout = self.env['shopify.payout'].search([('instance_id','=',store.id),('reference','=',payout_ref)],limit=1)
            # Include all rows for any imported payout regardless of individual transaction date.
            if not payout and ((start and date < fields.Date.to_date(start)) or (end and date > fields.Date.to_date(end))):
                continue
            gross, fee, net, code = money_triplet(row)
            currency = self.env['res.currency'].search([('name','=',code)],limit=1)
            if not currency:
                raise GraphQLError('Unknown settlement currency.')
            ref = legacy_id(row['id'])
            rec = self.search([('instance_id','=',store.id),('reference','=',ref)],limit=1)
            category = classification(row['type'])
            vals = {'instance_id':store.id,'reference':ref,'external_gid':row['id'],'payout_ref':payout_ref,
                    'payout_id':payout.id if payout.currency_id == currency else False,'raw_type':row['type'],
                    'category':category,'transaction_date':date,'currency_id':currency.id,
                    'source_type':row.get('sourceType'),'source_id':legacy_id(row.get('sourceId')),
                    'payout_status':(row.get('associatedPayout') or {}).get('status'),
                    'gross':float(gross),'fee':float(fee),'net':float(net),
                    'order_ref':legacy_id((row.get('associatedOrder') or {}).get('id')),
                    'source_transaction_ref':legacy_id(row.get('sourceOrderTransactionId'))}
            if row.get('sourceType') == 'DISPUTE' and vals['source_id']:
                vals['dispute_id'] = self.env['shopify.payment.dispute'].search([('instance_id','=',store.id),('reference','=',vals['source_id'])],limit=1).id
            if category == 'unknown' or (payout and payout.currency_id != currency):
                vals.update(state='review',error='Unknown transaction type or payout currency mismatch.')
            if rec:
                changed = (rec.payout_id != payout or rec.currency_id != currency or rec.raw_type != row['type']
                           or rec.source_transaction_ref != vals['source_transaction_ref']
                           or any(not currency.is_zero(rec[k]-vals[k]) for k in ('gross','fee','net')))
                if changed and (rec.move_id or rec.payment_line_id or rec.payout_id.transfer_move_id):
                    rec.write({'source_changed':True,'state':'review','error':'Previously matched source changed; review.'})
                    rec.payout_id.write({'source_changed':True,'error':'Allocated settlement source changed.'})
                else:
                    if changed and payout.approved:
                        payout.approved = False
                    rec.write(vals)
            else:
                rec = self.create(vals)
                if payout.transfer_move_id or payout.state in ('posted','cleared','bank'):
                    payout.write({'source_changed':True,'error':'New settlement row arrived after posting; review.'})
                elif payout.approved:
                    payout.approved = False
            records |= rec
        return records

    def _match_and_validate(self):
        """Verify signed source arithmetic and a unique existing payment clearing journal item."""
        self.ensure_one()
        store = self.instance_id
        if self.source_changed or self.category == 'unknown' or self.currency_id != self.payout_id.currency_id:
            raise GraphQLError('Unknown, changed or mixed-currency settlement source.')
        if not self.currency_id.is_zero(self.gross - self.fee - self.net):
            raise GraphQLError('Settlement gross minus fee does not equal net.')
        if self.category in ('receipt','refund'):
            if not self.source_transaction_ref or not self.order_ref:
                raise GraphQLError('Exact customer payment and order references required.')
            matches = self.env['shopify.order.payment.transactions'].search([
                ('graphql_instance_id','=',store.id),('payment_transaction_id','=',self.source_transaction_ref),
                ('sale_order_id.shopify_order_reference_id','=',self.order_ref)])
            expected = ('SALE','CAPTURE') if self.category == 'receipt' else ('REFUND',)
            if len(matches) != 1 or matches.graphql_transaction_kind not in expected or matches.graphql_remote_status != 'SUCCESS':
                raise GraphQLError('Exact successful source transaction not uniquely matched.')
            payment = matches.graphql_payment_id
            if not payment or payment.company_id != self.company_id or payment.currency_id != self.currency_id or payment.move_id.state != 'posted' or payment.payment_type != ('inbound' if self.category=='receipt' else 'outbound'):
                raise GraphQLError('Existing posted source payment missing or wrong currency/company.')
            lines = payment.move_id.line_ids.filtered(lambda l:l.account_id == store.settlement_clearing_id)
            if len(lines) != 1 or lines.reconciled or lines.currency_id != self.currency_id or not self.currency_id.is_zero(lines.amount_residual-self.gross):
                raise GraphQLError('Source payment is already settled, partial, split or mismatched; review allocation.')
            if self.search_count([('id','!=',self.id),('payment_line_id','=',lines.id)]):
                raise GraphQLError('Payment already allocated elsewhere.')
            self.write({'payment_transaction_id':matches.id,'payment_line_id':lines.id})
        self.write({'state':'posted' if self.move_id else 'matched','error':False})

    def _post_adjustment(self):
        """Post signed fee and non-customer principal only; preserve existing source payment."""
        self.ensure_one()
        if self.move_id:
            if self.move_id.state != 'posted':
                raise GraphQLError('Existing settlement journal is not posted.')
            return
        self._match_and_validate()
        store = self.instance_id
        pairs = []
        if not self.currency_id.is_zero(self.fee):
            fee_account = store.settlement_dispute_fee_id if self.category == 'dispute_fee' else store.settlement_fee_id
            if not fee_account:
                raise GraphQLError('Configure processing fee expense account.')
            pairs += [(fee_account,self.fee),(store.settlement_clearing_id,-self.fee)]
        if self.category in ('dispute','reserve','adjustment','fee','dispute_fee') and not self.currency_id.is_zero(self.gross):
            account = {'dispute':store.settlement_dispute_id,'reserve':store.settlement_reserve_id,
                       'adjustment':store.settlement_adjustment_id,'fee':store.settlement_fee_id,
                       'dispute_fee':store.settlement_dispute_fee_id}[self.category]
            if not account:
                raise GraphQLError('Configure approved settlement adjustment/dispute/reserve account.')
            pairs += [(account,-self.gross),(store.settlement_clearing_id,self.gross)]
        if pairs:
            self.move_id = store._settlement_move('Shopify settlement '+self.reference,self.transaction_date,pairs)
        self.state = 'posted'
