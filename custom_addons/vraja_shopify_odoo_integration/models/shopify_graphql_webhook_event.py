"""Odoo model: shopify.graphql.webhook.event. All connector implementations are maintained here."""
from odoo import fields, models

class Event(models.Model):
    _name = 'shopify.graphql.webhook.event'
    _description = 'Shopify GraphQL Webhook Event'
    _rec_name = 'event_ref'

    instance_id = fields.Many2one('shopify.instance.integration', required=True, index=True, ondelete='restrict')
    company_id = fields.Many2one(related='instance_id.company_id', store=True, index=True)
    event_ref = fields.Char(required=True, index=True)
    topic = fields.Char(required=True)
    remote_ref = fields.Char()
    _unique_event = models.Constraint('UNIQUE(instance_id, event_ref, topic)', 'Event already accepted.')
