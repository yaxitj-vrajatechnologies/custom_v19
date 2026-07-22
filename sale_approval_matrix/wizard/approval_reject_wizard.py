# -*- coding: utf-8 -*-
from odoo import fields, models, _, tools


class ApprovalMatrixRejectWizard(models.TransientModel):
    _name = 'approval.matrix.reject.wizard'
    _description = 'Reject Quotation - Reason'

    sale_order_id = fields.Many2one('sale.order', required=True, readonly=True)
    reason = fields.Text(required=True, string='Rejection Reason')

    def action_confirm_reject(self):
        self.ensure_one()
        order = self.sale_order_id
        order.write({
            'approval_state': 'rejected',
            'approval_manager_id': self.env.user.id,
            'approval_date': fields.Datetime.now(),
            'approval_reject_reason': self.reason,
        })
        order._close_approval_activities()
        order.message_post(body=tools.html_sanitize(_(
            "Quotation rejected by %(user)s.<br/>Reason: %(reason)s"
        )) % {'user': self.env.user.name, 'reason': self.reason})
        return {'type': 'ir.actions.act_window_close'}
