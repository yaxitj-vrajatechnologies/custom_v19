"""Retry metadata for existing queues; all business execution remains in original processors."""
from datetime import timedelta
import logging
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from ..graphql.alerts import OPERATIONS, safe_message, report
from ..graphql.retry import TARGETS, TEMPORARY, classify, delay_seconds
from ..graphql.client import GraphQLError

_logger = logging.getLogger(__name__)
STATES = [('scheduled', 'Scheduled'), ('waiting', 'Waiting for connectivity'),
          ('verification', 'Verification required'), ('queued', 'Manual retry queued'),
          ('processing', 'Processing'), ('manual', 'Manual action required'),
          ('exhausted', 'Retry limit reached'), ('cancelled', 'Cancelled'),
          ('recovered', 'Recovered')]


class ShopifyRetryRecord(models.Model):
    _name = 'shopify.retry.record'
    _description = 'Shopify Business Retry'
    _rec_name = 'reference'
    _order = 'next_retry, id'

    instance_id = fields.Many2one('shopify.instance.integration', required=True, ondelete='restrict', index=True)
    company_id = fields.Many2one(related='instance_id.company_id', store=True, index=True)
    operation = fields.Selection(OPERATIONS, required=True, index=True)
    reference = fields.Char(required=True)
    target_model = fields.Char(required=True)
    target_id = fields.Integer(required=True, index=True)
    state = fields.Selection(STATES, required=True, default='manual', index=True)
    category = fields.Char()
    error = fields.Text()
    first_failure = fields.Datetime()
    last_attempt = fields.Datetime()
    next_retry = fields.Datetime(index=True)
    recovered_at = fields.Datetime()
    automatic_count = fields.Integer(default=0)
    manual_count = fields.Integer(default=0)
    max_attempts = fields.Integer()
    cycle = fields.Integer(default=1)
    requested_by = fields.Many2one('res.users')
    requested_at = fields.Datetime()
    claim_at = fields.Datetime(index=True)
    verification_required = fields.Boolean()
    verification_status = fields.Char()
    resume_step = fields.Char()
    log_id = fields.Many2one('shopify.log', ondelete='set null')
    attempt_ids = fields.One2many('shopify.retry.attempt', 'retry_id')
    _unique_target = models.Constraint('UNIQUE(instance_id, target_model, target_id, operation)', 'Retry target already tracked.')

    def _history(self, event, detail='', user=False):
        """Append an immutable audit entry without exposing raw API data."""
        self.ensure_one()
        self.env['shopify.retry.attempt'].sudo().create({'retry_id': self.id, 'event': event,
            'detail': safe_message(detail, self.instance_id) if detail else False, 'user_id': user or self.env.uid,
            'cycle': self.cycle, 'automatic_count': self.automatic_count})

    def _target(self):
        """Resolve only whitelisted existing business models and validate ownership."""
        self.ensure_one()
        if self.target_model not in TARGETS:
            raise UserError('Unsupported retry target.')
        target = self.env[self.target_model].browse(self.target_id).exists()
        if not target or target.instance_id != self.instance_id:
            raise UserError('Retry target is missing or its Shopify instance changed.')
        return target

    @api.model
    def _capture(self, instance, operation, reference, target, error, log=False, outbound=False):
        """Capture new failures or recover the same target; no historical scan is performed."""
        if target._name not in TARGETS or target.instance_id != instance or instance.company_id not in self.env.companies:
            return self.browse()
        model = self.sudo()
        rec = model.search([('instance_id', '=', instance.id), ('target_model', '=', target._name),
                            ('target_id', '=', target.id), ('operation', '=', operation)], limit=1)
        now = fields.Datetime.now()
        if not error:
            if rec and rec.state != 'recovered':
                rec.write({'state': 'recovered', 'next_retry': False, 'claim_at': False, 'recovered_at': now,
                           'error': False, 'verification_required': False})
                rec._history('result', 'Recovered')
            return rec
        category = classify(error, outbound)
        new = not rec or rec.state == 'recovered'
        vals = {'category': category, 'error': safe_message(str(error) if isinstance(error, (GraphQLError, str)) else type(error).__name__, instance), 'last_attempt': now,
                'log_id': log.id if log else (rec.log_id.id if rec else False), 'claim_at': False,
                'resume_step': operation}
        if new:
            vals.update(first_failure=now, automatic_count=0, manual_count=0, cycle=rec.cycle+1 if rec else 1,
                        max_attempts=instance.retry_max_attempts, recovered_at=False, verification_required=False)
        if rec:
            rec.write(vals)
        else:
            rec = model.create(dict(vals, instance_id=instance.id, operation=operation, reference=reference,
                                    target_model=target._name, target_id=target.id))
        rec._history('original' if new else 'result', rec.error)
        rec._schedule(category, getattr(error, 'retry_after', 0), uncertain=outbound and category == 'uncertain')
        # A previously sent mutation may need verification AND an authorization/throttle pause.
        transport_category = classify(error)
        if category == 'uncertain' and transport_category in ('authorization', 'connectivity', 'throttle'):
            rec._schedule(transport_category, getattr(error, 'retry_after', 0), uncertain=True)
        return rec

    def _schedule(self, category, minimum=0, uncertain=False):
        """Calculate the next due time; preserve budgets and gate uncertain mutations."""
        self.ensure_one()
        instance = self.instance_id
        now = fields.Datetime.now()
        selected = not instance.retry_operation_ids or self.operation in instance.retry_operation_ids.mapped('code')
        max_attempts = min(self.max_attempts, instance.retry_max_attempts)
        verify = self.verification_required or uncertain or category == 'uncertain'
        vals = {'verification_required': verify, 'next_retry': False}
        if category in ('connectivity', 'throttle', 'authorization') and instance.retry_enabled:
            status = {'connectivity': 'unavailable', 'throttle': 'throttled', 'authorization': 'authorization'}[category]
            due = now + timedelta(seconds=max(instance.retry_health_minutes*60, minimum or 0))
            if instance.retry_connection_state != status or not instance.retry_health_at or minimum:
                instance.write({'retry_connection_state': status,
                                'retry_health_at': max(due, instance.retry_health_at or due)})
        if instance.retry_enabled and selected and (category in TEMPORARY or verify):
            if self.automatic_count >= max_attempts:
                vals['state'] = 'exhausted'
            else:
                delay = delay_seconds(self.automatic_count+1, instance.retry_initial_minutes, instance.retry_max_minutes,
                                      instance.retry_multiplier, instance.retry_strategy, instance.retry_jitter, minimum)
                vals.update(state='verification' if verify else 'waiting' if category in ('connectivity','throttle') else 'scheduled',
                            next_retry=now+timedelta(seconds=delay))
        else:
            vals['state'] = 'verification' if verify else 'manual'
        self.write(vals)

    @api.model
    def _probe(self, instance, manual=False):
        """Refresh connection status with one read-only probe, never consume a business attempt."""
        if not instance.active or instance.company_id not in self.env.companies or not instance._graphql_lock():
            return False
        if not manual and (not instance.retry_auto_recovery or instance.retry_connection_state == 'authorization'):
            return False
        now = fields.Datetime.now()
        if instance.retry_health_at and instance.retry_health_at > now and instance.retry_connection_state == 'throttled':
            return False
        try:
            with self.env.cr.savepoint():
                instance.with_context(shopify_retry_probe=True)._graphql_client().execute('query { shop { id } }')
        except Exception as error:
            kind = classify(error)
            instance.write({'retry_connection_state': 'authorization' if kind == 'authorization' else 'throttled' if kind == 'throttle' else 'unavailable',
                'retry_health_at': now + timedelta(seconds=max(instance.retry_health_minutes*60, getattr(error,'retry_after',0)))})
            report(instance, 'authorization', 'connectivity recovery', str(error), final=kind == 'authorization')
            return False
        instance.write({'retry_connection_state': 'available', 'retry_health_at': False})
        report(instance, 'authorization', 'connectivity recovery')
        return True

    def _check_operator(self):
        """Verify record and original target access before elevating metadata-only writes."""
        self.ensure_one()
        self.check_access('read')
        target = self._target()
        target.check_access('read' if self.target_model == 'shopify.settlement.job' else 'write')
        if self.target_model == 'shopify.settlement.job':
            group = 'stock.group_stock_manager' if target.operation == 'bundle_import' else 'account.group_account_manager'
            if not self.env.su and not self.env.user.has_group(group):
                raise AccessError('Appropriate manager rights required.')
        if self.company_id not in self.env.companies or not self.instance_id.active:
            raise AccessError('Store is inactive or outside your allowed companies.')
        return target

    def action_queue(self):
        """Queue selected failed targets independently, without performing UI-bound API calls."""
        counts = {'queued': 0, 'skipped': 0, 'blocked': 0}
        for rec in self:
            try:
                target = rec._check_operator()
                if not rec.instance_id._graphql_lock():
                    counts['blocked'] += 1
                    continue
                rec.invalidate_recordset()
                if rec.state in ('processing','recovered','queued') or ('state' in target._fields and target.state in ('completed','applied','unchanged')):
                    counts['skipped'] += 1
                    continue
                rec.sudo().write({'state': 'queued', 'next_retry': fields.Datetime.now(),
                                  'requested_by': self.env.uid, 'requested_at': fields.Datetime.now()})
                rec.sudo()._history('manual', 'Manual retry requested', self.env.uid)
                counts['queued'] += 1
            except (AccessError, UserError):
                counts['blocked'] += 1
        return {'type': 'ir.actions.client', 'tag': 'display_notification', 'params': {
            'title': 'Shopify retry', 'message': 'Queued: %(queued)s; skipped: %(skipped)s; blocked: %(blocked)s' % counts, 'sticky': False}}

    def action_cancel(self):
        """Cancel pending retries without deleting the original business or history."""
        for rec in self:
            rec._check_operator()
            if rec.instance_id._graphql_lock() and rec.state not in ('processing','recovered'):
                rec.sudo().write({'state':'cancelled','next_retry':False})
                rec.sudo()._history('cancel','Cancelled by user', self.env.uid)
        return True

    def action_new_cycle(self):
        """Only administrators may start a new budget; verification requirement survives."""
        if not self.env.user.has_group('base.group_system'):
            raise AccessError('Only an administrator can reset retry budgets.')
        for rec in self:
            rec._check_operator()
            if rec.instance_id._graphql_lock() and rec.state in ('exhausted','manual','cancelled','verification'):
                rec.sudo().write({'cycle':rec.cycle+1,'automatic_count':0,'manual_count':0,
                    'max_attempts':rec.instance_id.retry_max_attempts,'state':'manual','next_retry':False})
                rec.sudo()._history('reset','New retry cycle', self.env.uid)
        return self.action_queue()

    def action_resume_verified_product(self):
        """Allow an administrator to resume an existing, remotely verified product only."""
        self.ensure_one()
        if not self.env.user.has_group('base.group_system'):
            raise AccessError('Administrator approval is required.')
        target = self._check_operator()
        if not self.instance_id._graphql_lock():
            raise UserError('Store busy; try again later.')
        self.invalidate_recordset()
        if (self.state != 'manual' or not self.verification_required
                or self.target_model != 'shopify.graphql.outbound.job' or not target.listing_id
                or not target.listing_id.shopify_product_id
                or not (self.verification_status or '').startswith('Product identity repaired')):
            raise UserError('Verify and repair the remote product identity before resuming.')
        self.sudo().write({'verification_required': False, 'verification_status': 'Product resume approved after verification'})
        self.sudo()._history('verify', 'Administrator approved existing product resume', self.env.uid)
        return self.action_queue()

    def _execute(self):
        """Re-enter only the selected original record under the instance lock."""
        self.ensure_one()
        target = self._target().with_context(shopify_retry_id=self.id)
        kind = TARGETS[target._name][1]
        if ('state' in target._fields and target.state in ('completed', 'applied', 'unchanged')) or (kind == 'workflow' and target.graphql_workflow_complete):
            self._capture(self.instance_id, self.operation, self.reference, target, False)
            report(self.instance_id, self.operation, self.reference)
            return
        if self.verification_required and kind == 'outbound':
            result = target._retry_verify()
            self.verification_status = result
            self._history('verify', result)
            if result == 'verified complete':
                target.write({'state':'completed','error':False})
                self._capture(self.instance_id,self.operation,self.reference,target,False,target.log_id)
                report(self.instance_id,self.operation,self.reference)
                return
            self.write({'state':'manual','claim_at':False,'next_retry':False,'error':result})
            report(self.instance_id,self.operation,self.reference,result,self.log_id,final=True)
            return
        if kind in ('product','customer','order'):
            from ..graphql.queue_helpers import _process, CONFIG
            parent = target[CONFIG[kind][4]]
            _process(parent.with_context(from_cron=False,shopify_retry_id=self.id,shopify_retry_target=target.id),kind)
        elif kind == 'inventory':
            target.shopify_inventory_queue_id.with_context(from_cron=False,shopify_retry_id=self.id,
                shopify_retry_target=target.id).export_inventory_from_odoo_to_shopify()
        elif kind in ('inbound','outbound','settlement'):
            if target.state in ('failed','review','draft'):
                target.write({'state':'draft'})
                target.with_context(shopify_retry_dispatch=True).action_process()
        elif kind == 'adjustment':
            if target.state == 'review':
                target.state = 'draft'
            target.action_apply()
        elif kind == 'workflow':
            target.action_graphql_resume_workflow()
        if self.state == 'processing':
            raise GraphQLError('Original processor did not confirm the retry outcome; inspect target.')

    @api.model
    def _cron_retry(self):
        """Commit a claim before side effects; recover expired claims without blind replay."""
        self = self.sudo().with_context(allowed_company_ids=self.env.user.company_ids.ids)
        cron = self.env['ir.cron']
        now = fields.Datetime.now()
        for instance in self.env['shopify.instance.integration'].search([('active','=',True)]):
            try:
                with self.env.cr.savepoint():
                    if not instance._graphql_lock():
                        continue
                    expired = self.search([('instance_id','=',instance.id),('state','=','processing'),
                        ('claim_at','<=',now-timedelta(minutes=instance.retry_timeout_minutes))],limit=instance.retry_batch_size)
                    for rec in expired:
                        outbound = rec.target_model == 'shopify.graphql.outbound.job'
                        rec.write({'claim_at':False,'verification_required':rec.verification_required or outbound,
                            'state':'verification' if outbound else 'scheduled','next_retry':now,
                            'error':'Previous processing claim expired; inspect actual business state.'})
                        rec._history('expire',rec.error)
                    if instance.retry_enabled and instance.retry_connection_state != 'available':
                        if not instance.retry_health_at or instance.retry_health_at <= now:
                            self._probe(instance)
                    domain = [('instance_id','=',instance.id),('next_retry','<=',now),
                              ('state','in',['scheduled','waiting','verification','queued'])]
                    if not instance.retry_enabled:
                        domain.append(('state','=','queued'))
                    elif instance.retry_operation_ids:
                        domain += ['|',('state','=','queued'),('operation','in',instance.retry_operation_ids.mapped('code'))]
                    ids = self.search(domain,limit=instance.retry_batch_size,order='next_retry,id').ids
                for rec in self.browse(ids):
                    if not instance._graphql_lock():
                        break
                    rec.invalidate_recordset()
                    instance.invalidate_recordset()
                    manual = rec.state == 'queued'
                    if rec.state not in ('scheduled','waiting','verification','queued') or not rec.next_retry or rec.next_retry > fields.Datetime.now():
                        continue
                    if (not manual and not instance.retry_enabled) or (instance.retry_enabled and instance.retry_connection_state != 'available'):
                        continue
                    if not manual and rec.automatic_count >= min(rec.max_attempts,instance.retry_max_attempts):
                        rec.write({'state':'exhausted','next_retry':False})
                        if instance.retry_alert_exhaustion:
                            report(instance,rec.operation,rec.reference,rec.error,rec.log_id,final=True)
                        continue
                    rec.write({'state':'processing','claim_at':fields.Datetime.now(),'last_attempt':fields.Datetime.now(),
                               'manual_count':rec.manual_count+int(manual),
                               'automatic_count':rec.automatic_count+int(not manual)})
                    rec._history('manual' if manual else 'automatic','Attempt started',rec.requested_by.id if manual else False)
                    # Only cron owns this commit; reusable business methods never commit.
                    cron._commit_progress(0)
                    if not instance._graphql_lock():
                        continue
                    try:
                        with self.env.cr.savepoint():
                            rec.invalidate_recordset()
                            if rec.state == 'processing':
                                rec._execute()
                    except Exception as exc:
                        rec.write({'error':safe_message(str(exc) if isinstance(exc,GraphQLError) else type(exc).__name__,instance),
                                   'claim_at':False,'category':classify(exc)})
                        if rec.verification_required and classify(exc) == 'manual':
                            rec.write({'state':'manual','next_retry':False})
                        else:
                            rec._schedule(classify(exc),getattr(exc,'retry_after',0), uncertain=rec.target_model == 'shopify.graphql.outbound.job')
                        rec._history('result',rec.error)
                        report(instance,rec.operation,rec.reference,rec.error,rec.log_id,final=rec.state in ('manual','exhausted'))
                    if not cron._commit_progress(1):
                        return
            except Exception:
                _logger.exception('Shopify retry batch failed for store %s',instance.id)


    @api.model
    def _queue_targets(self, targets):
        """Create metadata only upon explicit selection of historical failures, then queue."""
        records = self.browse()
        for target in targets:
            target.check_access('read' if target._name == 'shopify.settlement.job' else 'write')
            if target._name == 'shopify.settlement.job':
                group = 'stock.group_stock_manager' if target.operation == 'bundle_import' else 'account.group_account_manager'
                if not self.env.su and not self.env.user.has_group(group):
                    raise AccessError('Appropriate manager rights required.')
            store = target.instance_id
            if not store or not store.active or store.company_id not in self.env.companies or not store._graphql_lock():
                continue
            default, kind = TARGETS[target._name]
            if kind == 'workflow':
                if not target.graphql_review_required:
                    continue
            elif target.state not in ('failed', 'review', 'partially_completed'):
                continue
            if kind == 'settlement':
                operation, reference = target.operation, target.reference
            elif kind == 'inbound':
                operation, reference = target.operation, target.order_ref
            elif kind == 'outbound':
                operation = ('product_export' if target.operation == 'product' else 'product_update') if target.listing_id else target.operation
                reference = str(target.listing_id.id or target.picking_id.id or target.id)
            elif kind == 'order':
                operation = 'shipped_import' if target.shopify_order_queue_id.order_queue_type == 'shipped' else default
                reference = target.order_data_id
            elif kind == 'product':
                operation, reference = default, target.product_data_id
            elif kind == 'customer':
                operation, reference = default, target.customer_id
            elif kind == 'inventory':
                operation, reference = default, '%s:%s' % (target.shopify_inventory_queue_id.shopify_location_id.id,target.product_id.id)
            elif kind == 'adjustment':
                operation, reference = default, '%s:%s' % (target.mapping_id.id,target.inventory_ref)
            else:
                operation, reference = default, target.shopify_order_reference_id
            rec = self.search([('instance_id','=',store.id),('target_model','=',target._name),('target_id','=',target.id),('operation','=',operation)],limit=1)
            if not rec:
                rec = self._capture(store,operation,str(reference),target,GraphQLError('Historical failure selected for review.'),outbound=kind=='outbound')
            records |= self.browse(rec.id)
        return records.action_queue()
