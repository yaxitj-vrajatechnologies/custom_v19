"""Odoo model: product.category. All connector implementations are maintained here."""
from odoo import models, fields

class ProductCategory(models.Model):
    _inherit = "product.category"
    _description = "Product Category"

    shopify_product_cat = fields.Boolean(string="Shopify Product Category?",
                                         help="if True it means it is a Shopify category", default=False)
