# -*- coding: utf-8 -*-
from odoo import models, api
from odoo.addons.test_import_export.tests.test_load import message


class ProductProduct(models.Model):
    _inherit = 'product.product'


    @api.model
    def create(self, vals):
        product = super(ProductProduct, self).create(vals)
        products = self.env['product.product'].search([('categ_id', '=', product.categ_id.id),('id', '!=', product.id),('default_code', '!=', False),])

        if products:
            prefix_list = []
            for category in products:
                prefix_list.append(category.default_code)
            max_prefix_list = max(prefix_list)
            prefix = int(max_prefix_list)
            internal_reference = prefix + 1
            product.default_code = str(internal_reference)

        else:
            category = product.categ_id
            internal_reference = False
            counter = "00001"
            if  category.prefix and category.parent_id.prefix and category.parent_id.parent_id.prefix:
                    parent_prefix = category.parent_id.parent_id.prefix
                    sub_prefix1 = category.parent_id.prefix
                    current_prefix = category.prefix
                    internal_reference = parent_prefix + sub_prefix1 + current_prefix + counter

            elif category.prefix and category.parent_id.prefix and category.parent_id.parent_id.id == False:
                    parent_prefix = category.parent_id.prefix
                    sub_prefix1 = "00"
                    current_prefix = category.prefix
                    internal_reference = parent_prefix + current_prefix + sub_prefix1 + counter

            elif category.prefix and category.parent_id.id == False:
                    current_prefix = category.prefix
                    sub_prefix1 = "00"
                    parent_prefix = "00"
                    internal_reference = current_prefix + sub_prefix1 + parent_prefix + counter
            else:
                    message = "Prefix configuration missing for selected category. Please check parent and subcategory prefixes."
                    product.message_post(body=message)


            product.default_code = internal_reference if internal_reference else False

        return product

