from odoo import api, fields, models


class StockPackageType(models.Model):
    _inherit = 'stock.package.type'

    package_carrier_type = fields.Selection(selection_add=[('econt', 'Econt Express')],
                                            ondelete={'econt': 'set default'})

    @api.depends('package_carrier_type')
    def _compute_length_uom_name(self):
        """ The size of an Econt package type is entered and sent in centimeters """
        econt_package_types = self.filtered(lambda package_type: package_type.package_carrier_type == 'econt')
        econt_package_types.length_uom_name = 'cm'
        super(StockPackageType, self - econt_package_types)._compute_length_uom_name()
