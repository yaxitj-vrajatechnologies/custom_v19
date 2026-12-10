# -*- coding: utf-8 -*-
from odoo import models, _
from odoo.exceptions import UserError

class ProductProduct(models.Model):
    _inherit = 'product.product'

    def action_customize_image(self):
        color_attribute_line = self.product_tmpl_id.attribute_line_ids.filtered(
            lambda line: line.attribute_id.name == 'color'
        )

        if color_attribute_line:
            color_value = self.product_template_attribute_value_ids.filtered(
                lambda value: value.attribute_id.name == 'color'
            )

            variants_to_update = self.env['product.product'].search([
                ('product_tmpl_id', '=', self.product_tmpl_id.id),
                ('product_template_attribute_value_ids', 'in', color_value.ids),
                ('id', '!=', self.id),
            ])

            for variant in variants_to_update:
                if self.product_variant_image_ids:
                    for current_image in self.product_variant_image_ids:
                        if not variant.product_variant_image_ids.filtered(lambda img: img.name == current_image.name and img.image_1920 == current_image.image_1920):
                            variant.product_variant_image_ids = [(0, 0, {
                                'name': current_image.name or 'Color Image',
                                'image_1920': current_image.image_1920
                            })]

            return True

        else:
            raise UserError('Product variant does not have a valid color attribute.')




