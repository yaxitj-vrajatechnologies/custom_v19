"""Odoo model: shopify.customer.mapping. All connector implementations are maintained here."""
from odoo import fields, models

class CustomerMapping(models.Model):
    _name = 'shopify.customer.mapping'
    _description = 'Shopify Customer Store Mapping'

    instance_id = fields.Many2one('shopify.instance.integration', required=True, ondelete='cascade', index=True)
    customer_ref = fields.Char(required=True, index=True, help='Legacy numeric or opaque Shopify customer ID.')
    partner_id = fields.Many2one('res.partner', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='instance_id.company_id', store=True)
    _unique_ref = models.Constraint('UNIQUE(instance_id, customer_ref)', 'Customer reference must be unique per store.')
