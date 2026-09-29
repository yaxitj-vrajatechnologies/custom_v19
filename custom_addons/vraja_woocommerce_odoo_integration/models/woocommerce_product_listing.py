import pytz
import logging
import requests
import json
from dateutil import parser
from odoo import models, fields, api, _
from odoo.exceptions import AccessError, ValidationError
import base64

_logger = logging.getLogger("Import Order Process:")
utc = pytz.utc


class WooCommerceProductListing(models.Model):
    _name = 'woocommerce.product.listing'
    _description = 'WooCommerce Product Listing'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'id desc'

    def export_woocommerce_product(self):
        return {
            'name': 'Woocommerce - Export Product',
            'type': 'ir.actions.act_window',
            'res_model': 'woocommerce.product.export',
            'view_mode': 'form',
            'target': 'new',
            'context': {'active_ids': self.ids},
        }

    def update_woocommerce_product(self):
        return {
            'name': 'Woocommerce - Update Product',
            'type': 'ir.actions.act_window',
            'res_model': 'woocommerce.product.update',
            'view_mode': 'form',
            'target': 'new',
            'context': {'active_ids': self.ids},
        }

    def compute_count_of_woocommerce_product_variants(self):
        """
        This method is used to count total variants in product listing module.
        """
        for rec in self:
            rec.total_variants_in_woocommerce = len(rec.woocommerce_product_listing_items)

    name = fields.Char(string='Name')
    woocommerce_instance_id = fields.Many2one('woocommerce.instance.integration', string='Instance')
    product_tmpl_id = fields.Many2one('product.template', string="Product Template")
    product_catg_id = fields.Many2one('product.category', string="Product Category")
    woocommerce_default_code = fields.Char(string="SKU", copy=False)
    woocommerce_product_id = fields.Char(string="Woocommerce Product ID")
    description = fields.Text(string="Description")
    last_sync_date = fields.Datetime(string="Last Synced", copy=False)
    woocommerce_product_listing_items = fields.One2many('woocommerce.product.listing.item',
                                                        'woocommerce_product_listing_id',
                                                        string='Product Listing Items')
    product_data_queue_id = fields.Many2one('woocommerce.product.data.queue', string='Product Queue')

    tag_ids = fields.Many2many("woocommerce.product.tags", "woocommerce_tags_rel", "listing_id",
                               "tag_id", "Woocommerce Tags")

    # website_published = fields.Selection([('unpublished', 'Unpublished'), ('published_web', 'Published in Web Only'),
    #                                       ('published_global', 'Published in Web and POS')],
    #                                      default='unpublished', copy=False, string="Published ?")
    exported_in_woocommerce = fields.Boolean(default=False)
    total_variants_in_woocommerce = fields.Integer("Total Variants",
                                                   compute="compute_count_of_woocommerce_product_variants")
    # published_at = fields.Datetime("Published Date")
    image_ids = fields.One2many('woocommerce.product.image', 'woocommerce_listing_id', 'Images')
    is_published = fields.Boolean(string="is_published", copy=False, default=True)

    def action_product_publish(self):
        if not self.woocommerce_product_id:
            return
        log_id = self.env['woocommerce.log'].generate_woocommerce_logs("product", "update",
                                                                       self.woocommerce_instance_id,
                                                                       "Product Export Process Started")
        try:
            product_data = {"status": "publish"}
            product_json = json.dumps(product_data)
            url = "{0}/wp-json/wc/v3/products/{1}".format(self.woocommerce_instance_id.woocommerce_url,
                                                          self.woocommerce_product_id)
            response_status, response_data, next_page_link = self.woocommerce_instance_id.woocommerce_api_calling_process(
                "POST", url, product_json)
            if response_status:
                self.is_published = True
                result = response_data
                message = f"Product published successfully. (WooCommerce ID: {result.get('id')})"
                self._log_woocommerce_process('product', 'update', self.woocommerce_instance_id, message, log_id, False)
            else:
                message = f"Product can not published successfully. (woocommerce ID: {self.woocommerce_product_id})."
                self._log_woocommerce_process('product', 'update', self.woocommerce_instance_id, message, log_id, True)
                activity_vals = {
                    'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
                    'res_model_id': self.env['ir.model']._get_id(self._name),
                    'res_id': self.id,
                    'summary': "WooCommerce Product Response Error!",
                    'note': message,
                    'user_id': self.woocommerce_instance_id.responsible_user_id.id if self.woocommerce_instance_id.responsible_user_id else self.env.user.id
                }
                self.env['mail.activity'].sudo().create(activity_vals)
        except Exception as e:
            message = f"Product failed to publish.(woocommerce ID: {self.woocommerce_product_id}).  Error: {e}"
            self._log_woocommerce_process('product', 'update', self.woocommerce_instance_id, message, log_id, True)
            activity_vals = {
                'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
                'res_model_id': self.env['ir.model']._get_id(self._name),
                'res_id': self.id,
                'summary': "WooCommerce Product Response Error!",
                'note': message,
                'user_id': self.woocommerce_instance_id.responsible_user_id.id if self.woocommerce_instance_id.responsible_user_id else self.env.user.id
            }
            self.env['mail.activity'].sudo().create(activity_vals)

        if not log_id.woocommerce_operation_line_ids:
            log_id.unlink()

    def action_product_unpublish(self):
        if not self.woocommerce_product_id:
            return
        log_id = self.env['woocommerce.log'].generate_woocommerce_logs("product", "update",
                                                                       self.woocommerce_instance_id,
                                                                       "Product Export Process Started")
        try:
            product_data = {"status": "draft"}
            product_json = json.dumps(product_data)
            url = "{0}/wp-json/wc/v3/products/{1}".format(self.woocommerce_instance_id.woocommerce_url,
                                                          self.woocommerce_product_id)
            response_status, response_data, next_page_link = self.woocommerce_instance_id.woocommerce_api_calling_process(
                "POST", url, product_json)
            if response_status:
                self.is_published = False
                result = response_data
                message = f"Product unpublished successfully. (WooCommerce ID: {result.get('id')})"
                self._log_woocommerce_process('product', 'update', self.woocommerce_instance_id, message, log_id, False)
            else:
                message = f"Product can not unpublished successfully. (woocommerce ID: {self.woocommerce_product_id})."
                self._log_woocommerce_process('product', 'update', self.woocommerce_instance_id, message, log_id, True)
                activity_vals = {
                    'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
                    'res_model_id': self.env['ir.model']._get_id(self._name),
                    'res_id': self.id,
                    'summary': "WooCommerce Product Response Error!",
                    'note': message,
                    'user_id': self.woocommerce_instance_id.responsible_user_id.id if self.woocommerce_instance_id.responsible_user_id else self.env.user.id
                }
                self.env['mail.activity'].sudo().create(activity_vals)

        except Exception as e:
            message = f"Product failed to unpublish. (woocommerce ID: {self.woocommerce_product_id}).  Error: {e}"
            self._log_woocommerce_process('product', 'update', self.woocommerce_instance_id, message, log_id, True)
            activity_vals = {
                'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
                'res_model_id': self.env['ir.model']._get_id(self._name),
                'res_id': self.id,
                'summary': "WooCommerce Product Response Error!",
                'note': message,
                'user_id': self.woocommerce_instance_id.responsible_user_id.id if self.woocommerce_instance_id.responsible_user_id else self.env.user.id
            }
            self.env['mail.activity'].sudo().create(activity_vals)

        if not log_id.woocommerce_operation_line_ids:
            log_id.unlink()

    def _log_woocommerce_process(self, model, operation, instance, message, log_id, error=False):
        self.env['woocommerce.log.line'].generate_woocommerce_process_line(model, operation, instance, message, False,
                                                                           message, log_id, error)

    def get_odoo_product_category(self, product_type):
        """
        This method is used to find Product category & if not found then create new one.
        """
        product_category_obj = self.env["product.category"]
        product_category = product_category_obj.search([
            "|",
            "&", ("name", "=", product_type), ("woocommerce_product_cat", "=", True),
            "&", ("name", "=", product_type.lower()), ("woocommerce_product_cat", "=", True)
        ], limit=1)

        if not product_category:
            product_category = product_category_obj.search([("name", "=", product_type.lower())], limit=1)
            if product_category:
                product_category.woocommerce_product_cat = True
        else:
            product_category = product_category[0]  # Since it's a single result due to limit=1

        if not product_category:
            product_category = product_category_obj.create({"name": product_type, "woocommerce_product_cat": True})
        return product_category

    def convert_woocommerce_date_into_odoo_date_format(self, product_date):
        """
        This method used to convert product date into actual date time format
        :return date
        """
        if not product_date:
            return False
        woocommerce_product_date = parser.parse(product_date).astimezone(utc).strftime("%Y-%m-%d %H:%M:%S")
        return woocommerce_product_date

    def create_or_update_product_listing_items(self, product_data, product_listing, instance, product_queue_line,
                                               log_id, api_url):
        """Fetch WooCommerce variations and create/update product listing items."""

        product_listing_item_obj = self.env['woocommerce.product.listing.item']

        # Call WooCommerce Variants API
        if api_url:
            variant_api_url = api_url
        else:
            variant_api_url = "{0}/wp-json/wc/v3/products/{1}/variations".format(
                instance.woocommerce_url,
                product_data.get('id')
            )
        params = "per_page=100"
        response_status, response_data, next_page_link = instance.woocommerce_api_calling_process("GET",
                                                                                                  variant_api_url,
                                                                                                  False, params)
        if not response_status or not isinstance(response_data, list):
            return
        for wc_variant in response_data:
            wc_variant_id = wc_variant.get('id')
            wc_sku = wc_variant.get('sku') or False
            wc_price = wc_variant.get('price') or 0.0
            if not wc_sku:
                message = "Product %s have no sku having variant id %s." % (wc_variant.get('name'), wc_variant_id)
                _logger.info(message)
                self.env['woocommerce.log.line'].with_context(
                    for_variant_line=product_queue_line).generate_woocommerce_process_line('product', 'import',
                                                                                           instance,
                                                                                           message, False, False,
                                                                                           log_id,
                                                                                           True)
                queue = product_queue_line.woocommerce_product_queue_id if product_queue_line.woocommerce_product_queue_id else instance
                activity_vals = {
                    'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
                    'res_model_id': self.env['ir.model']._get_id(queue._name),
                    'res_id': queue.id,
                    'summary': "WooCommerce Product Queue Process Error!",
                    'note': message,
                    'user_id': self.woocommerce_instance_id.responsible_user_id.id if self.woocommerce_instance_id.responsible_user_id else self.env.user.id
                }
                self.env['mail.activity'].sudo().create(activity_vals)
                if product_queue_line:
                    product_queue_line.state = 'failed'
                continue
            listing_item = product_listing_item_obj.search([
                ('woocommerce_product_variant_id', '=', wc_variant_id),
                ('woocommerce_product_listing_id', '=', product_listing.id)
            ], limit=1)

            vals = {
                'woocommerce_product_listing_id': product_listing.id,
                'woocommerce_product_variant_id': wc_variant_id,
                'name': wc_variant.get('name'),
                'product_sku': wc_sku,
                'woocommerce_instance_id': instance.id,
                'product_id': False,
                'exported_in_woocommerce': True
            }
            if listing_item:
                listing_item.write(vals)
            else:
                product_listing_item_obj.create(vals)
        if next_page_link:
            self.create_or_update_product_listing_items(
                product_data, product_listing, instance, product_queue_line, log_id, api_url=next_page_link
            )
        return response_status, response_data

    def sync_product_image_from_woocommerce(self, instance, product_listing, product_data):
        """
        Sync WooCommerce product & variant images into Odoo.
        - Store in custom image model
        - Update product template and product.product images
        - Multiple images: first -> image_1920, rest -> product_template_image_ids / product_variant_image_ids
        """
        woocommerce_image_model = self.env['woocommerce.product.image']
        listing_item_model = self.env['woocommerce.product.listing.item']

        # ============ STEP 1: SYNC MAIN PRODUCT IMAGES ============
        template_first_done = False
        for image in product_data.get('images', []):
            image_url = image.get('src')
            if not image_url:
                continue

            wc_image_id = image.get('id')
            try:
                image_datas = base64.b64encode(
                    requests.get(image_url, verify=False, timeout=30).content
                )
            except Exception:
                continue

            listing_image_id = woocommerce_image_model.search(
                [('woocommerce_image_id', '=', wc_image_id)], limit=1
            )
            vals = {
                'name': product_listing.name,
                'woocommerce_image_id': wc_image_id,
                'image': image_datas,
                'woocommerce_listing_id': product_listing.id,
                'listing_item_ids': [(6, 0, [])],  # template image, no variants
            }

            if listing_image_id:
                listing_image_id.write(vals)
            else:
                woocommerce_image_model.create(vals)

            # Update Odoo product.template
            if not template_first_done:
                product_listing.product_tmpl_id.image_1920 = image_datas
                template_first_done = True
            else:
                product_listing.product_tmpl_id.product_template_image_ids = [(0, 0, {
                    'name': image.get('name') or product_listing.name,
                    'image_1920': image_datas,
                })]

        # ============ STEP 2: FETCH VARIANTS ============
        variant_response_data = self.fetch_woocommerce_variants(
            instance, product_data, listing_item_model
        )

        # ============ STEP 3: SYNC VARIANT IMAGES ============
        for variant in variant_response_data:
            variant_id = variant.get('id')

            # Collect images from all possible sources
            variant_images = []

            # Main single image (default WooCommerce)
            if variant.get('image'):
                variant_images.append(variant['image'])

            # Standard WooCommerce images array
            if variant.get('images'):
                variant_images.extend(variant.get('images'))

            # WooCommerce Additional Variation Images plugin
            if variant.get('woo_variation_gallery_images'):
                variant_images.extend(variant.get('woo_variation_gallery_images'))

            if not variant_images:
                continue

            # Find corresponding listing item (mapped to product.product)
            listing_item = listing_item_model.search([
                ('woocommerce_instance_id', '=', instance.id),
                ('woocommerce_product_variant_id', '=', variant_id)
            ], limit=1)

            if not listing_item or not listing_item.product_id:
                continue

            product_variant = listing_item.product_id
            first_done = False

            for image in variant_images:
                image_url = image.get('src')
                if not image_url:
                    continue

                wc_image_id = image.get('id')
                try:
                    image_datas = base64.b64encode(
                        requests.get(image_url, verify=False, timeout=30).content
                    )
                except Exception:
                    continue

                # Check if image already exists in our DB
                listing_image_id = woocommerce_image_model.search(
                    [('woocommerce_image_id', '=', wc_image_id)], limit=1
                )

                vals = {
                    'name': product_listing.name,
                    'woocommerce_image_id': wc_image_id,
                    # 'sequence': image.get('position') or 0,
                    'image': image_datas,
                    'woocommerce_listing_id': product_listing.id,
                    'listing_item_ids': [(6, 0, listing_item.ids)],
                }

                if listing_image_id:
                    listing_image_id.write(vals)
                else:
                    woocommerce_image_model.create(vals)

                # Update Odoo product.product
                if not first_done:
                    product_variant.image_1920 = image_datas
                    first_done = True
                else:
                    product_variant.product_variant_image_ids = [(0, 0, {
                        'name': image.get('name') or product_variant.display_name,
                        'image_1920': image_datas,
                    })]

    def woocommerce_create_products(self, product_queue_line, instance, log_id, order_line_product_listing_id=False):
        """
        Main entry point to create/update WooCommerce products in Odoo.
        """
        # Step 1: Get Product Data
        product_data = self.get_woocommerce_product_data(instance, product_queue_line, order_line_product_listing_id)
        if not product_data:
            product_queue_line.state = 'failed'
            product_queue_line.number_of_fails += 1
            error_msg = "WooCommerce product data not found"
            self.env['woocommerce.log.line'].with_context(
                for_variant_line=product_queue_line
            ).generate_woocommerce_process_line(
                'product', 'import', instance, error_msg, False, error_msg, log_id, True
            )
            queue = product_queue_line.woocommerce_product_queue_id if product_queue_line else instance
            activity_vals = {
                'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
                'res_model_id': self.env['ir.model']._get_id(queue._name),
                'res_id': queue.id,
                'summary': "WooCommerce Product Queue Process Error!",
                'note': error_msg,
                'user_id': self.woocommerce_instance_id.responsible_user_id.id if self.woocommerce_instance_id.responsible_user_id else self.env.user.id
            }
            self.env['mail.activity'].sudo().create(activity_vals)
            return False

        product_type = product_data.get('type')
        parent_sku = product_data.get('sku')

        # ✅ RULES IMPLEMENTED:
        # ✅ Simple product → MUST have SKU
        # ✅ Variable product → Parent SKU optional; variants will be checked later
        if product_type == "simple" and not parent_sku:
            product_queue_line.state = 'failed'
            product_queue_line.number_of_fails += 1
            error_msg = "Simple product skipped because SKU is missing"
            self.env['woocommerce.log.line'].with_context(
                for_variant_line=product_queue_line
            ).generate_woocommerce_process_line(
                'product', 'import', instance, error_msg, False, error_msg, log_id, True
            )
            return False

        # ✅ For variable product: allow no parent SKU
        # ✅ But ensure at least ONE variant has SKU later (handled in listing items)
        if product_type == "variable":
            # Check if ANY variant has SKU
            variant_api_url = f"{instance.woocommerce_url}/wp-json/wc/v3/products/{product_data.get('id')}/variations"
            response_status, variant_list, next_page_link = instance.woocommerce_api_calling_process(
                "GET", variant_api_url, False, "per_page=100"
            )

            # If API fails, fallback to skip
            if not response_status or not isinstance(variant_list, list):
                product_queue_line.state = 'failed'
                product_queue_line.number_of_fails += 1
                error_msg = "Unable to fetch variant details for variable product."
                self.env['woocommerce.log.line'].with_context(
                    for_variant_line=product_queue_line
                ).generate_woocommerce_process_line(
                    'product', 'import', instance, error_msg, False, error_msg, log_id, True
                )
                queue = product_queue_line.woocommerce_product_queue_id if product_queue_line else instance
                activity_vals = {
                    'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
                    'res_model_id': self.env['ir.model']._get_id(queue._name),
                    'res_id': queue.id,
                    'summary': "WooCommerce Product Queue Process Error!",
                    'note': error_msg,
                    'user_id': self.woocommerce_instance_id.responsible_user_id.id if self.woocommerce_instance_id.responsible_user_id else self.env.user.id
                }
                self.env['mail.activity'].sudo().create(activity_vals)
                return False

            # ✅ Now correctly check variant SKUs
            any_variant_has_sku = any(v.get("sku") for v in variant_list if isinstance(v, dict))

            if not any_variant_has_sku:
                product_queue_line.state = 'failed'
                product_queue_line.number_of_fails += 1
                error_msg = "Skipping variable product because none of its variants have SKU."
                self.env['woocommerce.log.line'].with_context(
                    for_variant_line=product_queue_line
                ).generate_woocommerce_process_line(
                    'product', 'import', instance, error_msg, False, error_msg, log_id, True
                )
                queue = product_queue_line.woocommerce_product_queue_id if product_queue_line else instance
                activity_vals = {
                    'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
                    'res_model_id': self.env['ir.model']._get_id(queue._name),
                    'res_id': queue.id,
                    'summary': "WooCommerce Product Queue Process Error!",
                    'note': error_msg,
                    'user_id': self.woocommerce_instance_id.responsible_user_id.id if self.woocommerce_instance_id.responsible_user_id else self.env.user.id
                }
                self.env['mail.activity'].sudo().create(activity_vals)
                return False

        # Step 2: Find/Create Product Listing and listing item
        product_category = self.get_odoo_product_category(
            product_data.get('categories')[0].get('name') if product_data.get('categories') else "Uncategorized"
        )
        woocommerce_product_listing = self.create_or_update_product_listing(product_data, product_category, instance,
                                                                            product_queue_line)
        product_variant_response_status, product_variant_response_data = self.create_or_update_product_listing_items(
            product_data, woocommerce_product_listing, instance, product_queue_line, log_id, api_url=False)

        # Step 3: Find/Create Product Template
        product_template = False
        if product_variant_response_status and instance.woocommerce_create_product_if_not_found:
            product_template = self.create_or_update_product_template(product_data, product_category, instance,
                                                                      product_variant_response_data)
            if product_template:
                woocommerce_product_listing.product_tmpl_id = product_template.id
            # # Step 4: Handle Variable Products
            if product_data.get('type') == 'variable':
                self.sync_variable_product(product_data, product_template, woocommerce_product_listing, instance,
                                           log_id, product_queue_line)
            # Image sync process
            if woocommerce_product_listing and instance.is_sync_wc_images:
                self.sync_product_image_from_woocommerce(instance, woocommerce_product_listing, product_data)

        # Step 4: Create Listing Item for Simple Product
        if product_type == 'simple' and product_template:
            listing_item_obj = self.env['woocommerce.product.listing.item']
            variant = product_template.product_variant_id

            existing_item = listing_item_obj.search([
                ('woocommerce_instance_id', '=', instance.id),
                ('woocommerce_product_variant_id', '=', product_data.get('id')),
                ('product_id', '=', variant.id),
            ], limit=1)

            if not existing_item:
                listing_item_obj.create({
                    'name': product_data.get('name'),
                    'product_id': variant.id,
                    'product_sku': product_data.get('sku'),
                    'woocommerce_product_variant_id': product_data.get('id'),  # Simple = same ID
                    'woocommerce_instance_id': instance.id,
                    'woocommerce_product_listing_id': woocommerce_product_listing.id,
                    'exported_in_woocommerce': True,
                })

        if product_queue_line and woocommerce_product_listing and not woocommerce_product_listing.product_data_queue_id:
            woocommerce_product_listing.product_data_queue_id = product_queue_line.woocommerce_product_queue_id

        # Step 5: Mark Queue Completed
        self.log_and_finalize_queue(product_queue_line, instance, woocommerce_product_listing, product_template,
                                    product_data, log_id)

        return woocommerce_product_listing

    # Helper Methods

    def get_woocommerce_product_data(self, instance, product_queue_line, product_listing_id=False):
        """
        Fetch product data either from queue or directly from WooCommerce API.
        """
        try:
            if product_listing_id:
                api_url = f"{instance.woocommerce_url}/wp-json/wc/v3/products/{product_listing_id}"
                response_status, response_data, next_page_link = instance.woocommerce_api_calling_process("GET",
                                                                                                          api_url)
                return response_data if response_status else False
            return eval(product_queue_line.product_data_to_process)
        except Exception as e:
            raise ValidationError(f"Failed to fetch WooCommerce product data: {e}")

    def create_or_update_product_listing(self, product_data, product_category, instance, product_queue_line=False):
        """
        Create or update woocommerce product listing, and link the product template
        only if create_product_if_not_found is True or template already exists.
        """
        listing = self.search([('woocommerce_product_id', '=', product_data.get("id"))], limit=1)

        # ✅ Ensure queue line is valid
        if product_queue_line and not product_queue_line.exists():
            product_queue_line = False

        woocommerce_tag_obj = self.env["woocommerce.product.tags"]
        tag_ids = []
        sequence = 0

        def convert_date(key):
            return self.convert_woocommerce_date_into_odoo_date_format(product_data.get(key))

        # website_published = "unpublished"
        # if product_data.get('status'):
        #     website_published = product_data.get("status")

        if product_data.get("tags"):
            for tag in product_data.get("tags"):
                tags_id = tag.get('id')
                tags_name = tag.get('name')
                slug = tag.get('slug')
                woocommerce_tag = woocommerce_tag_obj.search([("name", "=", tags_name)], order='sequence desc', limit=1)
                if not woocommerce_tag:
                    max_sequence = woocommerce_tag.sequence if woocommerce_tag else 0
                    sequence = max_sequence + 1
                    woocommerce_tag = self.env['woocommerce.product.tags'].create(
                        {'name': tags_name, 'code': tags_id, 'instance_id': instance.id,
                         'company_id': instance.company_id.id, 'slug': slug, "sequence": sequence})
                tag_ids.append(woocommerce_tag.id)

        product_listing_vals = {
            "name": product_data.get("name"),
            "description": product_data.get("description"),
            "woocommerce_product_id": product_data.get("id"),
            "woocommerce_instance_id": instance.id,
            "product_catg_id": product_category.id,
            "exported_in_woocommerce": True,
            "woocommerce_default_code": product_data.get('sku'),
            "tag_ids": tag_ids
        }
        if not listing:
            listing = self.create(product_listing_vals)
        else:
            listing.write(product_listing_vals)
        price = float(product_data.get('price') or 0.0)
        if product_data.get("type") == "simple":
            instance.woocommerce_price_list_id.set_woocommerce_product_price(
                listing.product_tmpl_id.product_variant_id.id, price
            )
        return listing

    def create_or_update_product_template(self, product_data, product_category, instance,
                                          product_variant_response_data):
        """
        Find or create product.template for WooCommerce product.
        Priority:
          1) Search variant SKU in product.product → reuse its template
          2) Else search product.template by variant SKU
          3) Else create new template with first variant SKU
        """
        product_template_obj = self.env['product.template']
        product_product_obj = self.env['product.product']

        manage_stock = bool(product_data.get('manage_stock'))

        # --- Step 0: Get first available variant SKU ---
        product_variant_sku = False
        for product_variant in product_variant_response_data or []:
            if product_variant.get("sku"):
                product_variant_sku = product_variant.get("sku")
                if product_variant_sku:
                    product_variant = product_product_obj.search([('default_code', '=', product_variant_sku)], limit=1)
                    if product_variant:
                        product_variant_sku = product_variant.default_code
                        break  # only first valid SKU

        if not product_variant_sku:
            # fallback: if no SKU in variant response, use main product_data SKU
            product_variant_sku = product_data.get("sku")

        # --- Step 1: Search in product.product (variant level) ---
        variant = False
        if product_variant_sku:
            variant = product_product_obj.search([('default_code', '=', product_variant_sku)], limit=1)

        if variant:
            template = variant.product_tmpl_id
            template.write({
                'name': product_data.get('name'),
                'description': product_data.get('description'),
                'type': 'consu',
                'categ_id': product_category.id,
            })
            return template

        # --- Step 2: Search in product.template directly ---
        template = False
        if product_variant_sku:
            template = product_template_obj.search([('default_code', '=', product_data.get('sku'))], limit=1)
        # if not template:
        #     template = product_template_obj.search([('name', '=', product_data.get('name'))], limit=1)
        if template:
            template.write({
                'name': product_data.get('name'),
                'type': 'consu',
                'description': product_data.get('description'),
                'categ_id': product_category.id,
                'default_code': product_data.get('sku'),
            })
            return template

        # --- Step 3: Create new template ---
        vals = {
            'name': product_data.get('name'),
            'type': 'consu',
            'description': product_data.get('description'),
            'categ_id': product_category.id,
            'default_code': product_data.get('sku'),
        }
        template = product_template_obj.create(vals)

        if manage_stock:
            template.write({'is_storable': True, 'tracking': 'none'})

        return template

    def sync_template_attributes(self, product_data, product_template):
        """
        Sync attributes from WooCommerce to the Odoo product template.
        Returns the mapping of attribute names to value ids.
        """
        product_attribute_obj = self.env['product.attribute']
        product_attribute_value_obj = self.env['product.attribute.value']
        product_template_attribute_line_obj = self.env['product.template.attribute.line']

        attribute_value_map = {}

        for attribute in product_data.get('attributes', []):
            attr_name = attribute.get('name')
            attr_values = attribute.get('options', [])
            if not attr_name or not attr_values:
                continue

            product_attribute = product_attribute_obj.search([('name', '=', attr_name)], limit=1)
            if not product_attribute:
                product_attribute = product_attribute_obj.create({'name': attr_name})

            value_ids = []
            for val_name in attr_values:
                value = product_attribute_value_obj.search([
                    ('name', '=', val_name),
                    ('attribute_id', '=', product_attribute.id)
                ], limit=1)
                if not value:
                    value = product_attribute_value_obj.create({
                        'name': val_name,
                        'attribute_id': product_attribute.id
                    })
                value_ids.append(value.id)

            # Update or create template attribute line
            line = product_template_attribute_line_obj.search([
                ('product_tmpl_id', '=', product_template.id),
                ('attribute_id', '=', product_attribute.id)
            ], limit=1)

            if line:
                for val_id in value_ids:
                    if val_id not in line.value_ids.ids:
                        line.write({'value_ids': [(4, val_id)]})
            else:
                product_template_attribute_line_obj.create({
                    'product_tmpl_id': product_template.id,
                    'attribute_id': product_attribute.id,
                    'value_ids': [(6, 0, value_ids)]
                })

            attribute_value_map[attr_name] = value_ids

        return attribute_value_map

    def fetch_woocommerce_variants(self, instance, product_data, product_listing_item_obj):
        """
        Fetch all variants for a WooCommerce product via API.
        Returns a list of variant dicts.
        """
        product_variant_response_data = []
        variant_api_url = "{0}/wp-json/wc/v3/products/{1}/variations".format(
            instance.woocommerce_url,
            product_data.get('id')
        )

        while variant_api_url:
            params = "per_page=100"
            response_status, response_data, next_page_link = instance.woocommerce_api_calling_process("GET",
                                                                                                      variant_api_url,
                                                                                                      False, params)
            if not response_status or not response_data:
                break
            product_variant_response_data.extend(response_data)  # to avoid list of list we use extend not append
            variant_api_url = next_page_link

        _logger.info("Product Variant Response Data List ::: {}".format(product_variant_response_data))
        return product_variant_response_data

    def process_woocommerce_variant(self, variation, product_template, product_listing, instance, log_id,
                                    product_queue_line):
        """
        Create or update a variant in Odoo based on WooCommerce variant data,
        and update product listing item & price.
        """
        product_attribute_obj = self.env['product.attribute']
        product_attribute_value_obj = self.env['product.attribute.value']
        product_template_attribute_line_obj = self.env['product.template.attribute.line']
        product_template_attribute_value_obj = self.env['product.template.attribute.value']
        product_product_obj = self.env['product.product']
        product_listing_item_obj = self.env['woocommerce.product.listing.item']

        sku = str(variation.get('sku') or '').strip()
        variant_id = variation.get('id')
        if not sku:
            message = f"Product {variation.get('name')} has no SKU (variant id {variant_id})"
            _logger.info(message)
            self.env['woocommerce.log.line'].with_context(
                for_variant_line=product_queue_line
            ).generate_woocommerce_process_line('product', 'import', instance, message, False, False, log_id, True)
            queue = product_queue_line.woocommerce_product_queue_id if product_queue_line else instance
            activity_vals = {
                'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
                'res_model_id': self.env['ir.model']._get_id(queue._name),
                'res_id': queue.id,
                'summary': "WooCommerce Product Queue Process Error!",
                'note': message,
                'user_id': self.woocommerce_instance_id.responsible_user_id.id if self.woocommerce_instance_id.responsible_user_id else self.env.user.id
            }
            self.env['mail.activity'].sudo().create(activity_vals)
            return

        price = float(variation.get('price') or 0.0)
        combination_values = []

        for attr in variation.get('attributes', []):
            attr_name = attr.get('name')
            attr_value = attr.get('option')
            if not attr_name or not attr_value:
                continue

            product_attribute = product_attribute_obj.search([('name', '=', attr_name)], limit=1)
            if not product_attribute:
                product_attribute = product_attribute_obj.create({'name': attr_name})

            value = product_attribute_value_obj.search([
                ('name', '=', attr_value),
                ('attribute_id', '=', product_attribute.id)
            ], limit=1)
            if not value:
                value = product_attribute_value_obj.create({
                    'name': attr_value,
                    'attribute_id': product_attribute.id
                })

            line = product_template_attribute_line_obj.search([
                ('product_tmpl_id', '=', product_template.id),
                ('attribute_id', '=', product_attribute.id)
            ], limit=1)
            if line and value.id not in line.value_ids.ids:
                line.write({'value_ids': [(4, value.id)]})
            elif not line:
                product_template_attribute_line_obj.create({
                    'product_tmpl_id': product_template.id,
                    'attribute_id': product_attribute.id,
                    'value_ids': [(6, 0, [value.id])]
                })

            ptav = product_template_attribute_value_obj.search([
                ('product_tmpl_id', '=', product_template.id),
                ('attribute_id', '=', product_attribute.id),
                ('product_attribute_value_id', '=', value.id)
            ], limit=1)
            if ptav:
                combination_values.append(ptav.id)

        # Sort to ensure consistent ordering for comparison
        combination_values = sorted(combination_values)

        # Find or create variant
        domain = [('product_tmpl_id', '=', product_template.id)]
        for ptav_id in combination_values:
            domain.append(('product_template_attribute_value_ids', 'in', [ptav_id]))

        variant = product_product_obj.search(domain, limit=1)
        if variant:
            variant.write({'default_code': sku})
        elif combination_values:
            variant = product_product_obj.create({
                'product_tmpl_id': product_template.id,
                'product_template_attribute_value_ids': [(6, 0, combination_values)],
                'default_code': sku,
            })

        # Update listing item and price
        if product_listing and variant:
            listing_item = product_listing_item_obj.search([
                ('woocommerce_product_listing_id', '=', product_listing.id),
                ('woocommerce_product_variant_id', '=', variant_id)
            ], limit=1)

            if listing_item:
                listing_item.write({
                    'product_id': variant.id,
                    'product_sku': sku,
                })

            # Always set price in Woo price list
            instance.woocommerce_price_list_id.set_woocommerce_product_price(
                variant.id, price
            )
        else:
            _logger.warning(f"[Woo] Variant with SKU '{sku}' could not be matched or created.")

    def sync_variable_product(self, product_data, product_template, product_listing, instance, log_id,
                              product_queue_line):
        if product_listing and not product_listing.product_tmpl_id:
            product_listing.product_tmpl_id = product_template.id

        # Using below method we can set or update attributes
        self.sync_template_attributes(product_data, product_template)

        # using this method for safety purpose we create all product variant automatically - odoo base method
        product_template._create_variant_ids()
        product_variant_response_data = self.fetch_woocommerce_variants(instance, product_data,
                                                                        self.env['woocommerce.product.listing.item'])

        for variation in product_variant_response_data:
            self.process_woocommerce_variant(variation, product_template, product_listing, instance, log_id,
                                             product_queue_line)

    def log_and_finalize_queue(self, product_queue_line, instance, product_listing, product_template, product_data,
                               log_id):
        """
        Mark queue line as complete and log success message.
        """
        if product_queue_line:
            product_queue_line.state = "completed"
            msg = f"Product => {product_listing.name} imported successfully with template {product_template.name if product_template else ''}"
            self.env['woocommerce.log.line'].with_context(
                for_variant_line=product_queue_line).generate_woocommerce_process_line(
                'product', 'import', instance, msg, False, product_data, log_id, False
            )
            self._cr.commit()


class ProductCategory(models.Model):
    _inherit = "product.category"
    _description = "Product Category"

    woocommerce_product_cat = fields.Boolean(string="Woocommerce Product Category?",
                                             help="if True it means it is a Woocommerce category", default=False)
