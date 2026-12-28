"""Append-only audit of retry processing and user requests."""
from odoo import fields, models


class ShopifyRetryAttempt(models.Model):
    _name = 'shopify.retry.attempt'
    _description = 'Shopify Retry Attempt'
    _order = 'id desc'

    retry_id = fields.Many2one('shopify.retry.record', required=True, ondelete='restrict', index=True)
    company_id = fields.Many2one(related='retry_id.company_id', store=True, index=True)
    timestamp = fields.Datetime(default=fields.Datetime.now, required=True)
    user_id = fields.Many2one('res.users', required=True)
    cycle = fields.Integer()
    automatic_count = fields.Integer()
    event = fields.Selection([('original', 'Original failure'), ('automatic', 'Automatic attempt'),
        ('manual', 'Manual request'), ('result', 'Result'), ('reset', 'New cycle'),
        ('cancel', 'Cancel'), ('verify', 'Verification'), ('expire', 'Expired claim')], required=True)
    detail = fields.Char()
