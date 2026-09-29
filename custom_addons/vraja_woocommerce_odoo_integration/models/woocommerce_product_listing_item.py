import logging
from odoo import models, fields
import urllib.parse as urlparse

_logger = logging.getLogger("Woocommerce Product: ")


class WoocommerceProductListingItem(models.Model):
    _name = 'woocommerce.product.listing.item'
    _description = 'Woocommerce Product Listing Line'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'id desc'

    name = fields.Char("Title")
    woocommerce_instance_id = fields.Many2one('woocommerce.instance.integration', string='Instance', ondelete='cascade')
    woocommerce_product_listing_id = fields.Many2one('woocommerce.product.listing', string="Product Listing")
    product_id = fields.Many2one('product.product', string='Product')
    woocommerce_product_variant_id = fields.Char(string='Woocommerce Product ID')
    product_sku = fields.Char(string='SKU')
    currency_id = fields.Many2one('res.currency', string='Currency',
                                  default=lambda self: self.env.company.currency_id)
    stock_type = fields.Selection([("fix", "Fix"), ("percentage", "Percentage")], string="Stock Type")
    exported_in_woocommerce = fields.Boolean(default=False)
