from odoo import models, fields


class IrCron(models.Model):
    _inherit = 'ir.cron'

    woocommerce_instance = fields.Many2one('woocommerce.instance.integration')


class ResCompany(models.Model):
    _inherit = "res.company"

    payment_journal_id = fields.Many2one('account.journal', string='Payment Journal', copy=False,
                                         help='Bank/Cash journal used to register payments')
