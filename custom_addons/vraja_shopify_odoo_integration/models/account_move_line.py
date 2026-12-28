"""Odoo model: account.move.line. All connector implementations are maintained here."""
from odoo import fields, models

class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    graphql_origin_invoice_line_id = fields.Many2one('account.move.line', copy=False, ondelete='restrict')
    graphql_shipping_credit = fields.Boolean(copy=False, help='Partial or full monetary credit of an original shipping charge.')
