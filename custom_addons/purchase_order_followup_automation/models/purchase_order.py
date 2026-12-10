"""Purchase vendor reminders using Odoo's native mail threading."""

import logging
from datetime import timedelta
from email.utils import parseaddr

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class PurchaseOrder(models.Model):
    _inherit = 'purchase.order'

    followup_status = fields.Selection(
        [
            ('not_required', 'No Follow-Up Required'),
            ('pending', 'Follow-Up Pending'),
            ('sent', 'Follow-Up Email Sent'),
            ('replied', 'Vendor Replied'),
            ('closed', 'Closed'),
        ],
        string='Follow-Up Status',
        default='not_required',
        copy=False,
        tracking=True,
        readonly=True,
        index=True,
    )
    followup_sent_date = fields.Datetime(string='Follow-Up Sent On', copy=False, readonly=True)
    followup_reply_date = fields.Datetime(string='Vendor Replied On', copy=False, readonly=True)
    followup_mail_id = fields.Many2one('mail.mail', string='Follow-Up Email', copy=False, readonly=True)
    followup_enabled = fields.Boolean(string='Automatic Vendor Follow-Up', default=True, copy=False)

    def _followup_is_open(self):
        self.ensure_one()
        # Standard 'purchase' means confirmed; 'done' is closed/locked.
        if self.state != 'purchase':
            return False
        # Ignore fully received POs. Using quantities instead of incoming
        # picking state also handles services without stock pickings.
        lines = self.order_line.filtered(lambda line: not line.display_type)
        return bool(lines) and any(
            line.qty_received < line.product_qty for line in lines
        )

    def _followup_confirmed_at(self):
        self.ensure_one()
        return self.date_approve or self.date_order

    def _followup_mark_closed(self):
        for order in self:
            if order.followup_status != 'closed':
                order.write({'followup_status': 'closed'})

    def _followup_send(self):
        """Send one reminder and set status only after successful dispatch."""
        if not self.env['ir.mail_server'].sudo().search_count([('active', '=', True)]):
            raise UserError(_('Outgoing mail server is not configured. Please configure it in Settings > Technical > Outgoing Mail Servers.'))
        template = self.env.ref('purchase_order_followup_automation.email_template_purchase_vendor_followup')
        for order in self:
            if order.followup_sent_date:
                raise UserError(_('A follow-up was already sent for purchase order %s.') % order.name)
            if not order._followup_is_open():
                raise UserError(_('Purchase order %s is not an open order with outstanding quantities.') % order.name)
            vendor = order.partner_id
            if not vendor.email:
                raise UserError(_('Vendor %s has no email address.') % vendor.display_name)
            # Email template creates a mail.mail associated with purchase.order.
            # Odoo uses Message-Id / References to route replies back to chatter.
            mail_id = template.with_company(order.company_id).send_mail(
                order.id,
                force_send=True,
                raise_exception=True,
                email_values={
                    'email_to': vendor.email,
                    'recipient_ids': [(6, 0, [vendor.id])],
                    # 'auto_delete': False,
                },
            )
            mail = self.env['mail.mail'].browse(mail_id)
            if not mail_id or mail.state != 'sent':
                raise UserError(_('The reminder for %s was not confirmed sent by the mail server.') % order.name)
            order.write({
                'followup_status': 'sent',
                'followup_sent_date': fields.Datetime.now(),
                'followup_mail_id': mail_id,
            })

    def action_send_vendor_followup(self):
        self._followup_send()
        return True

    @api.model
    def _cron_vendor_followups(self):
        """Daily job. Set pending then send once; error on one PO doesn't block others."""
        cutoff = fields.Datetime.now() - timedelta(days=30)
        orders = self.search([
            ('state', '=', 'purchase'),
            ('followup_enabled', '=', True),
            ('followup_sent_date', '=', False),
            ('followup_status', 'in', ['not_required', 'pending']),
            ('date_approve', '<=', cutoff),
        ], order='date_approve asc', limit=500)
        for order in orders:
            if not order._followup_is_open():
                order._followup_mark_closed()
                continue
            if order.followup_status != 'pending':
                order.write({'followup_status': 'pending'})
            if not order.partner_id.email:
                _logger.warning('PO %s: no vendor email; leaving follow-up pending', order.name)
                continue
            try:
                with self.env.cr.savepoint():
                    order._followup_send()
            except Exception:
                _logger.exception('Could not send automatic vendor follow-up for PO %s', order.name)

        # Close tracked orders that have been completed, cancelled, or received.
        tracked = self.search([
            ('followup_status', 'in', ['pending', 'sent', 'replied']),
        ], limit=1000)
        for order in tracked:
            if not order._followup_is_open():
                order._followup_mark_closed()

    def message_update(self, msg_dict, update_vals=None):
        """Called by Odoo incoming-mail gateway on matched existing threads."""
        result = super().message_update(msg_dict, update_vals=update_vals)
        incoming_email = parseaddr(msg_dict.get('from') or '')[1].casefold()
        for order in self:
            if order.followup_status != 'sent' or not order.followup_sent_date:
                continue
            # Only mark actual emails from the PO vendor (or the vendor's
            # commercial partner); never internal chatter or other senders.
            valid_emails = {
                (partner.email or '').strip().casefold()
                for partner in (order.partner_id | order.partner_id.commercial_partner_id)
            }
            valid_emails.discard('')
            if incoming_email and incoming_email in valid_emails:
                order.write({
                    'followup_status': 'replied',
                    'followup_reply_date': fields.Datetime.now(),
                })
        return result
