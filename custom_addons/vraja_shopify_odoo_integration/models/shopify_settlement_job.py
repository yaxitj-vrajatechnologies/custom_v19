"""Durable import/accounting jobs sharing the original business retry scheduler."""
from datetime import timedelta
from odoo import api, fields, models
from odoo.exceptions import AccessError
from ..graphql.client import GraphQLError
from ..graphql.retry import managed, outcome
from ..graphql.alerts import OPERATIONS


class ShopifySettlementJob(models.Model):
    _name = 'shopify.settlement.job'
    _description = 'Shopify Settlement and Bundle Job'
    _rec_name = 'reference'

    instance_id = fields.Many2one('shopify.instance.integration',required=True,index=True,ondelete='restrict')
    company_id = fields.Many2one(related='instance_id.company_id',store=True,index=True)
    operation = fields.Selection(OPERATIONS,required=True,index=True)
    reference = fields.Char(required=True,index=True)
    payout_id = fields.Many2one('shopify.payout',ondelete='restrict')
    start_date = fields.Date()
    end_date = fields.Date()
    state = fields.Selection([('draft','Pending'),('completed','Completed'),('failed','Failed')],default='draft',index=True)
    error = fields.Char()
    attempts = fields.Integer()
    requested_by = fields.Many2one('res.users',required=True)

    @api.model
    def _enqueue(self, store, operation, start=False, end=False, payout=False):
        """Queue one outstanding request; authorization is checked before elevation."""
        bundle = operation == 'bundle_import'
        group = 'stock.group_stock_manager' if bundle else 'account.group_account_manager'
        if not self.env.su and not self.env.user.has_group(group):
            raise AccessError('Appropriate accounting or inventory manager rights required.')
        if not store.active or store.company_id not in self.env.companies:
            raise AccessError('Store not allowed.')
        if not bundle:
            store._check_settlement_enabled()
        elif not store.bundle_enabled:
            raise GraphQLError('Enable native bundle processing.')
        if not store._graphql_lock():
            raise GraphQLError('Store busy.', 'contention')
        if payout and payout.instance_id != store:
            raise AccessError('Payout store mismatch.')
        if start and end and fields.Date.to_date(start)>fields.Date.to_date(end):
            raise GraphQLError('Start date exceeds end date.')
        reference = payout.reference if payout else '%s:%s:%s' % (operation,start or 'all',end or 'all')
        model = self.sudo()
        job = model.search([('instance_id','=',store.id),('operation','=',operation),('reference','=',reference),
                            ('state','in',['draft','failed'])],limit=1)
        if not job:
            job = model.create({'instance_id':store.id,'operation':operation,'reference':reference,
                                'payout_id':payout.id if payout else False,'start_date':start,'end_date':end,
                                'requested_by':self.env.uid})
        elif job.state=='failed':
            return self.browse(job.id)
        return self.browse(job.id)

    @api.model
    def _request_payout(self, payouts, operation):
        """Return queued jobs for selected reviewed payouts."""
        jobs = self.browse()
        for payout in payouts:
            payout._check_accounting()
            jobs |= self._enqueue(payout.instance_id,operation,payout=payout)
        return {'type':'ir.actions.act_window','name':'Settlement Jobs','res_model':self._name,
                'view_mode':'list,form','domain':[('id','in',jobs.ids)]}

    def _run(self):
        """Re-enter only the requested stage; posting, clearing and bank are independent."""
        self.ensure_one()
        store = self.instance_id
        if self.operation=='payout_import':
            self.env['shopify.payout']._import_payouts(store,self.start_date,self.end_date)
        elif self.operation=='settlement_import':
            self.env['shopify.settlement.transaction']._import_rows(store,self.start_date,self.end_date)
        elif self.operation=='dispute_import':
            self.env['shopify.payment.dispute']._import_disputes(store)
        elif self.operation=='bundle_import':
            self.env['shopify.bundle']._import_bundles(store)
        elif self.operation=='settlement_post':
            self.payout_id._post()
        elif self.operation=='settlement_clear':
            self.payout_id._clear()
        elif self.operation=='settlement_bank':
            self.payout_id._match_bank()
            if self.payout_id.state != 'bank':
                # Review evidence is persisted; the job is not deemed successful.
                return self.payout_id.error or 'Bank matching incomplete.'
        else:
            raise GraphQLError('Unsupported settlement job operation.')
        return False

    def action_process(self):
        """Only trusted cron or retry context may execute; preserve per-job savepoints."""
        if not self.env.su:
            raise AccessError('Use queued processing.')
        for job in self.filtered(lambda j:j.state=='draft'):
            store = job.instance_id.with_company(job.company_id)
            if not store.active or managed(job) or not store._graphql_lock():
                continue
            failure = False
            job.attempts += 1
            try:
                with self.env.cr.savepoint():
                    message = job.with_company(job.company_id)._run()
                if message:
                    failure = GraphQLError(message)
            except Exception as error:
                failure = error
            message = (str(failure) if isinstance(failure,GraphQLError) else type(failure).__name__) if failure else False
            job.write({'state':'failed' if failure else 'completed','error':message})
            if job.payout_id:
                job.payout_id.error = message
            outcome(store,job.operation,job.reference,job,failure)
        return True

    def action_retry(self):
        """Queue existing failed records, subject to authorized manager rights."""
        for job in self:
            group = 'stock.group_stock_manager' if job.operation=='bundle_import' else 'account.group_account_manager'
            if not self.env.su and not self.env.user.has_group(group):
                raise AccessError('Manager rights required.')
        return self.env['shopify.retry.record']._queue_targets(self.filtered(lambda j:j.state=='failed'))

    @api.model
    def _cron_process(self):
        """Queue configured read-only imports and process a bounded number per store."""
        self = self.sudo().with_context(allowed_company_ids=self.env.user.company_ids.ids)
        now = fields.Datetime.now()
        for store in self.env['shopify.instance.integration'].search([('active','=',True),('company_id','in',self.env.companies.ids)]):
            if not store._graphql_lock():
                continue
            if store.retry_enabled and store.retry_connection_state != 'available':
                continue
            if store.settlement_enabled and store.settlement_start and (not store.settlement_last_queued or
                    store.settlement_last_queued <= now-timedelta(hours=store.settlement_interval_hours)):
                start = store.settlement_start
                # Full configured history avoids skipping late payouts on unverified API filters.
                for op,enabled in [('payout_import',store.settlement_auto_import),
                                   ('settlement_import',store.settlement_auto_balance),('dispute_import',store.settlement_auto_disputes)]:
                    if enabled and not self.search_count([('instance_id','=',store.id),('operation','=',op),('state','in',['draft','failed'])]):
                        self._enqueue(store,op,start,fields.Date.today())
                store.settlement_last_queued = now
            if store.settlement_enabled and store.settlement_auto_accounting:
                payouts = self.env['shopify.payout'].search([('instance_id','=',store.id),('approved','=',True),
                    ('historical','=',False),('source_changed','=',False),('state','in',['draft','prepared','posted','cleared'])],limit=store.retry_batch_size)
                for payout in payouts:
                    operation = ('settlement_post' if store.settlement_post and payout.state in ('draft','prepared') else
                                 'settlement_clear' if store.settlement_reconcile and payout.state == 'posted' else
                                 'settlement_bank' if store.settlement_bank_match and payout.state == 'cleared' else False)
                    if operation:
                        self._enqueue(store,operation,payout=payout)
            jobs = self.search([('instance_id','=',store.id),('state','=','draft')],limit=store.retry_batch_size,order='id')
            jobs.action_process()
