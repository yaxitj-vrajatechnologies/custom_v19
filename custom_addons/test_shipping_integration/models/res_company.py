from odoo import models, fields


class ResCompany(models.Model):
    _inherit = 'res.company'

    use_test_shipping_provider = fields.Boolean(copy=False, string="Are You Use Test Shipping Provider.?",
                                                help="If use Test shipping provider than value set TRUE.",
                                                default=False)
    test_api_url = fields.Char(string="API URL", copy=False)
