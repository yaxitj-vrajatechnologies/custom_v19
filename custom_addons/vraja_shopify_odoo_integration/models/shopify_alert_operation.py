"""Selectable notification operations shared by all store configurations."""
from odoo import fields, models
from ..graphql.alerts import OPERATIONS


class ShopifyAlertOperation(models.Model):
    _name = 'shopify.alert.operation'
    _description = 'Shopify Alert Operation'
    name = fields.Char(required=True, translate=True)
    code = fields.Selection(OPERATIONS, required=True)
    _unique_code = models.Constraint('UNIQUE(code)', 'Alert operation already exists.')
