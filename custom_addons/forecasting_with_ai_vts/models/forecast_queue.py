# -*- coding: utf-8 -*-
from odoo import fields, models


class ForecastingAIQueue(models.Model):
    _name = 'forecasting.ai.queue'
    _description = 'Forecasting AI Queue'
    _order = 'id asc'

    name = fields.Char(required=True, default='Forecast Batch')
    card_id = fields.Many2one(
        comodel_name='vraja.ai.card',
        string='Forecast Card',
        required=True,
        ondelete='cascade',
    )
    state = fields.Selection(
        selection=[
            ('draft', 'Draft'),
            ('done', 'Done'),
            ('failed', 'Failed'),
        ],
        default='draft',
        required=True,
        copy=False,
    )
    batch_index = fields.Integer(copy=False)
    product_skus = fields.Char(string='Product SKUs', readonly=True)
    batch_json = fields.Text(string='Batch JSON', readonly=True)
    gpt_result_json = fields.Text(string='GPT Result JSON', readonly=True)
    error_message = fields.Text(readonly=True)
    openai_response_id = fields.Char(readonly=True)
    processed_on = fields.Datetime(readonly=True)
