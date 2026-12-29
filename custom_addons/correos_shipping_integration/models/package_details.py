from odoo import models, fields


class PackageDetails(models.Model):
    _inherit = 'stock.package.type'

    package_carrier_type = fields.Selection(selection_add=[("correos_provider", "Correos")],
                                            ondelete={'correos_provider': 'set default'})
