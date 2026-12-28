"""Current native bundle component mapping; order-line snapshots remain independent."""
from odoo import fields, models


class ShopifyBundleComponent(models.Model):
    _name = 'shopify.bundle.component'
    _description = 'Shopify Bundle Component'

    bundle_id = fields.Many2one('shopify.bundle',required=True,ondelete='cascade',index=True)
    company_id = fields.Many2one(related='bundle_id.company_id',store=True,index=True)
    variant_ref = fields.Char(required=True)
    product_ref = fields.Char()
    sku = fields.Char()
    quantity = fields.Integer(required=True)
    listing_item_id = fields.Many2one('shopify.product.listing.item',ondelete='restrict')
    product_id = fields.Many2one(related='listing_item_id.product_id',store=True)
    _key = models.Constraint('UNIQUE(bundle_id,variant_ref)', 'Duplicate bundle component.')
    _positive = models.Constraint('CHECK(quantity > 0)', 'Component quantity must be positive.')
