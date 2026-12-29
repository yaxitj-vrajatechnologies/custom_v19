from odoo import models, fields


class StockPicking(models.Model):
    _inherit = 'stock.picking'


    correos_package_code = fields.Char(string="Correos Package Code",copy=False)
