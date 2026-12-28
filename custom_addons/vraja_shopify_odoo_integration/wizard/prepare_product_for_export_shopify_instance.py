"""Odoo model: prepare.product.for.export.shopify.instance. All connector implementations are maintained here."""
import logging
from odoo import models, fields, _
from odoo.exceptions import UserError

_logger = logging.getLogger("Shopify")


class PrepareProductForExportOdoo(models.TransientModel):
    """
    Model for adding products into Odoo Shopify.
    """
    _name = "prepare.product.for.export.shopify.instance"
    _description = "Prepare product for export in Shopify Instance"

    shopify_instance_id = fields.Many2one("shopify.instance.integration", string="Shopify Instance")

    def prepare_product_for_export_shopify_instance(self):
        try:
            shopify_instance = self.shopify_instance_id
            failed_product = 0
            log_id = self.env['shopify.log'].generate_shopify_logs('product', 'export', shopify_instance,
                                                                   'Process Started')
            active_template_ids = self._context.get("active_ids", [])
            product_templates_ids = self.env["product.template"].browse(active_template_ids)
            product_templates = product_templates_ids.filtered(lambda template: template.type == "consu")
            if not product_templates:
                raise UserError(_("It seems like selected products are not Storable products."))
            shopify_template_id = False
            product_variants_ids = product_templates.product_variant_ids


            for variant in product_variants_ids:
                if not variant.default_code:
                    failed_product += 1
                    message = "Product {0} have no SKU value".format(variant.name)
                    self.env['shopify.log.line'].generate_shopify_process_line('product', 'export', shopify_instance,
                                                                               message, False, message, log_id, True)
                    continue
                product_template_id = variant.product_tmpl_id
                if product_template_id.attribute_line_ids and len(product_template_id.attribute_line_ids.filtered(
                        lambda x: x.attribute_id.create_variant == "always")) > 3:
                    continue
                shopify_product_listing_obj, shopify_template_id = self.env[
                    "shopify.product.listing"].create_or_update_shopify_listing_from_odoo_product_tmpl(
                    shopify_instance, product_template_id, shopify_template_id)

                self.env["shopify.product.listing.item"].create_or_update_shopify_listing_item_from_odoo_product_variant(variant,
                                                                                                           shopify_template_id,
                                                                                                           shopify_instance,
                                                                                                           shopify_product_listing_obj)
                if product_template_id.image_1920:
                    vals = {
                        'name': shopify_product_listing_obj.name,
                        'sequence': 10,
                        'image': product_template_id.image_1920,
                        'shopify_listing_id': shopify_product_listing_obj.id,
                        'listing_item_ids': [(6, 0, shopify_product_listing_obj.shopify_product_listing_items.ids)],
                    }
                    self.env['shopify.product.image'].create(vals)
            log_id.shopify_operation_message = 'Process Has Been Finished'
            if not log_id.shopify_operation_line_ids:
                log_id.unlink()
            if failed_product > 0:
                return {
                    'effect': {
                        'fadeout': 'slow',
                        'message': "Some products not exported successfully please check log",
                        'img_url': '/web/static/img/smile.svg',
                        'type': 'rainbow_man',
                    }
                }
            return {
                'effect': {
                    'fadeout': 'slow',
                    'message': "Yeah! Shopify products export successfully on instance.!!",
                    'img_url': '/web/static/img/smile.svg',
                    'type': 'rainbow_man',
                }
            }
        except Exception as e:
            _logger.info("Getting an Error : {}".format(e))
