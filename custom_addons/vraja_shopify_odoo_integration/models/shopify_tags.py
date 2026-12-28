"""Odoo model: shopify.tags. All connector implementations are maintained here."""
from odoo import models, fields

class ShopifyTag(models.Model):
    _name = "shopify.tags"
    _description = "Shopify Tags"

    name = fields.Char(required=1)
    sequence = fields.Integer(required=1)
