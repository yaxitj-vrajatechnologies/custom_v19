from odoo import fields, models


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    correos_dangerous_goods = fields.Boolean(
        string="Correos Dangerous Goods",
        help="Enable it if Correos considers this product dangerous (for example batteries, perfume or aerosols). The "
             "package is then declared as dangerous goods. The Correos API has no field for the UN number or the "
             "class: ask Correos if the product can be shipped before you send it.")
