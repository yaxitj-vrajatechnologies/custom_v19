from ..graphql.normalization import plain_description
"""Odoo model: shopify.product.listing. All connector implementations are maintained here."""
import base64
import pytz
import logging
import requests
import html2text
import hashlib
from dateutil import parser
from datetime import datetime
from odoo import models, fields, api, _, Command
from odoo.exceptions import AccessError
from .. import shopify
from odoo.addons.vraja_shopify_odoo_integration.shopify.pyactiveresource.connection import ResourceNotFound
from ..graphql.model_helpers import one, company_domain, download_image
from ..graphql.client import GraphQLError, legacy_id, gid
from odoo.tools import html_escape
from ..graphql import imports, outbound

_logger = logging.getLogger("Shopify Product: ")

utc = pytz.utc


class ShopifyProductListing(models.Model):
    _name = 'shopify.product.listing'
    _description = 'Shopify Product Listing'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'id desc'

    def compute_count_of_variants(self):
        """
        This method is used to count total variants in product listing module.
        """
        for rec in self:
            rec.total_variants_in_shopify = len(rec.shopify_product_listing_items)

    name = fields.Char(string='Name')
    shopify_instance_id = fields.Many2one('shopify.instance.integration', string='Instance')
    product_tmpl_id = fields.Many2one('product.template', string="Product Template")
    product_catg_id = fields.Many2one('product.category', string="Product Category")
    shopify_product_id = fields.Char(string="Shopify Product ID")
    description = fields.Text(string="Description")
    last_sync_date = fields.Datetime(string="Last Synced", copy=False)
    shopify_product_listing_items = fields.One2many('shopify.product.listing.item',
                                                    'shopify_product_listing_id',
                                                    string='Product Listing Items')
    product_data_queue_id = fields.Many2one('product.data.queue', string='Product Queue')
    tag_ids = fields.Many2many("shopify.tags", "shopify_tags_rel", "product_tmpl_id",
                               "tag_id", "Shopify Tags")
    website_published = fields.Selection([('unpublished', 'Unpublished'), ('published_web', 'Published in Web Only'),
                                          ('published_global', 'Published in Web and POS')],
                                         default='unpublished', copy=False, string="Published ?")
    exported_in_shopify = fields.Boolean(default=False)
    total_variants_in_shopify = fields.Integer("Total Variants", compute="compute_count_of_variants")
    published_at = fields.Datetime("Published Date")
    image_ids = fields.One2many('shopify.product.image', 'shopify_listing_id', 'Images')

    def sync_product_image_from_shopify(self, shopify_instance_id, shopify_listing_id, shopify_product_dict):
        shopify_image_response_vals = shopify_product_dict.get('images', {})
        shopify_product_image = self.env['shopify.product.image']
        shopify_listing_item_obj = self.env['shopify.product.listing.item']
        if not shopify_image_response_vals:
            shopify_instance_id.test_shopify_connection()
            images = shopify.Image().find(product_id=shopify_listing_id.shopify_product_id)
            shopify_image_response_vals = [image.to_dict() for image in images]
        for image in shopify_image_response_vals:
            image_url = image.get('src')
            if image_url:
                variant_ids, shopify_image_id = image.get('variant_ids'), image.get('id')
                shopify_listing_item_ids = shopify_listing_item_obj.search(
                    [('shopify_instance_id', '=', shopify_instance_id.id),
                     ('shopify_product_listing_id', 'in', variant_ids)])
                listing_image_id = shopify_product_image.search([('shopify_image_id', '=', shopify_image_id)])
                image_datas = base64.b64encode(requests.get(image_url).content)
                vals = {
                    'name': shopify_listing_id.name,
                    'shopify_image_id': shopify_image_id,
                    'sequence': image.get('position'),
                    'image': image_datas,
                    'shopify_listing_id': shopify_listing_id.id,
                    'listing_item_ids': [(6, 0, shopify_listing_item_ids.ids)],
                }
                if listing_image_id:
                    listing_image_id.write(vals)
                else:
                    shopify_product_image.create(vals)

                for listing_item in shopify_listing_item_ids:
                    listing_item.product_id.write({'image_1920': image_datas})

                if image.get('position') == 1:
                    shopify_listing_id.product_tmpl_id.write({'image_1920': image_datas})
        return True

    def update_shopify_product_images(self, log_id, instance, product_type):
        """
        Export OR Update Images From Odoo To Shopify.
        While Export OR Update Product First Fetch all the Product From Shopify If There is no Images Inside odoo, so we Destroy the Images in Shopify For that Listing.
        Inside Listing Images available and Shopify Image ID not Set that we Export it to Shopify.
        If Shopify Image ID Set then we Update the Data From odoo to Shopify.
        After all process complete Check In Shopify Is there any Extra Images available If yes then we Destroy in Shopify (Compare with odoo listing image)
        """
        self.ensure_one()

        # Deleting listing images in Shopify if no images available in Odoo.
        shopify_images = shopify.Image().find(product_id=self.shopify_product_id)
        if not self.image_ids and shopify_images:
            for shop_image in shopify_images:
                shop_image.destroy()
            return False
        for image_id in self.image_ids:
            if not image_id.shopify_image_id and image_id.image:
                shopify_image = shopify.Image()
                shopify_image.product_id = self.shopify_product_id
                shopify_image.position = image_id.sequence
                shopify_image.attachment = image_id.image.decode('UTF-8')
                # shopify_image.alt = image_id.shopify_alt_text or ''
                shopify_image.variant_ids = image_id.listing_item_ids.mapped('shopify_product_variant_id')
                response = shopify_image.save()
                if response:
                    image_id.shopify_image_id = shopify_image.id
                    message = 'Shopify Image ID : {}'.format(shopify_image.id)
                    self.env['shopify.log.line'].generate_shopify_process_line('product', product_type, instance,
                                                                               message,
                                                                               False, message, log_id, False)
            else:
                for shopify_image in shopify_images:
                    if int(image_id.shopify_image_id) == shopify_image.id:
                        shopify_image.id = shopify_image.id
                        shopify_image.position = image_id.sequence
                        # shopify_image.alt = image_id.shopify_alt_text or ''
                        shopify_image.attachment = image_id.image.decode('UTF-8')
                        response = shopify_image.save()
                        if response:
                            message = 'Shopify Image ID : {}'.format(shopify_image.id)
                            self.env['shopify.log.line'].generate_shopify_process_line('product', product_type,
                                                                                       instance,
                                                                                       message,
                                                                                       False, message, log_id, False)
                        break

        # Deleting listing images in Shopify that will not exist in Odoo.
        odoo_shopify_images = self.image_ids.mapped('shopify_image_id')
        for shop_image in shopify_images:
            if not str(shop_image.id) in odoo_shopify_images:
                shop_image.destroy()
        return True

    def get_odoo_product_category(self, product_type):
        """
        This method is used to find Product category & if not found then create new one.
        """
        product_category_obj = self.env["product.category"]
        product_category = product_category_obj.search([
            "|",
            "&", ("name", "=", product_type), ("shopify_product_cat", "=", True),
            "&", ("name", "=", product_type.lower()), ("shopify_product_cat", "=", True)
        ], limit=1)

        if not product_category:
            product_category = product_category_obj.search([("name", "=", product_type.lower())], limit=1)
            if product_category:
                product_category.shopify_product_cat = True
        else:
            product_category = product_category[0]  # Since it's a single result due to limit=1

        if not product_category:
            product_category = product_category_obj.create({"name": product_type, "shopify_product_cat": True})
        return product_category

    def convert_shopify_date_into_odoo_date_format(self, product_date):
        """
        This method used to convert product date into actual date time format
        :return date
        """
        if not product_date:
            return False
        shopify_product_date = parser.parse(product_date).astimezone(utc).strftime("%Y-%m-%d %H:%M:%S")
        return shopify_product_date

    def prepare_shopify_product_listing_vals(self, product_data, instance, product_category):
        """
        This method is designed for crafting values for a Shopify product listing.
        """
        shopify_tag_obj = self.env["shopify.tags"]
        tag_ids = []
        sequence = 0

        def convert_date(key):
            return self.convert_shopify_date_into_odoo_date_format(product_data.get(key))

        website_published = "unpublished"
        if product_data.get('published_at'):
            website_published = "published_global" if product_data.get(
                "published_scope") == "global" else "published_web"

        if product_data.get("tags"):
            for tag in product_data.get("tags").split(","):
                shopify_tag = shopify_tag_obj.search([("name", "=", tag)], limit=1)
                if not shopify_tag:
                    sequence += 1
                    shopify_tag = shopify_tag_obj.create({"name": tag, "sequence": sequence})
                sequence = shopify_tag.sequence if shopify_tag else 0
                tag_ids.append(shopify_tag.id)

        product_listing_vals = {
            "shopify_instance_id": instance.id,
            "template_title": product_data.get("title"),
            "body_html": product_data.get("body_html"),
            "product_type": product_data.get("product_type"),
            "tags": tag_ids,
            "shopify_tmpl_id": product_data.get("id"),
            "shopify_product_category": product_category.id if product_category else False,
            "created_at": convert_date("created_at"),
            "updated_at": convert_date("updated_at"),
            "published_at": convert_date("published_at"),
            "website_published": website_published,
            "active": True
        }
        return product_listing_vals

    def prepare_product_listing_item_vals(self, instance, shopify_variant_data):
        """
        Prepare Shopify product listing item values.
        """
        convert_date = lambda key: self.convert_shopify_date_into_odoo_date_format(shopify_variant_data.get(key))

        product_listing_item_vals = {
            "create_date": convert_date("created_at"),
            "write_date": convert_date("updated_at"),
            "exported_in_shopify": True,
            "active": True,
            "shopify_instance_id": instance.id,
            "shopify_product_variant_id": shopify_variant_data.get("id"),
            "sequence": shopify_variant_data.get("position"),
            "product_sku": shopify_variant_data.get("sku", ""),
            "taxable": shopify_variant_data.get("taxable"),
            "inventory_item_id": shopify_variant_data.get("inventory_item_id"),
            "inventory_management": "shopify" if shopify_variant_data.get(
                "inventory_management") == "shopify" else "Dont track Inventory",
            "inventory_policy": shopify_variant_data.get("inventory_policy")
        }
        return product_listing_item_vals

    def create_or_update_shopify_product_listing_item(self, product_listing_item_vals, shopify_product_listing_item,
                                                      shopify_product_listing=False, odoo_product_variant=False):
        """
        Create a new shopify variant into Odoo or update an existing one.
        """
        shopify_product_listing_item_obj = self.env["shopify.product.listing.item"]
        if not shopify_product_listing_item and shopify_product_listing and odoo_product_variant:
            product_listing_item_vals.update({"name": odoo_product_variant.name,
                                              "product_id": odoo_product_variant.id,
                                              "shopify_product_listing_id": shopify_product_listing.id})
            shopify_product_listing_item = shopify_product_listing_item_obj.create(product_listing_item_vals)
            if not odoo_product_variant.default_code:
                odoo_product_variant.default_code = shopify_product_listing_item.product_sku
        elif shopify_product_listing_item:
            shopify_product_listing_item.write(product_listing_item_vals)
        return shopify_product_listing_item

    def shopify_create_product_without_variant(self, product_name, variant_data,description, attribute_line_data=[]):
        """
        Create product without variants.
        """
        odoo_product_variant = self.env["product.product"]
        product_sku = variant_data.get("sku", "")
        barcode = variant_data.get("barcode")
        if product_sku or barcode:
            vals = {
                "name": product_name,
                "type": "consu",
                "default_code": product_sku,
                "invoice_policy": "order",
                "is_storable": True,
                **({"barcode": barcode} if barcode else {})
            }
            if description:
                h = html2text.HTML2Text()
                h.ignore_links = True
                h.ignore_images = True
                h.body_width = 0
                h.single_line_break = True
                h.ignore_emphasis = True
                h.skip_internal_links = True
                h.ignore_anchors = True
                h.unicode_snob = True
                plain_text = h.handle(description)
                vals.update({"description_sale": plain_text})
            odoo_product_variant = odoo_product_variant.create(vals)
            if attribute_line_data:
                odoo_product_variant.product_tmpl_id.write({"attribute_line_ids": attribute_line_data})
        return odoo_product_variant

    @api.model
    def retrieve_template_attribute_values(self, template_options, product_template_id, variant):
        """
        Create a domain for template attribute values from product.template.attribute.value.
        """
        product_attribute_obj = self.env["product.attribute"]
        template_attribute_value_domain = []

        for counter, attribute in enumerate(template_options, start=1):
            product_attribute = product_attribute_obj.get_attribute(attribute.get("name"), auto_create=True)[0]
            attribute_name = "option" + str(counter)
            attribute_val = variant.get(attribute_name)

            product_attribute_value_obj = self.env["product.attribute.value"]
            product_template_attribute_value_obj = self.env["product.template.attribute.value"]

            product_attribute_value = product_attribute_value_obj.get_attribute_values(attribute_val,
                                                                                       product_attribute.id,
                                                                                       auto_create=True)

            if product_attribute_value:
                product_attribute_value = product_attribute_value[0]
                template_attribute_value_id = product_template_attribute_value_obj.search(
                    [("product_attribute_value_id", "=", product_attribute_value.id),
                     ("attribute_id", "=", product_attribute.id),
                     ("product_tmpl_id", "=", product_template_id)], limit=1)

                if template_attribute_value_id:
                    template_attribute_value_domain.append(
                        ("product_template_attribute_value_ids", "=", template_attribute_value_id.id))

        return template_attribute_value_domain if len(template_options) == len(template_attribute_value_domain) else []

    def create_or_update_shopify_product_listing(self, product_listing_vals, shopify_product_listing,
                                                 odoo_product_variant=False, odoo_product_template=False):
        """
        Create new or update existing Shopify template in Odoo.
        @param: product_listing_vals, shopify_product_listing, odoo_product_variant
        @return: shopify_product_listing
        """
        vals = {
            "shopify_instance_id": product_listing_vals.get("shopify_instance_id"),
            "name": product_listing_vals.get("template_title"),
            "shopify_product_id": product_listing_vals.get("shopify_tmpl_id"),
            "create_date": product_listing_vals.get("created_at"),
            "write_date": product_listing_vals.get("updated_at"),
            "description": product_listing_vals.get("body_html"),
            "published_at": product_listing_vals.get("published_at"),
            "website_published": product_listing_vals.get("website_published"),
            "exported_in_shopify": True,
            "product_catg_id": product_listing_vals.get("shopify_product_category"),
        }
        if shopify_product_listing:
            shopify_product_listing.write(vals)
        else:
            product_tmpl_id = odoo_product_variant.product_tmpl_id.id if odoo_product_variant else (
                odoo_product_template.id if odoo_product_template else None
            )
            vals.update({"product_tmpl_id": product_tmpl_id})
            shopify_product_listing = self.create(vals)
        return shopify_product_listing

    def create_or_update_shopify_product_listing_and_listing_item(self, product_listing_vals, product_listing_item_vals,
                                                                  shopify_product_listing, shopify_product_listing_item,
                                                                  odoo_product_variant, update_product_listing=False,
                                                                  update_product_listing_item=False):
        """
        This method is used to create or update shopify template and/or variant.
        """
        if update_product_listing:
            shopify_product_listing = self.create_or_update_shopify_product_listing(product_listing_vals,
                                                                                    shopify_product_listing,
                                                                                    odoo_product_variant)
        if update_product_listing_item:
            shopify_product_listing_item = self.create_or_update_shopify_product_listing_item(product_listing_item_vals,
                                                                                              shopify_product_listing_item,
                                                                                              shopify_product_listing,
                                                                                              odoo_product_variant)
        return shopify_product_listing, shopify_product_listing_item

    def sync_odoo_product_variant(self, odoo_product_template, shopify_attributes, variant_data,
                                  shopify_product_listing, product_listing_item_vals):
        """
        Check for new attributes and generate a new variant in Odoo.
        """
        product_attribute_value_obj = self.env["product.attribute.value"]
        odoo_product_obj = self.env["product.product"]

        product_sku = variant_data.get("sku")
        odoo_attribute_lines = odoo_product_template.attribute_line_ids.filtered(
            lambda x: x.attribute_id.create_variant == "always")
        if len(odoo_attribute_lines) != len(shopify_attributes):
            return "Product %s has tried to add a new attribute for SKU %s in Odoo." % (
                shopify_product_listing.name, product_sku
            )
        attribute_value_domain = self.retrieve_template_attribute_values(shopify_attributes, odoo_product_template.id,
                                                                         variant_data)
        if not attribute_value_domain:
            counter = 0
            for shopify_attribute in shopify_attributes:
                counter += 1
                attribute_name = "option" + str(counter)
                attribute_value = variant_data.get(attribute_name)

                attribute_id = odoo_attribute_lines.filtered(
                    lambda x: x.display_name == shopify_attribute.get("name")).attribute_id.id
                value_id = product_attribute_value_obj.get_attribute_values(
                    attribute_value, attribute_id, auto_create=True
                )[0].id

                attribute_line = odoo_attribute_lines.filtered(lambda x: x.attribute_id.id == attribute_id)
                if value_id not in attribute_line.value_ids.ids:
                    attribute_line.value_ids = [(4, value_id, False)]
            odoo_product_template._create_variant_ids()

        attribute_value_domain = self.retrieve_template_attribute_values(shopify_attributes, odoo_product_template.id,
                                                                         variant_data)
        odoo_product_variant = odoo_product_obj.search(attribute_value_domain)

        if not odoo_product_variant:
            return "Unknown error occurred. Couldn't find product %s with SKU %s in Odoo." % (
                shopify_product_listing.name, product_sku
            )
        shopify_product_listing_item = self.create_or_update_shopify_product_listing_item(
            product_listing_item_vals, False, shopify_product_listing, odoo_product_variant
        )
        return shopify_product_listing_item

    def generate_variant_attribute_line_data(self, shopify_attributes, variant_data):
        """
        Prepare attribute line data for creating a product with a single variant.
        @param shopify_attributes: Attribute data of Shopify template.
        @param variant_data: Data of the variant.
        """
        product_attribute_obj = self.env['product.attribute']
        product_attribute_value_obj = self.env['product.attribute.value']

        attribute_line_data = []

        for counter, shopify_attribute in enumerate(shopify_attributes, start=1):
            attribute_name = "option" + str(counter)
            shopify_attribute_value = variant_data.get(attribute_name)

            attribute = product_attribute_obj.get_attribute(shopify_attribute.get("name"), auto_create=True)
            attribute_value = product_attribute_value_obj.get_attribute_values(shopify_attribute_value, attribute.id,
                                                                               auto_create=True)
            if attribute_value:
                attribute_line_data.append(
                    (0, False, {'attribute_id': attribute.id, 'value_ids': [[6, False, attribute_value.ids]]})
                )
        return attribute_line_data

    def create_new_product_listing(self, product_data, instance, product_category, log_id, product_queue_line):
        """
        This function serves the purpose of bringing in new products from Shopify to Odoo.
        """
        need_to_update_shopify_product_listing = True
        shopify_product_listing = False

        variant_data = product_data.get("variants")
        product_listing_vals = self.prepare_shopify_product_listing_vals(product_data, instance, product_category)
        name = product_listing_vals.get("template_title")
        odoo_product_template = False

        for variant in variant_data:
            variant_id = variant.get("id")
            product_sku = variant.get("sku")

            if not product_sku:
                message = "Product %s have no sku having variant id %s." % (name, variant_id)
                _logger.info(message)
                self.env['shopify.log.line'].with_context(
                    for_variant_line=product_queue_line).generate_shopify_process_line('product', 'import', instance,
                                                                                       message, False, False, log_id,
                                                                                       True)
                if product_queue_line:
                    product_queue_line.state = 'failed'
                continue

            product_listing_item_vals = self.prepare_product_listing_item_vals(instance, variant)

            odoo_product_variant = self.env["product.product"]
            shopify_product_listing_item_obj = self.env["shopify.product.listing.item"]

            shopify_product_listing_item = shopify_product_listing_item_obj.search(
                [("shopify_product_variant_id", "=", variant_id), ("shopify_instance_id", "=", instance.id)], limit=1)
            if product_sku:
                if not shopify_product_listing_item:
                    shopify_product_listing_item = shopify_product_listing_item_obj.search(
                        [("product_sku", "=", product_sku), ("shopify_product_variant_id", "=", False),
                         ("shopify_instance_id", "=", instance.id)], limit=1)
                if not shopify_product_listing_item:
                    shopify_product_listing_item = shopify_product_listing_item_obj.search(
                        [("product_id.default_code", "=", product_sku), ("shopify_product_variant_id", "=", False),
                         ("shopify_instance_id", "=", instance.id)], limit=1)
                if not shopify_product_listing_item:
                    odoo_product_variant = odoo_product_variant.search([("default_code", "=", product_sku)], limit=1)
            if shopify_product_listing_item and not odoo_product_variant:
                odoo_product_variant = shopify_product_listing_item.product_id
            if odoo_product_variant:
                odoo_product_template = odoo_product_variant.product_tmpl_id

            if shopify_product_listing_item:
                self.create_or_update_shopify_product_listing_item(product_listing_item_vals,
                                                                   shopify_product_listing_item)
                if need_to_update_shopify_product_listing:
                    shopify_product_listing = self.create_or_update_shopify_product_listing(product_listing_vals,
                                                                                            shopify_product_listing_item.shopify_product_listing_id,
                                                                                            odoo_product_variant, False)
            elif odoo_product_variant:
                shopify_product_listing, shopify_product_listing_item = self.create_or_update_shopify_product_listing_and_listing_item(
                    product_listing_vals, product_listing_item_vals, shopify_product_listing,
                    shopify_product_listing_item, odoo_product_variant,
                    update_product_listing=need_to_update_shopify_product_listing, update_product_listing_item=True)
                need_to_update_shopify_product_listing = False

            # If odoo's product or shopify listing & listing item not matched with response
            # then need to create new product in odoo or not.
            elif instance.create_product_if_not_found:
                shopify_attributes = product_data.get("options")
                if odoo_product_template and odoo_product_template.attribute_line_ids:
                    if not shopify_product_listing:
                        shopify_product_listing = self.create_or_update_shopify_product_listing(product_listing_vals,
                                                                                                False, False,
                                                                                                odoo_product_template)
                    shopify_product_listing_item = self.sync_odoo_product_variant(odoo_product_template,
                                                                                  shopify_attributes,
                                                                                  variant, shopify_product_listing,
                                                                                  product_listing_item_vals)
                    need_to_update_shopify_product_listing = False
                else:
                    if shopify_attributes[0].get("name") == "Title" and \
                            shopify_attributes[0].get("values") == ["Default Title"] and len(variant_data) == 1:
                        odoo_product_variant = self.shopify_create_product_without_variant(name, variant,
                                                                                           product_listing_vals.get(
                                                                                               "body_html"))
                    else:
                        odoo_product_template = shopify_product_listing_item_obj.shopify_create_product_with_variant(
                            product_data)
                        attribute_value_domain = self.retrieve_template_attribute_values(shopify_attributes,
                                                                                         odoo_product_template.id,
                                                                                         variant)
                        odoo_product_variant = odoo_product_template.product_variant_ids.search(attribute_value_domain)

                    shopify_product_listing, shopify_product_listing_item = self.create_or_update_shopify_product_listing_and_listing_item(
                        product_listing_vals, product_listing_item_vals, shopify_product_listing,
                        shopify_product_listing_item, odoo_product_variant, update_product_listing=True,
                        update_product_listing_item=True)
                    need_to_update_shopify_product_listing = False
                if isinstance(shopify_product_listing_item, str):
                    message = shopify_product_listing_item
                    _logger.info(message)
                    self.env['shopify.log.line'].with_context(
                        for_variant_line=product_queue_line).generate_shopify_process_line('product', 'import',
                                                                                           instance,
                                                                                           message, False, False,
                                                                                           log_id, True)
                    if product_queue_line:
                        product_queue_line.state = 'failed'
                    continue
            else:
                message = "Product %s not found for SKU %s in Odoo." % (name, product_sku)
                _logger.info(message)
                self.env['shopify.log.line'].with_context(
                    for_variant_line=product_queue_line).generate_shopify_process_line('product', 'import', instance,
                                                                                       message, False, False, log_id,
                                                                                       True)
                if product_queue_line:
                    product_queue_line.state = 'failed'
                continue

            if need_to_update_shopify_product_listing and shopify_product_listing:
                shopify_product_listing = self.create_or_update_shopify_product_listing(product_listing_vals,
                                                                                        shopify_product_listing)
                need_to_update_shopify_product_listing = False

            instance.price_list_id.set_product_price(shopify_product_listing_item.product_id.id,
                                                     variant.get("price"))
        return shopify_product_listing

    def synchronize_variant_data_with_existing_template(self, instance, variant_data, product_data,
                                                        shopify_product_listing, product_listing_vals,
                                                        product_queue_line, log_id):
        """
        This method syncs Shopify variant data with an existing Shopify template in Odoo.
        """
        need_to_archive = False
        variant_ids = []
        shopify_attributes = product_data.get("options")
        odoo_product_template = shopify_product_listing.product_tmpl_id
        name = product_listing_vals.get("template_title", "")

        for variant in variant_data:
            variant_id = variant.get("id")
            product_sku = variant.get("sku")

            if not product_sku:
                message = "Product %s have no sku having variant id %s." % (name, variant_id)
                _logger.info(message)
                self.env['shopify.log.line'].with_context(
                    for_variant_line=product_queue_line).generate_shopify_process_line(
                    'product', 'import', instance, message,
                    False, False, log_id, True)
                if product_queue_line:
                    product_queue_line.state = 'failed'
                continue

            # Here we are not passing SKU while searching shopify product, Because We are updating existing product.
            odoo_product_variant = self.env["product.product"]
            shopify_product_listing_item_obj = self.env["shopify.product.listing.item"]

            shopify_product_listing_item = shopify_product_listing_item_obj.search(
                [("shopify_product_variant_id", "=", variant_id), ("shopify_instance_id", "=", instance.id)], limit=1)
            if product_sku:
                if not shopify_product_listing_item:
                    shopify_product_listing_item = shopify_product_listing_item_obj.search(
                        [("product_sku", "=", product_sku), ("shopify_product_variant_id", "=", False),
                         ("shopify_instance_id", "=", instance.id)], limit=1)
                if not shopify_product_listing_item:
                    shopify_product_listing_item = shopify_product_listing_item_obj.search(
                        [("product_id.default_code", "=", product_sku), ("shopify_product_variant_id", "=", False),
                         ("shopify_instance_id", "=", instance.id)], limit=1)
                if not shopify_product_listing_item:
                    odoo_product_variant = odoo_product_variant.search([("default_code", "=", product_sku)], limit=1)
            if shopify_product_listing_item and not odoo_product_variant:
                odoo_product_variant = shopify_product_listing_item.product_id

            product_listing_item_vals = self.prepare_product_listing_item_vals(instance, variant)
            domain = [("shopify_product_variant_id", "=", False), ("shopify_instance_id", "=", instance.id),
                      ("shopify_product_listing_id", "=", shopify_product_listing.id)]
            if not shopify_product_listing_item:
                domain.append(("product_sku", "=", product_sku))
                shopify_product_listing_item = shopify_product_listing_item_obj.search(domain, limit=1)

                if not shopify_product_listing_item:
                    attribute_value_domain = self.retrieve_template_attribute_values(shopify_attributes,
                                                                                     odoo_product_template.id,
                                                                                     variant)
                    if attribute_value_domain:
                        odoo_product_variant = odoo_product_variant.search(attribute_value_domain)

                if odoo_product_variant:
                    shopify_product_listing_item = self.create_or_update_shopify_product_listing_item(
                        product_listing_item_vals,
                        shopify_product_listing_item,
                        shopify_product_listing,
                        odoo_product_variant)

                # If odoo's product not matched with response then need to create new product in odoo or not.
                elif instance.create_product_if_not_found:
                    if odoo_product_template.attribute_line_ids:
                        shopify_product_listing_item = self.sync_odoo_product_variant(odoo_product_template,
                                                                                      shopify_attributes,
                                                                                      variant, shopify_product_listing,
                                                                                      product_listing_item_vals)
                    else:
                        attribute_line_data = self.generate_variant_attribute_line_data(shopify_attributes, variant)
                        odoo_product_variant = self.shopify_create_product_without_variant(name, variant,
                                                                                           product_listing_vals.get(
                                                                                               "body_html"),
                                                                                           attribute_line_data)

                        need_to_archive = True
                        shopify_product_listing, shopify_product_listing_item = self.create_or_update_shopify_product_listing_and_listing_item(
                            product_listing_vals, product_listing_item_vals, shopify_product_listing,
                            shopify_product_listing_item, odoo_product_variant, update_product_listing=True,
                            update_product_listing_item=True)

                    if isinstance(shopify_product_listing_item, str):
                        message = shopify_product_listing_item
                        _logger.info(message)
                        self.env['shopify.log.line'].with_context(
                            for_variant_line=product_queue_line).generate_shopify_process_line('product', 'import',
                                                                                               instance,
                                                                                               message, False, False,
                                                                                               log_id, True)
                        if product_queue_line:
                            product_queue_line.state = 'failed'
                        variant_ids = []
                        break
                else:
                    message = "Product %s not found for SKU %s in Odoo." % (name, product_sku)
                    _logger.info(message)
                    self.env['shopify.log.line'].with_context(
                        for_variant_line=product_queue_line).generate_shopify_process_line('product', 'import',
                                                                                           instance, message,
                                                                                           False, False, log_id, True)
                    if product_queue_line:
                        product_queue_line.state = 'failed'
                    continue
            else:
                self.create_or_update_shopify_product_listing_item(product_listing_item_vals,
                                                                   shopify_product_listing_item)
            instance.price_list_id.set_product_price(shopify_product_listing_item.product_id.id,
                                                     variant.get("price"))
            variant_ids.append(variant_id)

        return variant_ids, need_to_archive

    def sync_product_with_existing_product_listing(self, shopify_product_listing, product_data, instance,
                                                   product_category, log_id, product_queue_line):
        """
        Import existing Shopify product listing.
        """
        product_listing_vals = self.prepare_shopify_product_listing_vals(product_data, instance, product_category)
        variant_data = product_data.get("variants")

        self.create_or_update_shopify_product_listing(product_listing_vals, shopify_product_listing)

        variant_ids, need_to_archive = self.synchronize_variant_data_with_existing_template(instance, variant_data,
                                                                                            product_data,
                                                                                            shopify_product_listing,
                                                                                            product_listing_vals,
                                                                                            product_queue_line, log_id)
        if need_to_archive:
            products_to_archive = shopify_product_listing.shopify_product_listing_items.filtered(
                lambda x: int(x.shopify_product_variant_id) not in variant_ids)
            products_to_archive.write({"active": False})
        return shopify_product_listing if variant_ids else False

    def shopify_create_products(self, product_queue_line, instance, log_id, order_line_product_listing_id=False):
        """
        This method is used to create or update shopify product listing, listing item & also Odoo's product &
        product variants.
        :param: order_line_product_listing_id: This parameter is used when import order process running & at that time product not found in Odoo based on product id.
        """
        if order_line_product_listing_id:
            instance.test_shopify_connection()
            product_data = shopify.Product().find(order_line_product_listing_id)
            product_data = product_data.to_dict()
        else:
            product_data = eval(product_queue_line.product_data_to_process)

        if not product_data:
            return True

        # Product category find & if not match then create new one.
        product_category = self.get_odoo_product_category(product_data.get("product_type"))
        shopify_product_listing = self.search(
            [("shopify_product_id", "=", product_data.get("id")), ("shopify_instance_id", "=", instance.id)])

        if not shopify_product_listing:
            shopify_product_listing = self.create_new_product_listing(product_data, instance, product_category, log_id,
                                                                      product_queue_line)
        else:
            shopify_product_listing = self.sync_product_with_existing_product_listing(shopify_product_listing,
                                                                                      product_data, instance,
                                                                                      product_category, log_id,
                                                                                      product_queue_line)
        # Image sync process
        if shopify_product_listing and instance.is_sync_images:
            self.sync_product_image_from_shopify(instance, shopify_product_listing, product_data)

        if product_queue_line and shopify_product_listing and not shopify_product_listing.product_data_queue_id:
            shopify_product_listing.product_data_queue_id = product_queue_line.shopify_product_queue_id
        if shopify_product_listing and product_queue_line:
            product_queue_line.state = "completed"
            msg = "Product => {} is successfully imported in odoo.".format(shopify_product_listing.name)
            _logger.info(msg)
            self.env['shopify.log.line'].with_context(
                for_variant_line=product_queue_line).generate_shopify_process_line('product', 'import', instance, msg,
                                                                                   False,
                                                                                   product_data, log_id, False)
            self._cr.commit()
        return shopify_product_listing

    def create_or_update_shopify_listing_from_odoo_product_tmpl(self, shopify_instance, product_template,
                                                           shopify_template_id):
        """
        This method is used to create or update the shopify product in instance.
        @return: shopify_product_listing, shopify_template_id
        """

        shopify_product_listing = self.search([
            ("shopify_instance_id", "=", shopify_instance.id),
            ("product_tmpl_id", "=", product_template.id)], limit=1)

        # prepare a template Vals for export product
        shopify_product_template_vals = {"product_tmpl_id": product_template.id,
                                         "shopify_instance_id": shopify_instance.id,
                                         "product_catg_id": product_template.categ_id.id,
                                         "name": product_template.name,
                                         "description": product_template.description}
        if not shopify_product_listing:
            shopify_product_listing = self.create(shopify_product_template_vals)
            shopify_template_id = shopify_product_listing.id
        else:
            if shopify_template_id != shopify_product_listing.id:
                shopify_product_listing.write(shopify_product_template_vals)
                shopify_template_id = shopify_product_listing.id
        if shopify_product_listing not in self:
            self += shopify_product_listing

        return shopify_product_listing, shopify_template_id

    def prepare_shopify_product_listing_for_update_and_export(self, new_product, shopify_product_listing_id, instance,
                                                              is_publish, is_set_price, log_id):
        """
        This method will be used for both Export and Updating product listing in Shopify.
        """
        if instance or is_publish:
            published_at = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S")
            if is_publish == "unpublish_product":
                new_product.published_at = None
                new_product.published_scope = "null"
            elif is_publish == "publish_product_global":
                new_product.published_scope = "global"
                new_product.published_at = published_at
            else:
                new_product.published_scope = "publish_product_web"
                new_product.published_at = published_at

            if shopify_product_listing_id.description:
                new_product.body_html = shopify_product_listing_id.description
            if shopify_product_listing_id.product_tmpl_id.seller_ids:
                new_product.vendor = shopify_product_listing_id.product_tmpl_id.seller_ids[0].display_name
            new_product.product_type = shopify_product_listing_id.product_catg_id.name
            new_product.title = shopify_product_listing_id.name

            shopify_product_listing_items = []
            for shopify_product_listing_item in shopify_product_listing_id.shopify_product_listing_items:
                product_listing_items_vals = self.env[
                    "shopify.product.listing.item"].shopify_prepare_product_listing_items_vals(instance,
                                                                                               shopify_product_listing_item,
                                                                                               is_set_price)
                shopify_product_listing_items.append(product_listing_items_vals)
                # Getting an Error While update product from odoo to shopify because below id not available in shopify
            new_product.variants = shopify_product_listing_items
            # used to set product attribute vals while export/update products from Odoo to Shopify store.
            if shopify_product_listing_id.product_tmpl_id.attribute_line_ids:
                attribute_list = []
                attribute_position = 1
                product_attribute_line_obj = self.env["product.template.attribute.line"]
                product_attribute_lines = product_attribute_line_obj.search(
                    [("id", "in", shopify_product_listing_id.product_tmpl_id.attribute_line_ids.ids)],
                    order="attribute_id")
                for attribute_line in product_attribute_lines.filtered(
                        lambda x: x.attribute_id.create_variant == "always"):
                    info = {}
                    attribute = attribute_line.attribute_id
                    value_names = []
                    for value in attribute_line.value_ids:
                        value_names.append(value.name)
                    info.update({"name": attribute.name, "values": value_names,
                                 "position": attribute_position})
                    attribute_list.append(info)
                    attribute_position = attribute_position + 1
                new_product.options = attribute_list
        return True

    def update_products_listing_item_details_shopify_information(self, new_product, shopify_product_listing_id,
                                                                 shopify_is_publish, instance, log_id):
        """
        this method is used to update the shopify product listing id, created date, update date,
        public date in shopify information
        :param new_product: shopify store product
        :param shopify_product_listing_id: shopify product listing
        :param is_publish: if true then update public date of shopify product
        """
        result_dict = new_product.to_dict()
        created_at = datetime.now()
        updated_at = datetime.now()
        shopify_product_id = result_dict.get("id")
        product_listing_vals = {"create_date": created_at, "write_date": updated_at,
                                "shopify_product_id": shopify_product_id,
                                "exported_in_shopify": True,
                                }
        if shopify_is_publish == "unpublish_product":
            shopify_product_listing_id.write({"published_at": False, "website_published": "unpublished"})
        elif shopify_is_publish == 'publish_product_global':
            shopify_product_listing_id.write({'published_at': updated_at, 'website_published': 'published_global'})
        else:
            shopify_product_listing_id.write({'published_at': updated_at, 'website_published': 'published_web'})
        if not shopify_product_listing_id.exported_in_shopify:
            shopify_product_listing_id.write(product_listing_vals)
            message = 'Export product To Shopify : {}'.format(shopify_product_listing_id.name)
            self.env['shopify.log.line'].generate_shopify_process_line('product', 'export', instance, message,
                                                                       False, False, log_id, False)
        # used to write the variation response values in the Shopify variant.
        for variant_dict in result_dict.get("variants"):
            updated_at = datetime.now()
            created_at = datetime.now()
            inventory_item_id = variant_dict.get("inventory_item_id") or False
            variant_id = variant_dict.get("id")
            message = 'Product Variate ID : {}'.format(variant_id)
            self.env['shopify.log.line'].generate_shopify_process_line('product', 'export', instance, message,
                                                                       False, message, log_id, False)
            # Searches for Shopify/Odoo product with SKU.
            shopify_product_listing_item_obj = self.env["shopify.product.listing.item"]
            product_sku = variant_dict.get("sku")
            instance = shopify_product_listing_id.shopify_instance_id

            shopify_product_listing_item = shopify_product_listing_item_obj.search(
                [("shopify_product_variant_id", "=", variant_id), ("shopify_instance_id", "=", instance.id)], limit=1)
            if product_sku:
                if not shopify_product_listing_item:
                    shopify_product_listing_item = shopify_product_listing_item_obj.search(
                        [("product_id.default_code", "=", product_sku), ("shopify_product_variant_id", "=", False),
                         ("shopify_instance_id", "=", instance.id)], limit=1)

            if shopify_product_listing_item and not shopify_product_listing_item.exported_in_shopify:
                shopify_product_listing_item.write({
                    "shopify_product_variant_id": variant_id,
                    "write_date": updated_at,
                    "create_date": created_at,
                    "inventory_item_id": inventory_item_id,
                    "exported_in_shopify": True
                })
        return True

    def update_products_details_in_shopify_store(self, instance_id, shopify_products_listing, shopify_is_set_price,
                                                 shopify_is_publish, log_id):
        """
               This method is used to Update product in shopify store.
               :param instance_id: shopify instance id.
               :param shopify_is_set_price: if true then update price in shopify store.
               :param shopify_is_publish: if true then update image in shopify store.
               :param shopify_is_set_image: if true then publish product in shopify web.
               :param shopify_templates: Record of shopify templates.
        """
        instance_id.connect_in_shopify()
        for shopify_product_listing_id in shopify_products_listing:
            if not shopify_product_listing_id.shopify_product_id:
                continue
            try:
                shopify_product = shopify.Product().find(shopify_product_listing_id.shopify_product_id)
                message = 'Shopify Product ID : {}'.format(shopify_product.id)
                self.env['shopify.log.line'].generate_shopify_process_line('product', 'update', instance_id,
                                                                           message,
                                                                           False, message, log_id, False)
            except ResourceNotFound:
                error_msg = ("Error while trying to find Shopify Product {}".format(
                    shopify_product_listing_id.shopify_product_listing_id))
                self.env['shopify.log.line'].generate_shopify_process_line('product', 'update', instance_id, error_msg,
                                                                           False, False, log_id, True)
                continue
            except Exception as e:
                error_msg = ("Error while trying to find Shopify Product {} ERROR:{}".format(
                    shopify_product_listing_id.shopify_product_listing_items and shopify_product_listing_id.shopify_product_listing_items.shopify_product_listing_id.name,
                    e))
                self.env['shopify.log.line'].generate_shopify_process_line('product', 'update', instance_id, error_msg,
                                                                           False, False, log_id, True)
                raise AccessError(
                    _("Error while trying to find Shopify Product {} ERROR:{}".format(
                        shopify_product_listing_id.shopify_product_listing_items and shopify_product_listing_id.shopify_product_listing_items.shopify_product_listing_id.name,
                        e)))
            if not shopify_product:
                error_msg = ("Shopify Product Not Found : {}".format(
                    shopify_product_listing_id.shopify_product_listing_items and shopify_product_listing_id.shopify_product_listing_items.shopify_product_listing_id.name))
                self.env['shopify.log.line'].generate_shopify_process_line('product', 'update', instance_id, error_msg,
                                                                           False, False, log_id, True)
                continue
            self.prepare_shopify_product_listing_for_update_and_export(shopify_product, shopify_product_listing_id,
                                                                       instance_id,
                                                                       shopify_is_publish, shopify_is_set_price, log_id)
            result = shopify_product.save()
            if result:
                message = 'Shopify Product ID : {}'.format(shopify_product.id)
                self.env['shopify.log.line'].generate_shopify_process_line('product', 'update', instance_id,
                                                                           message,
                                                                           False, message, log_id, False)
                self.update_products_listing_item_details_shopify_information(shopify_product,
                                                                              shopify_product_listing_id,
                                                                              shopify_is_publish, instance_id, log_id)

            updated_at = datetime.now()
            shopify_product_listing_id.write({"write_date": updated_at})
            shopify_product_listing_id.shopify_product_listing_items.write({"write_date": updated_at})

            return True

    def unlink(self):
        if self.shopify_product_listing_items:
            self.shopify_product_listing_items.unlink()
        return super(ShopifyProductListing, self).unlink()


class ShopifyProductListingGraphQLImport(models.Model):
    _inherit = 'shopify.product.listing'

    graphql_handle = fields.Char(help='Shopify storefront handle for this listing.')
    graphql_status = fields.Char(help='Shopify publication lifecycle status.')
    graphql_vendor = fields.Char(help='Vendor supplied by this Shopify store.')

    def _graphql_import(self, instance, data, allow_create=True):
        """Reuse instance mappings first and unique SKUs second; never match by name."""
        remote = legacy_id(data['id'])
        listing = one(self.search([('shopify_instance_id', '=', instance.id),
                                   ('shopify_product_id', '=', remote)]), 'product')
        items = self.env['shopify.product.listing.item'].with_context(active_test=False)
        products = self.env['product.product'].with_context(active_test=False)
        template = listing.product_tmpl_id
        matches = {}
        variants = data['variants']
        if not variants:
            raise GraphQLError('Shopify product has no variants.')
        skus = [variant['sku'] for variant in variants if variant.get('sku')]
        if len(skus) != len(set(skus)):
            raise GraphQLError('Duplicate Shopify SKUs in product; resolve before importing.')
        for variant in variants:
            ref = legacy_id(variant['id'])
            mapped = one(items.search([('shopify_instance_id', '=', instance.id),
                                       ('shopify_product_variant_id', '=', ref)]), 'variant')
            if mapped and listing and mapped.shopify_product_listing_id != listing:
                raise GraphQLError('Variant belongs to another Shopify product listing.')
            if mapped and not listing:
                raise GraphQLError('Variant mapping exists without matching Shopify product listing.')
            sku = variant.get('sku')
            match = mapped.product_id or (one(products.search(company_domain(instance) +
                    [('default_code', '=', sku)]), 'SKU') if sku else products.browse())
            if match:
                if not match.active or (match.company_id and match.company_id != instance.company_id):
                    raise GraphQLError('Mapped product is inactive or belongs to another company.')
                if template and match.product_tmpl_id != template:
                    raise GraphQLError('Shopify variants match different Odoo templates.')
                template = match.product_tmpl_id
                matches[ref] = match
        if template and template.company_id and template.company_id != instance.company_id:
            raise GraphQLError('Mapped template belongs to another company.')
        if len(set(record.id for record in matches.values())) != len(matches):
            raise GraphQLError('Multiple Shopify variants map to the same Odoo variant.')
        options = [option for option in data.get('options', []) if option['name'] != 'Title']
        new_template = not template
        if new_template and not allow_create:
            raise GraphQLError('No existing SKU match; missing-product creation is disabled.')
        if new_template:
            template = self.env['product.template'].create({
                'name': data['title'], 'type': 'consu', 'is_storable': True,
                'company_id': instance.company_id.id, 'description_sale': plain_description(data.get('descriptionHtml')),
                'list_price': float(variants[0]['price']), 'categ_id': self.get_odoo_product_category(
                    data.get('productType') or 'Shopify').id,
            })
        warnings = []
        shared = bool(self.search_count([('product_tmpl_id','=',template.id),('shopify_instance_id','!=',instance.id)]))
        update_native = new_template or not shared
        if update_native:
            native_vals = {'name':data['title'], 'description_sale':plain_description(data.get('descriptionHtml'))}
            prices = {float(v['price']) for v in variants}
            if len(prices)==1:
                native_vals['list_price']=next(iter(prices))
            elif not instance.price_list_id:
                warnings.append('Variants have different prices: configure an instance pricelist to store each variant price.')
            template.write(native_vals)
        else:
            warnings.append('Native product details are shared with another Shopify store; only this store listing/pricelist is updated.')
        combinations = self._graphql_combinations(template, options, variants, new_template)
        vals = {'name': data['title'], 'shopify_instance_id': instance.id,
                'product_tmpl_id': template.id, 'product_catg_id': template.categ_id.id,
                'shopify_product_id': remote, 'description': plain_description(data.get('descriptionHtml')),
                'graphql_handle': data.get('handle'), 'graphql_status': data.get('status'),
                'graphql_vendor': data.get('vendor'), 'last_sync_date': fields.Datetime.now()}
        tags = self.env['shopify.tags']
        for name in data.get('tags', []):
            if name:
                tags |= self.env['shopify.tags'].search([('name', '=', name)], limit=1) or self.env['shopify.tags'].create({'name': name})
        vals['tag_ids'] = [Command.set(tags.ids)]
        if listing:
            listing.write(vals)
        else:
            listing = self.create(vals)
        used = set()
        for position, variant in enumerate(variants, 1):
            ref = legacy_id(variant['id'])
            combination = combinations[ref]
            product = matches.get(ref)
            if product and options and set(product.product_template_attribute_value_ids.ids) != set(combination.ids):
                raise GraphQLError('Mapped SKU has different Odoo attribute values.')
            if not product:
                if not allow_create:
                    raise GraphQLError('Missing Odoo variant; automatic creation is disabled.')
                if options:
                    product = template._get_variant_for_combination(combination)
                    if not product:
                        product = template._create_product_variant(combination)
                else:
                    product = one(template.product_variant_ids, 'simple variant')
            if not product or product.id in used:
                raise GraphQLError('Cannot safely determine a unique Odoo variant.')
            used.add(product.id)
            if variant.get('sku') and (update_native or not product.default_code):
                product.default_code = variant['sku']
            elif not variant.get('sku'):
                warnings.append('Shopify variant %s (%s) has no SKU; no internal reference was invented.' % (ref, variant.get('title') or ''))
            if variant.get('barcode') and (update_native or not product.barcode):
                product.barcode = variant['barcode']
            weight = (variant.get('inventoryItem') or {}).get('measurement') or {}
            weight = weight.get('weight') or {}
            if update_native and weight.get('unit') in {'GRAMS', 'KILOGRAMS', 'OUNCES', 'POUNDS'}:
                kilograms = float(weight['value']) * {'GRAMS': .001, 'KILOGRAMS': 1,
                                                        'OUNCES': .0283495231, 'POUNDS': .45359237}[weight['unit']]
                product.weight = kilograms
            inventory = variant.get('inventoryItem') or {}
            item_vals = {'name': variant.get('title') or data['title'], 'product_id': product.id,
                         'shopify_product_listing_id': listing.id, 'shopify_instance_id': instance.id,
                         'shopify_product_variant_id': ref, 'product_sku': variant.get('sku'),
                         'sequence': position, 'taxable': variant.get('taxable', True), 'active': True,
                         'inventory_item_id': legacy_id(inventory.get('id')), 'exported_in_shopify': True,
                         'inventory_management': 'shopify' if inventory.get('tracked') else 'Dont track Inventory',
                         'inventory_policy': (variant.get('inventoryPolicy') or 'DENY').lower(),
                         'graphql_price': float(variant['price']),
                         'graphql_compare_at_price': float(variant.get('compareAtPrice') or 0),
                         'graphql_variant_barcode': variant.get('barcode'),
                         'currency_id': (instance.price_list_id.currency_id or instance.company_id.currency_id).id}
            item = one(items.search([('shopify_instance_id', '=', instance.id),
                                     ('shopify_product_variant_id', '=', ref)]), 'variant')
            if variant.get('requiresComponents'):
                item_vals['shopify_virtual_bundle'] = True
            if item:
                item.write(item_vals)
            else:
                items.create(item_vals)
            if (instance.price_list_id and not self.env['shopify.instance.integration'].search_count([
                    ('id', '!=', instance.id), ('price_list_id', '=', instance.price_list_id.id)])):
                instance.price_list_id.set_product_price(product.id, float(variant['price']))
        if instance.is_sync_images:
            warnings.extend(listing._graphql_images(data, update_native))
        else:
            warnings.append('Images not requested: enable Sync Images on the Shopify instance and re-import.')
        return listing, warnings

    def _graphql_combinations(self, template, options, variants, new_template):
        """Use dynamic attributes for new templates and avoid destructive variant edits."""
        value_model = self.env['product.template.attribute.value']
        if not options:
            if template.attribute_line_ids:
                raise GraphQLError('Existing template has options but Shopify product is simple.')
            return {legacy_id(variant['id']): value_model for variant in variants}
        for option in options:
            attr = one(self.env['product.attribute'].search([
                ('name', '=', option['name']), ('create_variant', '=', 'dynamic')]), 'attribute')
            line = one(template.attribute_line_ids.filtered(lambda rec: rec.attribute_id.name == option['name']),
                       'template attribute')
            if line:
                attr = line.attribute_id
            elif not new_template:
                raise GraphQLError('Existing template is missing a Shopify attribute; review manually.')
            elif not attr:
                attr = self.env['product.attribute'].create({'name': option['name'], 'create_variant': 'dynamic'})
            values = self.env['product.attribute.value']
            for name in option['values']:
                value = one(values.search([('attribute_id', '=', attr.id), ('name', '=', name)]), 'attribute value')
                values |= value or values.create({'attribute_id': attr.id, 'name': name})
            if line:
                missing = values - line.value_ids
                if missing:
                    if attr.create_variant != 'dynamic':
                        raise GraphQLError('New values on a non-dynamic attribute require manual review.')
                    line.write({'value_ids': [Command.link(value.id) for value in missing]})
            else:
                template.write({'attribute_line_ids': [Command.create({'attribute_id': attr.id,
                                                                       'value_ids': [Command.set(values.ids)]})]})
        combinations = {}
        for variant in variants:
            selected = {option['name']: option['value'] for option in variant['selectedOptions']}
            combination = template.attribute_line_ids.product_template_value_ids.filtered(
                lambda val: selected.get(val.attribute_id.name) == val.name)
            if len(combination) != len(options) or len(template.attribute_line_ids) != len(options):
                raise GraphQLError('Variant options do not match Odoo template.')
            combinations[legacy_id(variant['id'])] = combination
        return combinations

    def _graphql_images(self, data, update_native):
        """Store listing-specific images and connect variant mappings; log individual failures."""
        warnings = []
        images = self.env['shopify.product.image']
        variants = data['variants']
        for position, media in enumerate(data.get('media', []), 1):
            image = media.get('image')
            if not image:
                continue
            try:
                with self.env.cr.savepoint():
                    remote = legacy_id(image.get('id') or media['id'])
                    refs = [legacy_id(variant['id']) for variant in variants if
                            (variant.get('image') or {}).get('id') == image.get('id')]
                    items = self.shopify_product_listing_items.filtered(lambda item: item.shopify_product_variant_id in refs)
                    existing = one(images.search([('shopify_listing_id', '=', self.id),
                                                  ('shopify_image_id', '=', remote)]), 'image')
                    content = download_image(image['url'], audit=self.shopify_instance_id._graphql_audit)
                    vals = {'name': self.name, 'shopify_listing_id': self.id, 'shopify_image_id': remote,
                            'sequence': position, 'image': content, 'listing_item_ids': [Command.set(items.ids)]}
                    if existing:
                        existing.write(vals)
                    else:
                        images.create(vals)
                    if update_native:
                        if position == 1:
                            self.product_tmpl_id.image_1920 = content
                        for item in items:
                            item.product_id.image_variant_1920 = content
            except Exception as error:
                from ..graphql.diagnostics import formatted
                self.shopify_instance_id._graphql_audit({'status':'local_failure','operation':'product_image_import',
                    'source_model':self._name,'source_id':self.id,'local_error':str(error),'exception_type':type(error).__name__})
                warnings.append('Image %s: %s; correct the cause and re-import.' % (position, str(error)))
        return warnings


class ShopifyProductListingGraphQLExport(models.Model):
    _inherit = 'shopify.product.listing'

    def _graphql_export_handle(self):
        """Generate a durable, store-specific remote recovery identifier."""
        self.ensure_one()
        uuid = self.env['ir.config_parameter'].sudo().get_param('database.uuid') or self.env.cr.dbname
        suffix = hashlib.sha256(('%s:%s:%s' % (uuid, self.shopify_instance_id.id,
                                             self.product_tmpl_id.id)).encode()).hexdigest()[:24]
        return 'vraja-odoo-' + suffix

    def _graphql_export_variant_values(self, item, price, options=True):
        """Build a typed variant input from the Odoo product and store-specific listing."""
        product = item.product_id
        if not product or not product.active:
            raise GraphQLError('Listing has no active Odoo variant.')
        values = {'barcode': product.barcode or '', 'taxable': item.taxable,
                  'inventoryPolicy': (item.inventory_policy or 'deny').upper(),
                  'inventoryItem': {'sku': product.default_code or '', 'tracked': item.inventory_management == 'shopify',
                                    'measurement': {'weight': {'unit': 'KILOGRAMS', 'value': product.weight}}}}
        if price:
            pricelist = self.shopify_instance_id.price_list_id
            if not pricelist:
                raise GraphQLError('Configure the store-specific pricelist before exporting prices.')
            values['price'] = str(pricelist.currency_id.round(pricelist._get_product_price(product, 1.0)))
            if item.graphql_compare_at_price:
                values['compareAtPrice'] = str(item.graphql_compare_at_price)
        if options:
            values['optionValues'] = [{'optionName': val.attribute_id.name, 'name': val.name}
                                      for val in product.product_template_attribute_value_ids] or [
                                          {'optionName': 'Title', 'name': 'Default Title'}]
        return values

    def _graphql_export_metadata(self, publish=False):
        """Prepare common product fields; publication is separate from product status."""
        self.ensure_one()
        template = self.product_tmpl_id
        vals = {'title': self.name or template.name, 'descriptionHtml': str(html_escape(
            self.description or template.description_sale or '')), 'productType': template.categ_id.name,
                'tags': self.tag_ids.mapped('name'), 'vendor': self.graphql_vendor or ''}
        if publish and publish != 'unpublish_product':
            vals['status'] = 'ACTIVE'
        return vals

    def _graphql_resolve_remote(self, client, items):
        """Resolve mapped ID, unique SKU product, or deterministic creation handle."""
        self.ensure_one()
        if self.shopify_product_id:
            return imports.product(client, self.shopify_product_id)
        refs = set()
        for item in items:
            matches = outbound.sku_matches(client, item.product_id.default_code)
            if len(matches) > 1:
                raise GraphQLError('Duplicate SKU in Shopify; resolve before export.')
            refs.update(match['product']['id'] for match in matches)
        if len(refs) > 1:
            raise GraphQLError('Odoo variants match multiple Shopify products.')
        if refs:
            return imports.product(client, refs.pop())
        handle = self._graphql_export_handle()
        recovered = outbound.product_by_handle(client, handle)
        if recovered:
            if handle not in recovered['tags']:
                raise GraphQLError('Export handle collision; manual reconciliation required.')
            return imports.product(client, recovered['id'])
        return None

    def _graphql_create_remote(self, client, items, publish, price):
        """Create a complete catalog product by deterministic handle, with all actual variants."""
        handle = self._graphql_export_handle()
        metadata = self._graphql_export_metadata(publish)
        metadata.setdefault('status', 'DRAFT')
        metadata.update({'handle': handle, 'tags': metadata['tags'] + [handle]})
        options = {}
        variants = []
        for item in items:
            values = self._graphql_export_variant_values(item, price)
            for option in values['optionValues']:
                options.setdefault(option['optionName'], set()).add(option['name'])
            variants.append(values)
        if len(options) > 3 or len(variants) > 100:
            raise GraphQLError('This export supports up to 3 options and 100 variants per product.')
        if len({tuple(sorted((v['optionName'], v['name']) for v in variant['optionValues'])) for variant in variants}) != len(variants):
            raise GraphQLError('Duplicate Odoo variant combinations.')
        metadata['productOptions'] = [{'name': name, 'position': pos, 'values': [{'name': value} for value in sorted(values)]}
                                      for pos, (name, values) in enumerate(options.items(), 1)]
        metadata['variants'] = variants
        result = outbound.mutate(client, 'productSet', '$input: ProductSetInput!, $identifier: ProductSetIdentifiers',
                                 'input: $input, identifier: $identifier, synchronous: true', 'product { id }',
                                 {'input': metadata, 'identifier': {'handle': handle}})
        return imports.product(client, result['product']['id'])

    def _graphql_add_missing_variants(self, client, remote, items, price):
        """Extend existing options/variants without deleting remote combinations."""
        existing_options = {option['name']: option for option in remote['options']}
        missing = []
        for item in items:
            product = item.product_id
            combination = {(v.attribute_id.name, v.name) for v in product.product_template_attribute_value_ids} or {('Title', 'Default Title')}
            matched = [v for v in remote['variants'] if (item.shopify_product_variant_id and
                       legacy_id(v['id']) == item.shopify_product_variant_id) or
                       (product.default_code and v.get('sku') == product.default_code) or
                       {(o['name'], o['value']) for o in v['selectedOptions']} == combination]
            if matched:
                continue
            if set(name for name, _ in combination) != set(existing_options):
                raise GraphQLError('Remote option structure differs; configure Shopify options before adding variants.')
            missing.append(item)
        if not missing:
            return remote
        if len(remote['variants']) + len(missing) > 100:
            raise GraphQLError('Variant limit for this export is 100; review product size.')
        for name, option in existing_options.items():
            wanted = {val.name for item in missing for val in item.product_id.product_template_attribute_value_ids
                      if val.attribute_id.name == name}
            additions = sorted(wanted - set(option['values']))
            if additions:
                outbound.mutate(client, 'productOptionUpdate',
                                '$productId: ID!, $option: OptionUpdateInput!, $values: [OptionValueCreateInput!]',
                                'productId: $productId, option: $option, optionValuesToAdd: $values, variantStrategy: LEAVE_AS_IS',
                                'product { id }', {'productId': remote['id'], 'option': {'id': option['id']},
                                                   'values': [{'name': val} for val in additions]})
        variants = [self._graphql_export_variant_values(item, price) for item in missing]
        for offset in range(0, len(variants), 50):
            outbound.mutate(client, 'productVariantsBulkCreate', '$productId: ID!, $variants: [ProductVariantsBulkInput!]!',
                            'productId: $productId, variants: $variants', 'productVariants { id }',
                            {'productId': remote['id'], 'variants': variants[offset:offset+50]})
        return imports.product(client, remote['id'])

    def _graphql_variant_map(self, remote, items):
        """Match by existing variant ID, exact SKU, or exact option combination."""
        result = {}
        used = set()
        for item in items:
            product = item.product_id
            by_id = [v for v in remote['variants'] if legacy_id(v['id']) == item.shopify_product_variant_id]
            by_sku = [v for v in remote['variants'] if product.default_code and v.get('sku') == product.default_code]
            options = {(v.attribute_id.name, v.name) for v in product.product_template_attribute_value_ids} or {('Title', 'Default Title')}
            by_option = [v for v in remote['variants'] if {(o['name'], o['value']) for o in v['selectedOptions']} == options]
            candidates = by_id or by_sku or by_option
            if len(candidates) != 1 or candidates[0]['id'] in used:
                raise GraphQLError('Variant not uniquely matched; review Shopify option/variant structure before export.')
            result[item.id] = candidates[0]
            used.add(candidates[0]['id'])
        return result

    def _graphql_export(self, mode='all', price=True, images=False, publish=False):
        """Export or update selected listing without removing any remote product/variant."""
        self.ensure_one()
        if any(self.shopify_product_listing_items.mapped('shopify_virtual_bundle')) or self.env['shopify.bundle'].search_count([('instance_id','=',self.shopify_instance_id.id),
                                                   ('product_ref','=',self.shopify_product_id)]):
            raise GraphQLError('Native bundle definition must not be overwritten by ordinary product export.')

        instance = self.shopify_instance_id
        client = instance._graphql_client()
        if not instance._graphql_lock():
            raise GraphQLError('Instance is busy; retry later.')
        if not self.product_tmpl_id or (self.product_tmpl_id.company_id and self.product_tmpl_id.company_id != instance.company_id):
            raise GraphQLError('Listing product is not available in the Shopify company.')
        items = self.shopify_product_listing_items.filtered('active')
        if not items:
            raise GraphQLError('Prepare product listing items first.')
        skus = [x.product_id.default_code for x in items if x.product_id.default_code]
        if len(skus) != len(set(skus)):
            raise GraphQLError('Duplicate Odoo product SKU.')
        remote = self._graphql_resolve_remote(client, items)
        if not remote:
            if mode != 'all':
                raise GraphQLError('Export the product before running a selective update.')
            remote = self._graphql_create_remote(client, items, publish, True)
        if mode in {'all', 'variants'}:
            remote = self._graphql_add_missing_variants(client, remote, items, price)
        mapping = self._graphql_variant_map(remote, items)
        self.shopify_product_id = legacy_id(remote['id'])
        if mode in {'all', 'metadata'}:
            values = self._graphql_export_metadata(publish)
            # Preserve recovery marker and merchant-managed tags on existing remote products.
            values['tags'] = sorted(set(values['tags'] + remote.get('tags', [])))
            outbound.mutate(client, 'productUpdate', '$product: ProductUpdateInput!', 'product: $product',
                            'product { id }', {'product': dict(values, id=remote['id'])})
        if mode in {'all', 'prices', 'variants'}:
            variants = []
            for item in items:
                values = self._graphql_export_variant_values(item, price, options=False)
                if mode == 'prices':
                    values = {key: val for key, val in values.items() if key in {'price', 'compareAtPrice'}}
                variants.append(dict(values, id=mapping[item.id]['id']))
            for offset in range(0, len(variants), 50):
                outbound.mutate(client, 'productVariantsBulkUpdate',
                                '$productId: ID!, $variants: [ProductVariantsBulkInput!]!',
                                'productId: $productId, variants: $variants, allowPartialUpdates: false',
                                'productVariants { id }', {'productId': remote['id'], 'variants': variants[offset:offset+50]})
        # Refresh references after the mutations, preserving legacy numeric IDs.
        remote = imports.product(client, remote['id'])
        mapping = self._graphql_variant_map(remote, items)
        for item in items:
            variant = mapping[item.id]
            item.write({'shopify_product_variant_id': legacy_id(variant['id']),
                        'inventory_item_id': legacy_id(variant['inventoryItem']['id']),
                        'product_sku': variant['sku'], 'graphql_price': float(variant['price']),
                        'exported_in_shopify': True})
        self.write({'exported_in_shopify': True, 'last_sync_date': fields.Datetime.now(),
                    'graphql_handle': remote['handle'], 'graphql_status': remote['status']})
        if publish and mode in {'all', 'metadata'}:
            self._graphql_publication(client, publish)
        if images or mode == 'images':
            self._graphql_export_images(client)

    def _graphql_publication(self, client, publish):
        """Apply explicit store publication IDs; never unpublish unrelated channels."""
        instance = self.shopify_instance_id
        values = instance.graphql_web_publication_ids or ''
        if publish in {'publish_product_global', 'unpublish_product'}:
            values += ',' + (instance.graphql_pos_publication_ids or '')
        ids = list(dict.fromkeys(ref.strip() for ref in values.split(',') if ref.strip()))
        if not ids:
            raise GraphQLError('Configure Shopify web/POS publication IDs before publishing or unpublishing.')
        name = 'publishableUnpublish' if publish == 'unpublish_product' else 'publishablePublish'
        outbound.mutate(client, name, '$id: ID!, $input: [PublicationInput!]!',
                        'id: $id, input: $input', 'publishable { publishedOnCurrentPublication }',
                        {'id': gid('Product', self.shopify_product_id),
                         'input': [{'publicationId': gid('Publication', ref)} for ref in ids]})

    def _graphql_export_images(self, client):
        """Upload unique image contents using staged uploads; retain unrelated Shopify media."""
        self.ensure_one()
        product_gid = gid('Product', self.shopify_product_id)
        media = imports.nested(client, 'product', product_gid, 'media', 'id alt status')
        by_marker = {node['alt']: node for node in media if node.get('alt')}
        sources = [(image, image.image, image.listing_item_ids) for image in self.image_ids if image.image]
        if self.product_tmpl_id.image_1920:
            sources.append((False, self.product_tmpl_id.image_1920, self.env['shopify.product.listing.item']))
        for item in self.shopify_product_listing_items.filtered('active'):
            if item.product_id.image_variant_1920:
                sources.append((False, item.product_id.image_variant_1920, item))
        failures = []
        for image, content, items in sources:
            try:
                try:
                    raw = base64.b64decode(content, validate=True)
                except ValueError:
                    raise GraphQLError('Invalid base64 image content.') from None
                if len(raw) > 10 * 1024 * 1024:
                    raise GraphQLError('Product image exceeds 10 MB.')
                mime = 'image/png' if raw.startswith(b'\x89PNG') else 'image/jpeg' if raw.startswith(b'\xff\xd8') else None
                if not mime:
                    raise GraphQLError('Use JPEG or PNG product image for export.')
                marker = 'vraja-image-' + hashlib.sha256(raw).hexdigest()
                node = by_marker.get(marker)
                if not node:
                    target = outbound.mutate(client, 'stagedUploadsCreate', '$input: [StagedUploadInput!]!',
                                             'input: $input', 'stagedTargets { url resourceUrl parameters { name value } }',
                                             {'input': [{'resource': 'IMAGE', 'filename': marker + ('.png' if mime.endswith('png') else '.jpg'),
                                                         'mimeType': mime, 'httpMethod': 'POST'}]})['stagedTargets'][0]
                    from urllib.parse import urlsplit
                    url = urlsplit(target['url'])
                    if url.scheme != 'https' or not url.hostname or not (
                            url.hostname.endswith('.shopify.com') or url.hostname == 'storage.googleapis.com'
                            or url.hostname.endswith('.googleapis.com') or url.hostname.endswith('.amazonaws.com')):
                        raise GraphQLError('Unsupported Shopify staged upload host.')
                    event = {'operation':'image_staged_upload', 'status':'no_response',
                             'request':{'product_id':product_gid,'media_marker':marker,'mime_type':mime,'byte_count':len(raw)},
                             'response':None}
                    try:
                        res = requests.post(target['url'], data={p['name']: p['value'] for p in target['parameters']},
                                            files={'file': ('image', raw, mime)}, timeout=(10, 60), allow_redirects=False)
                        event.update(http_status=res.status_code, status='success' if 200 <= res.status_code < 300 else 'http_failure',
                                     response={'notice':'Upload response body omitted; may contain signed storage credentials.', 'http_status':res.status_code})
                        if not 200 <= res.status_code < 300:
                            raise GraphQLError('Staged image upload failed.')
                    except requests.RequestException:
                        raise GraphQLError('Staged upload connection failed.') from None
                    finally:
                        self.shopify_instance_id._graphql_audit(event)
                    outbound.mutate(client, 'productUpdate',
                                    '$product: ProductUpdateInput!, $media: [CreateMediaInput!]!',
                                    'product: $product, media: $media', 'product { id }',
                                    {'product': {'id': product_gid}, 'media': [{'originalSource': target['resourceUrl'],
                                                                                'mediaContentType': 'IMAGE', 'alt': marker}]})
                    media = imports.nested(client, 'product', product_gid, 'media', 'id alt status')
                    by_marker = {m['alt']: m for m in media if m.get('alt')}
                    node = by_marker.get(marker)
                if not node or node['status'] != 'READY':
                    raise GraphQLError('Shopify media is processing or failed; retry after checking media status.')
                if image:
                    image.graphql_media_id = node['id']
                if items:
                    # Shopify rejects duplicate associations; fetch current links before mutation.
                    pairs = []
                    for item in items:
                        variant_gid = gid('ProductVariant', item.shopify_product_variant_id)
                        existing = imports.nested(client, 'productVariant', variant_gid, 'media', 'id')
                        if node['id'] not in {m['id'] for m in existing}:
                            pairs.append({'variantId': variant_gid, 'mediaIds': [node['id']]})
                    if pairs:
                        outbound.mutate(client, 'productVariantAppendMedia', '$productId: ID!, $variantMedia: [ProductVariantAppendMediaInput!]!',
                                        'productId: $productId, variantMedia: $variantMedia', 'product { id }',
                                        {'productId': product_gid, 'variantMedia': pairs})
            except GraphQLError as error:
                if error.retry_category != 'manual':
                    raise
                failures.append('Image %s / variants %s: %s' % (image.id if image else 'native', items.ids, error))
        if failures:
            raise GraphQLError('; '.join(failures))
