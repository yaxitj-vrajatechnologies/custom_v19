"""Instance-scoped, durable notification history and delivery queue."""
from markupsafe import Markup, escape
from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import email_split
from ..graphql.alerts import OPERATIONS, category, safe_message


class ShopifyFailureAlert(models.Model):
    _name = 'shopify.failure.alert'
    _description = 'Shopify Failure Alert'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _rec_name = 'reference'
    _order = 'last_failure desc, id desc'

    instance_id = fields.Many2one('shopify.instance.integration', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='instance_id.company_id', store=True, index=True)
    operation = fields.Selection(OPERATIONS, required=True)
    reference = fields.Char(required=True)
    error_category = fields.Char()
    error = fields.Text()
    log_id = fields.Many2one('shopify.log', ondelete='set null')
    first_failure = fields.Datetime()
    last_failure = fields.Datetime()
    attempts = fields.Integer(default=0)
    resolved = fields.Boolean(default=False, index=True)
    eligible = fields.Boolean()
    last_notification = fields.Datetime()
    delivery_state = fields.Selection([('pending', 'Pending'), ('queued', 'Email queued'), ('sent', 'Delivered'),
                                       ('failed', 'Delivery failed'), ('skipped', 'Not required')], default='pending')
    mail_id = fields.Many2one('mail.mail', readonly=True, ondelete='set null')
    internal_sent = fields.Boolean()
    activity_sent = fields.Boolean()
    email_sent = fields.Boolean()
    recovery = fields.Boolean()
    delivery_error = fields.Char()
    summary = fields.Text()
    _key = models.Constraint('UNIQUE(instance_id, operation, reference)', 'An alert already exists for this operation and reference.')

    @api.model
    def _record_result(self, instance, operation, reference, error, log, final):
        """Upsert a stable failure identity and apply retry policy; resolve on real success."""
        if not instance._graphql_lock():
            return
        operation = operation if operation in dict(OPERATIONS) else 'other'
        alert = self.search([('instance_id', '=', instance.id), ('operation', '=', operation),
                             ('reference', '=', reference)], limit=1)
        if not error:
            if alert and not alert.resolved:
                alert.activity_ids.unlink()
                notify = instance.graphql_alert_recovery and bool(alert.last_notification or alert.mail_id)
                alert.write({'resolved': True, 'recovery': notify, 'eligible': notify,
                             'delivery_state': 'pending' if notify else 'skipped',
                             'mail_id': False, 'email_sent': False, 'internal_sent': False, 'activity_sent': True})
            return
        if instance.graphql_alert_operation_ids and operation not in instance.graphql_alert_operation_ids.mapped('code'):
            return
        if not log:
            log = alert.log_id if alert else False
            if not log:
                log = self.env['shopify.log'].with_context(company_id=instance.company_id.id).generate_shopify_logs(
                    'order', 'update', instance, 'Shopify alert: ' + operation)
            self.env['shopify.log.line'].create({'shopify_operation_id': log.id, 'instance_id': instance.id,
                'shopify_operation_name': 'order', 'shopify_operation_type': 'update',
                'shopify_operation_message': safe_message(error, instance), 'fault_operation': True})
        now = fields.Datetime.now()
        fresh = not alert or alert.resolved
        attempts = 1 if fresh else alert.attempts + 1
        frequency = instance.graphql_alert_frequency
        eligible = attempts >= max(1, instance.graphql_alert_attempts) and (frequency != 'final' or final)
        values = {'error': safe_message(error, instance), 'error_category': category(error),
                  'last_failure': now, 'attempts': attempts, 'eligible': eligible, 'resolved': False,
                  'log_id': log.id if log else (alert.log_id.id if alert else False)}
        if fresh:
            values.update(first_failure=now, last_notification=False, recovery=False, delivery_state='pending',
                          mail_id=False, email_sent=False, internal_sent=False, activity_sent=False,
                          delivery_error=False)
        if alert:
            alert.write(values)
        else:
            self.create(dict(values, instance_id=instance.id, operation=operation, reference=reference))

    def _deliver(self, batch):
        """Send one template email and inbox message for a batch; preserve separate activities."""
        self.ensure_one()
        instance = self.instance_id
        users = instance.graphql_alert_user_ids.filtered(lambda u: u.active and not u.share and instance.company_id in u.company_ids)
        self.summary = '\n'.join('%s | %s | %s | Attempts: %s | Log: %s | %s' % (
            dict(OPERATIONS).get(a.operation), a.reference, a.error_category, a.attempts, a.log_id.name or '-',
            'Resolved' if a.recovery else a.error) for a in batch)
        retry_model = self.env['shopify.retry.record']
        details = []
        for alert in batch:
            retry = retry_model.search([('instance_id', '=', instance.id), ('operation', '=', alert.operation),
                                        ('reference', '=', alert.reference)], order='id desc', limit=1)
            if retry:
                details.append('%s | Retry: %s | Automatic: %s/%s | Next: %s' % (
                    alert.reference, retry.state, retry.automatic_count, retry.max_attempts, retry.next_retry or '-'))
        if details:
            self.summary += '\n' + '\n'.join(details)
        if instance.graphql_alert_activity and not self.recovery:
            for alert in batch.filtered(lambda a: not a.activity_sent):
                for user in users:
                    alert.activity_schedule('mail.mail_activity_data_todo', user_id=user.id, summary='Review Shopify failure')
                alert.activity_sent = True
        if instance.graphql_alert_odoo and batch.filtered(lambda a: not a.internal_sent):
            if users:
                self.message_notify(partner_ids=users.partner_id.ids, subject='Shopify integration: ' + instance.name,
                                    body=Markup('<pre>%s</pre>') % escape(self.summary))
            batch.write({'internal_sent': True})
        if instance.graphql_alert_email and batch.filtered(lambda a: not a.email_sent):
            recipients = email_split(instance.graphql_alert_recipients or '') or users.partner_id.mapped('email')
            recipients = list(dict.fromkeys(filter(None, recipients)))
            if not recipients:
                raise UserError('Configure alert email recipients.')
            template = instance.graphql_alert_template_id or self.env.ref('vraja_shopify_odoo_integration.mail_template_shopify_failure')
            if template.model != self._name:
                raise UserError('Alert email template must use Shopify Failure Alert.')
            mail_id = template.send_mail(self.id, force_send=False, email_values={'email_to': ','.join(recipients),
                                         'recipient_ids': [(5, 0, 0)], 'auto_delete': False})
            batch.write({'mail_id': mail_id, 'email_sent': True, 'delivery_state': 'queued'})
        else:
            batch.write({'delivery_state': 'sent'})
        batch.write({'last_notification': fields.Datetime.now(), 'delivery_error': False})

    @api.model
    def _cron_deliver(self):
        """Deliver queued alerts outside sync transactions; inspect mail delivery and isolate failures."""
        for instance in self.env['shopify.instance.integration'].search([('graphql_alert_enabled', '=', True)]):
            if not instance._graphql_lock():
                continue
            model = self.with_company(instance.company_id)
            for alert in model.search([('instance_id', '=', instance.id), ('delivery_state', '=', 'queued')]):
                if alert.mail_id.state == 'sent':
                    alert.delivery_state = 'sent'
                elif not alert.mail_id or alert.mail_id.state in ('exception', 'cancel'):
                    alert.write({'delivery_state': 'failed', 'delivery_error': 'Email delivery failed; use Retry Delivery.'})
            pending = model.search([('instance_id', '=', instance.id), ('eligible', '=', True),
                                    ('delivery_state', '=', 'pending')], limit=100)
            batches = [pending.filtered(lambda a: a.recovery == recovery) for recovery in (False, True)] if instance.graphql_alert_frequency == 'summary' else list(pending)
            for batch in filter(bool, batches):
                try:
                    with self.env.cr.savepoint():
                        batch[:1]._deliver(batch)
                except Exception as exc:
                    batch.write({'delivery_state': 'failed', 'delivery_error': 'Notification failed (%s).' % type(exc).__name__})

    def action_retry_delivery(self):
        """Requeue the original failed email, or retry notification preparation without replaying sync."""
        for alert in self.filtered(lambda a: a.delivery_state == 'failed'):
            if alert.mail_id and alert.mail_id.state == 'sent':
                alert.delivery_state = 'sent'
            elif alert.mail_id:
                if not self.env.user.has_group('base.group_system') and self.env.user not in alert.instance_id.graphql_alert_user_ids:
                    raise UserError('Only a responsible user or administrator may retry email delivery.')
                alert.mail_id.sudo().write({'state': 'outgoing'})
                self.search([('mail_id', '=', alert.mail_id.id)]).write({'delivery_state': 'queued', 'delivery_error': False})
            else:
                alert.write({'delivery_state': 'pending', 'delivery_error': False})
        return True
