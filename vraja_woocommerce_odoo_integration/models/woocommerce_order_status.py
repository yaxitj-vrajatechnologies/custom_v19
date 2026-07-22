from odoo import models, fields


class WooCommerceOrderStatus(models.Model):
    _name = "woocommerce.order.status"
    _description = "WooCommerce Order Status"

    name = fields.Char()
    status = fields.Char()
