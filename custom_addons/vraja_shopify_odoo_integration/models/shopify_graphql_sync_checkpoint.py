"""Odoo model: shopify.graphql.sync.checkpoint. All connector implementations are maintained here."""
from ..graphql.operation_constants import OPERATIONS
from odoo import fields, models

class Checkpoint(models.Model):
    _name = 'shopify.graphql.sync.checkpoint'
    _description = 'Shopify GraphQL Inbound Checkpoint'

    instance_id = fields.Many2one('shopify.instance.integration', required=True, ondelete='cascade')
    company_id = fields.Many2one(related='instance_id.company_id', store=True, index=True)
    operation = fields.Selection(OPERATIONS, required=True)
    last_sync = fields.Datetime()
    _unique_op = models.Constraint('UNIQUE(instance_id, operation)', 'Checkpoint already exists.')
