"""Odoo model: account.move. All connector implementations are maintained here."""
from odoo import models, fields

class AccountMove(models.Model):
    _inherit = "account.move"

    instance_id = fields.Many2one("shopify.instance.integration", "Shopify Instance")
    is_shopify_multi_payment = fields.Boolean("Shopify Multi Payments?", default=False, copy=False,
                                              help="This is utilized to determine whether an order involves multiple payment gateways.")


class AccountMoveGraphQLRefund(models.Model):
    _inherit = 'account.move'

    graphql_refund_id = fields.Many2one('shopify.graphql.refund', copy=False, ondelete='restrict')
