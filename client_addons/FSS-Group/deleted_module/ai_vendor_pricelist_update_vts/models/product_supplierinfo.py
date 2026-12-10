# -*- coding: utf-8 -*-
from odoo import fields, models


class ProductSupplierinfo(models.Model):
    """Extends the Vendor Pricelist (product.supplierinfo) with the two
    custom fields already used across the database (originally created via
    Odoo Studio). Declaring them here makes them part of this module so
    they are installable/upgradable normally instead of living only as
    Studio customizations.

    NOTE: if these fields already exist in the target database (created by
    Studio) Odoo will simply take ownership of the existing column - no
    data is lost.
    """
    _inherit = 'product.supplierinfo'

    x_studio_cout_transport_achat = fields.Float(
        string='Transport',
        help='Transport cost associated with this vendor price line.',
    )
    x_studio_autre_frais_achats = fields.Float(
        string='Autre frais',
        help='Other/additional purchase fees associated with this vendor price line.',
    )
    x_studio_note_tarif_achat = fields.Char(
        string='Note',
        help='Purchase price note associated with this vendor price line.',
    )
