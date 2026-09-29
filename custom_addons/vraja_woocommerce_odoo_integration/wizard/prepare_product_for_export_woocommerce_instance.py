import requests
import base64
import json
from odoo import fields, models
from odoo.exceptions import ValidationError
from odoo.tools.mimetypes import guess_mimetype
from ..upload_image import upload_image


class PrepareProductForExportWoocommerceInstance(models.TransientModel):
    _name = "prepare.product.for.export.woocommerce.instance"
    _description = "Export Product to WooCommerce Wizard"

    set_price = fields.Boolean(string="Set Price")
    # set_image = fields.Boolean(string="Set Image")
    woocommerce_instance_id = fields.Many2one(
        'woocommerce.instance.integration', string="WooCommerce Instance", required=True
    )

    # MAIN EXPORT ENTRY
    def prepare_product_for_export_woocommerce_instance(self):
        """Export or update products and their variants to WooCommerce.

        Modes:
        - product.template selection: export template + all variants
        - product.product selection: export parent template once + only selected variants
        """
        instance = self.woocommerce_instance_id
        log_id = self.env["woocommerce.log"].generate_woocommerce_logs(
            "product", "export", instance, "WooCommerce Product Export Started"
        )

        listing_model = self.env["woocommerce.product.listing"]
        variant_model = self.env["woocommerce.product.listing.item"]

        no_sku_products = []
        no_sku_variants = []

        # Build mapping template -> variants to export (None means all variants)
        active_model = self.env.context.get("active_model")
        active_ids = self.env.context.get("active_ids", []) or []
        template_variant_map = {}

        if active_model == "product.template":
            templates = self.env["product.template"].browse(active_ids)
            for tmpl in templates:
                template_variant_map[tmpl] = None  # None -> export all variants for this template
        elif active_model == "product.product":
            variants = self.env["product.product"].browse(active_ids)
            for var in variants:
                tmpl = var.product_tmpl_id
                if tmpl not in template_variant_map:
                    template_variant_map[tmpl] = self.env["product.product"]
                template_variant_map[tmpl] |= var
        else:
            # fallback to template behavior if not provided
            templates = self.env["product.template"].browse(active_ids)
            for tmpl in templates:
                template_variant_map[tmpl] = None

        # Iterate each template and export only desired variants
        for product, selected_variants in template_variant_map.items():
            # Validate SKUs depending on mode:
            if selected_variants is None:
                # template mode: validate entire template (original behavior)
                if not self._validate_product_sku(product, no_sku_products, no_sku_variants, log_id, instance):
                    continue
            else:
                # variant-mode: validate selected variants or template default for simple product
                if not product.attribute_line_ids:
                    # simple template (no variants) selected by variant mode -> require template.default_code
                    if not product.default_code:
                        no_sku_products.append(product.name)
                        self._log(instance, log_id, f"Simple product '{product.name}' has no SKU — skipped.",
                                  error=True)
                        activity_vals = {
                            'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
                            'res_model_id': self.env['ir.model']._get_id(product._name),
                            'res_id': product.id,
                            'summary': "WooCommerce Export Product Error!",
                            'note': f"Simple product '{product.name}' has no SKU — skipped.",
                            'user_id': instance.responsible_user_id.id if instance.responsible_user_id else self.env.user.id
                        }
                        self.env['mail.activity'].sudo().create(activity_vals)
                        continue
                else:
                    # ensure at least one selected variant has SKU
                    missing = selected_variants.filtered(lambda v: not v.default_code)
                    if len(missing) == len(selected_variants):
                        no_sku_products.append(product.name)
                        self._log(instance, log_id,
                                  f"All selected variants for '{product.name}' are missing SKUs — skipped.",
                                  error=True)
                        activity_vals = {
                            'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
                            'res_model_id': self.env['ir.model']._get_id(product._name),
                            'res_id': product.id,
                            'summary': "WooCommerce Export Product Error!",
                            'note': f"All selected variants for '{product.name}' are missing SKUs — skipped.",
                            'user_id': instance.responsible_user_id.id if instance.responsible_user_id else self.env.user.id
                        }
                        self.env['mail.activity'].sudo().create(activity_vals)
                        continue
                    if missing:
                        names = missing.mapped("display_name")
                        no_sku_variants.extend(names)
                        self._log(instance, log_id,
                                  f"Selected variants for '{product.name}' missing SKUs: {', '.join(names)}")

            # Ensure listing exists and mirror template fields
            wc_product = listing_model.search([
                ("product_tmpl_id", "=", product.id),
                ("woocommerce_instance_id", "=", instance.id)
            ], limit=1)

            listing_vals = {
                "product_tmpl_id": product.id,
                "woocommerce_instance_id": instance.id,
                "woocommerce_default_code": product.default_code or "",
                "name": product.name or "",
                "product_catg_id": product.categ_id.id or False,
                "description": product.description_sale or product.description or "",
                # preserve exported flag until API confirms success; keep current if present
                "exported_in_woocommerce": bool(wc_product and wc_product.exported_in_woocommerce),
                "is_published": wc_product.is_published if wc_product else True,
            }

            if not wc_product:
                wc_product = listing_model.create(listing_vals)
                self._log(instance, log_id, f"Local listing created for '{product.name}'")
            else:
                wc_product.write(listing_vals)
                self._log(instance, log_id, f"Local listing updated for '{product.name}'")

            # Export or update main product on WooCommerce (parent product)
            exported_ok = self._export_main_product_to_wc(product, wc_product, instance, log_id)
            if not exported_ok:
                # If parent product couldn't be created/updated, skip variants
                continue

            # Decide which variants to sync/export
            if selected_variants is None:
                # template mode -> all variants
                variants_to_handle = product.product_variant_ids
            else:
                # variant selection mode -> only selected variants
                variants_to_handle = selected_variants

            # If template has no variants (simple product) -> do not create listing items or variations
            if not product.attribute_line_ids or len(product.product_variant_ids) <= 1:
                # simple product: nothing to do for variant listing items
                self._log(instance, log_id, f"'{product.name}' is simple product - no variant items created.")
                continue

            # Sync local listing items (create/update) only for variants_to_handle that have SKU
            self._sync_local_variants(product, wc_product, variant_model, no_sku_variants, log_id, instance,
                                      selected_variants=variants_to_handle)

            # Export only the variants_to_handle that have SKUs
            variants_with_sku = variants_to_handle.filtered(lambda v: v.default_code)
            if variants_with_sku:
                self._export_variants_to_wc(product, wc_product, variant_model, instance, log_id, no_sku_variants,
                                            selected_variants=variants_with_sku)
            else:
                self._log(instance, log_id, f"No variants with SKU to export for '{product.name}'.")

        self.env.cr.commit()
        self._raise_export_errors(no_sku_products, no_sku_variants)
        return True

    # SKU VALIDATION (unchanged)
    def _validate_product_sku(self, product, no_sku_products, no_sku_variants, log_id, instance):
        """
        Validate SKUs before exporting.
        - Simple product: requires template.default_code
        - Variant product: at least one variant must have a SKU (we still accept partial)
        """
        # Simple product
        if not product.attribute_line_ids:
            if not product.default_code:
                no_sku_products.append(product.name)
                self._log(instance, log_id, f"Simple product '{product.name}' has no SKU — skipped.", error=True)
                activity_vals = {
                    'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
                    'res_model_id': self.env['ir.model']._get_id(product._name),
                    'res_id': product.id,
                    'summary': "WooCommerce Export Product Error!",
                    'note': f"Simple product '{product.name}' has no SKU — skipped.",
                    'user_id': instance.responsible_user_id.id if instance.responsible_user_id else self.env.user.id
                }
                self.env['mail.activity'].sudo().create(activity_vals)
                return False
            return True

        # Product has variants
        variants = product.product_variant_ids
        missing = variants.filtered(lambda v: not v.default_code)
        if len(missing) == len(variants):
            # All variants missing SKUs -> skip entire product
            no_sku_products.append(product.name)
            self._log(instance, log_id, f"All variants for '{product.name}' are missing SKUs — skipped.", error=True)
            activity_vals = {
                'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
                'res_model_id': self.env['ir.model']._get_id(product._name),
                'res_id': product.id,
                'summary': "WooCommerce Export Product Error!",
                'note': f"All variants for '{product.name}' are missing SKUs — skipped.",
                'user_id': instance.responsible_user_id.id if instance.responsible_user_id else self.env.user.id
            }
            self.env['mail.activity'].sudo().create(activity_vals)
            return False

        if missing:
            # Partial missing: log and record variant names (but proceed)
            missing_names = missing.mapped("display_name")
            no_sku_variants.extend(missing_names)
            self._log(instance, log_id,
                      f"Product '{product.name}' has variants missing SKUs: {', '.join(missing_names)}")
        return True

    # EXPORT MAIN PRODUCT (create/update on WooCommerce)
    def _export_main_product_to_wc(self, product, wc_product, instance, log_id):
        """
        Create or update the main product in WooCommerce.
        Writes the returned WooCommerce product id into wc_product.woocommerce_product_id.
        Returns True on success, False on failure.
        """
        base_api = f"{instance.woocommerce_url}/wp-json/wc/v3/products"
        is_variable = len(product.product_variant_ids) > 1
        payload = self._prepare_wc_product_payload(product, wc_product, is_variable)

        woocommerce_image_model = self.env['woocommerce.product.image']
        # Decide create or update
        if wc_product.woocommerce_product_id:
            api_url = f"{base_api}/{wc_product.woocommerce_product_id}"
            method = "POST"
            action = "update"
        else:
            api_url = base_api
            method = "POST"
            action = "create"

        try:
            status, data, _ = instance.woocommerce_api_calling_process(method, api_url, json.dumps(payload),
                                                                       "per_page=100")
            # normalize response
            if isinstance(data, str):
                try:
                    data = json.loads(data or "{}")
                except Exception:
                    data = {}
            if status and isinstance(data, dict) and data.get("id"):
                # Update listing fields locally with API response + template mirror
                wc_product.write({
                    "woocommerce_product_id": str(data.get("id")),
                    "exported_in_woocommerce": True,
                    "woocommerce_default_code": product.default_code or "",
                    "name": product.name or "",
                    "product_catg_id": product.categ_id.id or False,
                    "description": product.description_sale or product.description or "",
                    "last_sync_date": fields.Datetime.now(),
                    "is_published": bool(data.get("status") == "publish") if data.get(
                        "status") is not None else wc_product.is_published,
                })
                for image in data.get("images", []):
                    url = image.get('src')
                    if not url:
                        continue
                    image_id = image.get('id')
                    image_datas = base64.b64encode(
                        requests.get(url, verify=False, timeout=30).content
                    )
                    listing_image_id = woocommerce_image_model.search(
                        [('woocommerce_image_id', '=', image_id)], limit=1
                    )
                    vals = {
                        'name': wc_product.name,
                        'woocommerce_image_id': image_id,
                        'image': image_datas,
                        'woocommerce_listing_id': wc_product.id,
                        'listing_item_ids': [(6, 0, [])],  # template image, no variants
                    }

                    if listing_image_id:
                        listing_image_id.write(vals)
                    else:
                        woocommerce_image_model.create(vals)

                self._log(instance, log_id,
                          f"Product '{product.name}' {action}d on WooCommerce (ID: {data.get('id')}).")
                return True
            else:
                self._log(instance, log_id, f"Failed to {action} product '{product.name}': {data}", error=True)
                activity_vals = {
                    'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
                    'res_model_id': self.env['ir.model']._get_id(product._name),
                    'res_id': product.id,
                    'summary': "WooCommerce Export Product Error!",
                    'note': f"Failed to {action} product '{product.name}': {data}",
                    'user_id': instance.responsible_user_id.id if instance.responsible_user_id else self.env.user.id
                }
                self.env['mail.activity'].sudo().create(activity_vals)
                return False
        except Exception as e:
            self._log(instance, log_id, f"Exception while trying to {action} product '{product.name}': {e}",
                      error=True)
            activity_vals = {
                'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
                'res_model_id': self.env['ir.model']._get_id(product._name),
                'res_id': product.id,
                'summary': "WooCommerce Export Product Error!",
                'note': f"Exception while trying to {action} product '{product.name}': {e}",
                'user_id': instance.responsible_user_id.id if instance.responsible_user_id else self.env.user.id
            }
            self.env['mail.activity'].sudo().create(activity_vals)
            return False

    # PREPARE PRODUCT PAYLOAD (unchanged)
    def _prepare_wc_product_payload(self, product, wc_product, is_variable=False):
        is_create = bool(wc_product.woocommerce_product_id)
        payload = {
            "name": product.name,
            "sku": product.default_code or "",
            "type": "variable" if is_variable else "simple",
            "description": product.description_sale or product.description or "",
        }
        if (self.set_price or not is_create) and product.list_price:
            payload["price"] = str(product.list_price)
            payload["regular_price"] = str(product.list_price or product.standard_price or "0.0")

        if self.woocommerce_instance_id.is_export_update_product_images:
            images = []
            if product.image_1920:
                mime_type = guess_mimetype(base64.b64decode(product.image_1920))
                record = upload_image.woocommerce_upload_image(self.woocommerce_instance_id, product.image_1920,
                                                               f"{product.name}-{product.id}", mime_type)
                images.append({'src': record.get('url', "")})
            if images:
                payload["images"] = images

        if is_variable:
            attrs = []
            for line in product.attribute_line_ids:
                attr_name = (line.attribute_id.name or "").strip()
                options = [(v.name or "").strip() for v in line.value_ids]
                if options:
                    attrs.append({
                        "name": attr_name,
                        "options": options,
                        "variation": len(options) > 1,
                        "visible": True,
                    })
            payload["attributes"] = attrs
        return payload

    # SYNC LOCAL VARIANT LISTING ITEMS (only for variants with SKU)
    def _sync_local_variants(self, product, wc_product, variant_model, no_sku_variants, log_id, instance,
                             selected_variants=None):
        """
        Ensure local variant listing items exist for each variant that has an SKU.
        If `selected_variants` provided, only operate on them.
        """
        if selected_variants is not None:
            variants = selected_variants
        else:
            variants = product.product_variant_ids

        if not variants:
            return

        for variant in variants:
            if not variant.default_code:
                continue

            vals = {
                "name": variant.display_name,
                "product_id": variant.id,
                "product_sku": variant.default_code or "",
                "woocommerce_product_listing_id": wc_product.id,
                "woocommerce_instance_id": instance.id,
                # exported_in_woocommerce left unchanged until variant export succeeds
                "exported_in_woocommerce": False,
            }

            try:
                vals["currency_id"] = self.env.company.currency_id.id
            except Exception:
                pass

            wc_variant = variant_model.search([
                ("product_id", "=", variant.id),
                ("woocommerce_product_listing_id", "=", wc_product.id)
            ], limit=1)
            if wc_variant:
                wc_variant.write(vals)
                self._log(instance, log_id, f"Local variant listing updated: {variant.display_name}")
            else:
                variant_model.create(vals)
                self._log(instance, log_id, f"Local variant listing created: {variant.display_name}")

    # EXPORT VARIANTS TO WOO
    def _export_variants_to_wc(self, product, wc_product, variant_model, instance, log_id, no_sku_variants,
                               selected_variants=None):
        """
        Export or update product variants to the WooCommerce product/{id}/variations endpoint.
        If selected_variants provided, only those are exported.
        """
        base_api = f"{instance.woocommerce_url}/wp-json/wc/v3/products"

        # Parent product in Woo must exist
        if not wc_product.woocommerce_product_id:
            self._log(instance, log_id,
                      f"Parent WooCommerce product missing for '{product.name}' — cannot export variants", error=True)
            activity_vals = {
                'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
                'res_model_id': self.env['ir.model']._get_id(product._name),
                'res_id': product.id,
                'summary': "WooCommerce Export Product Error!",
                'note': f"Parent WooCommerce product missing for '{product.name}' — cannot export variants",
                'user_id': instance.responsible_user_id.id if instance.responsible_user_id else self.env.user.id
            }
            self.env['mail.activity'].sudo().create(activity_vals)
            return

        variants = selected_variants if selected_variants is not None else product.product_variant_ids

        for variant in variants:
            if not variant.default_code:
                if variant.display_name not in no_sku_variants:
                    no_sku_variants.append(variant.display_name)
                self._log(instance, log_id, f"Skipping variant '{variant.display_name}' — no SKU.")
                continue

            # find or create local listing.item
            wc_variant = variant_model.search([
                ("product_id", "=", variant.id),
                ("woocommerce_product_listing_id", "=", wc_product.id)
            ], limit=1)

            if not wc_variant:
                wc_variant = variant_model.create({
                    "product_id": variant.id,
                    "woocommerce_product_listing_id": wc_product.id,
                    "product_sku": variant.default_code,
                    "exported_in_woocommerce": False,
                    "name": variant.display_name,
                    "woocommerce_instance_id": instance.id,
                })

            # If local listing item already has woocommerce_product_variant_id -> update on Woo
            # Otherwise attempt to create - but first check remote for duplicate SKU
            payload = self._prepare_wc_variant_payload(variant, wc_variant)

            action = "create"
            api_url = f"{base_api}/{wc_product.woocommerce_product_id}/variations"
            method = "POST"
            if wc_variant.woocommerce_product_variant_id:
                api_url = f"{api_url}/{wc_variant.woocommerce_product_variant_id}"
                action = "update"

            # Before creating a new variation, check remote for duplicate SKU
            if action == "create":
                try:
                    # Query products by SKU to detect any existing remote product/variation with same SKU
                    query_url = f"{base_api}"
                    params = f"sku={variant.default_code}"
                    status_search, data_search, _ = instance.woocommerce_api_calling_process("GET", query_url, None,
                                                                                             params)
                    # If API returned product(s) with same SKU, avoid creating duplicate variation
                    if status_search and data_search:
                        # data_search may be a list/dict depending on your instance helper; normalize
                        # If it's a list (common), take first match; if dict, turn into list
                        if isinstance(data_search, str):
                            try:
                                data_search = json.loads(data_search or "[]")
                            except Exception:
                                data_search = []
                        # If any remote product found with same SKU and its id != parent product id -> conflicting
                        found_conflict = False
                        found_for_parent = False
                        if isinstance(data_search, list):
                            for item in data_search:
                                try:
                                    remote_pid = int(item.get("id"))
                                except Exception:
                                    remote_pid = None
                                if remote_pid and str(remote_pid) != str(wc_product.woocommerce_product_id):
                                    found_conflict = True
                                elif remote_pid and str(remote_pid) == str(wc_product.woocommerce_product_id):
                                    found_for_parent = True
                        elif isinstance(data_search, dict):
                            # dict response - treat as found for parent if ids match
                            try:
                                remote_pid = int(data_search.get("id"))
                                if remote_pid and str(remote_pid) != str(wc_product.woocommerce_product_id):
                                    found_conflict = True
                                elif remote_pid and str(remote_pid) == str(wc_product.woocommerce_product_id):
                                    found_for_parent = True
                            except Exception:
                                pass

                        if found_conflict:
                            # Duplicate SKU exists on another product in remote store. Skip create and log error.
                            msg = f"Failed to create variant '{variant.display_name}': duplicate SKU exists in WooCommerce for SKU '{variant.default_code}'."
                            self._log(instance, log_id, msg, error=True)
                            continue
                        # If found_for_parent is True, remote product with the SKU belongs to same parent product.
                        # It's possible the variation already exists remotely; still proceed to create (Woo may reject),
                        # but since we couldn't find variation id, to avoid errors we attempt create and let API respond.
                except Exception as e:
                    # If SKU-checking fails for any reason, proceed cautiously to attempt create and rely on API error handling
                    self._log(instance, log_id, f"SKU-check failed for '{variant.display_name}': {e}", error=True)
                    activity_vals = {
                        'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
                        'res_model_id': self.env['ir.model']._get_id(product._name),
                        'res_id': product.id,
                        'summary': "WooCommerce Export Product Error!",
                        'note': f"SKU-check failed for '{variant.display_name}': {e}",
                        'user_id': instance.responsible_user_id.id if instance.responsible_user_id else self.env.user.id
                    }
                    self.env['mail.activity'].sudo().create(activity_vals)

            # Call WooCommerce API to create/update variation
            try:
                status, data, _ = instance.woocommerce_api_calling_process(method, api_url, json.dumps(payload),
                                                                           "per_page=100")
                if isinstance(data, str):
                    try:
                        data = json.loads(data or "{}")
                    except Exception:
                        data = {}
                if status and isinstance(data, dict) and data.get("id"):
                    wc_variant.write({
                        "woocommerce_product_variant_id": data.get("id"),
                        "exported_in_woocommerce": True,
                        "name": variant.display_name,
                        "product_sku": variant.default_code or "",
                    })
                    self._log(instance, log_id,
                              f"Variant '{variant.display_name}' {action}d (Woo ID: {data.get('id')}).")
                else:
                    # If API returned an error, log it and continue
                    self._log(instance, log_id, f"Failed to {action} variant '{variant.display_name}': {data}",
                              error=True)
                    activity_vals = {
                        'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
                        'res_model_id': self.env['ir.model']._get_id(product._name),
                        'res_id': product.id,
                        'summary': "WooCommerce Export Product Error!",
                        'note': f"Failed to {action} variant '{variant.display_name}': {data}",
                        'user_id': instance.responsible_user_id.id if instance.responsible_user_id else self.env.user.id
                    }
                    self.env['mail.activity'].sudo().create(activity_vals)
            except Exception as e:
                self._log(instance, log_id, f"Exception while {action} variant '{variant.display_name}': {e}",
                          error=True)
                activity_vals = {
                    'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
                    'res_model_id': self.env['ir.model']._get_id(product._name),
                    'res_id': product.id,
                    'summary': "WooCommerce Export Product Error!",
                    'note': f"Exception while {action} variant '{variant.display_name}': {e}",
                    'user_id': instance.responsible_user_id.id if instance.responsible_user_id else self.env.user.id
                }
                self.env['mail.activity'].sudo().create(activity_vals)

    # PREPARE VARIANT PAYLOAD
    def _prepare_wc_variant_payload(self, variant, wc_variant):
        """Prepare variant payload for WooCommerce."""
        attributes_payload = []
        product_tmpl = variant.product_tmpl_id

        for val in variant.product_template_variant_value_ids:
            attr_name = (val.attribute_id.name or "").strip()
            option = (val.name or "").strip()
            if attr_name and option:
                attributes_payload.append({
                    "name": attr_name,
                    "option": option,
                })

        # include single-value attributes if not present
        for line in product_tmpl.attribute_line_ids:
            attr_name = (line.attribute_id.name or "").strip()
            if not any(a["name"] == attr_name for a in attributes_payload) and len(line.value_ids) == 1:
                attributes_payload.append({
                    "name": attr_name,
                    "option": (line.value_ids[0].name or "").strip(),
                })
        is_variant_create = bool(wc_variant.woocommerce_product_variant_id)

        payload = {
            "sku": variant.default_code or "",
            "manage_stock": True,
            "stock_quantity": int(variant.qty_available or 0),
            "attributes": attributes_payload,
        }
        if (self.set_price or not is_variant_create) and variant.list_price:
            payload["price"] = str(variant.list_price)
            payload["regular_price"] = str(variant.list_price or "0.0")

        if self.woocommerce_instance_id.is_export_update_product_images:
            if variant.image_1920:
                images = []
                mime_type = guess_mimetype(base64.b64decode(variant.image_1920))
                record = upload_image.woocommerce_upload_image(self.woocommerce_instance_id, variant.image_1920,
                                                               f"{variant.name}-{variant.id}", mime_type)
                images.append({'src': record.get('url', "")})
                payload['images'] = images
        return payload

    # ERROR AGGREGATION
    def _raise_export_errors(self, no_sku_products, no_sku_variants):
        msgs = []
        if no_sku_products:
            msgs.append("Missing SKU on Products:\n" + "\n".join(no_sku_products))
        if no_sku_variants:
            msgs.append("Missing SKU on Variants:\n" + "\n".join(no_sku_variants))
        if msgs:
            raise ValidationError("\n\n".join(msgs))

    # LOG HELPER
    def _log(self, instance, log_id, message, error=False):
        """Centralized logger."""
        try:
            self.env["woocommerce.log.line"].generate_woocommerce_process_line(
                "product", "export", instance, message, False, message, log_id, error
            )
        except Exception:
            # Ensure logging never breaks the flow
            _logger = self.env["ir.logging"]
            _logger.sudo().create({'name': 'woocommerce_sync', 'type': 'server', 'level': 'ERROR', 'message': message})
