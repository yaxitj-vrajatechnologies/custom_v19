from odoo import models, fields, tools, _
import pytz
import logging
import time
from dateutil import parser

utc = pytz.utc

_logger = logging.getLogger("Woocommerce")


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    instance_id = fields.Many2one('woocommerce.instance.integration', string="Instance", copy=False)
    woocommerce_order_number = fields.Char(string="Woocommerce Order Number", copy=False,
                                           help="This is the represent the number of Woocommerce order")
    woocommerce_order_id = fields.Char("Woo Order Reference", help="WooCommerce Order Reference", copy=False)
    woocommerce_sale_auto_workflow_id = fields.Many2one('woocommerce.order.workflow.automation',
                                                        'WooCommerce Auto Workflow')
    payment_gateway_id = fields.Many2one('woocommerce.payment.gateway', string="Payment Method")
    woocommerce_is_paid = fields.Boolean(
        string="WooCommerce Paid",
        copy=False,
        help="Indicates if WooCommerce order was already paid."
    )
    woo_tax_applied = fields.Boolean(string="WooCommerce Tax Applied", copy=False)
    woocommerce_order_status = fields.Selection(
        [("on-hold", "On hold"), ("pending", "Pending"), ("processing", "Processing"), ("completed", "Completed"),
         ("cancelled", "Cancelled"), ("refunded", "Refunded")], copy=False, tracking=7)

    def find_create_woocommerce_customer_in_odoo(self, instance_id, woocommerce_order_dictionary, log_id=False,
                                                 line=False):
        """
        This method was used for search or create customer in odoo if we have not found customer in odoo then
        we call the api and create that customer in odoo
        @param : instance_id : object of instance
                 woocommerce_order_dict : json response of woocommerce sale order response
        @return : if not found customer id in response then return false otherwise return customer id
        """

        woocommerce_customer_id = woocommerce_order_dictionary.get('customer_id')
        if not woocommerce_customer_id:
            return False
        odoo_customer_id = self.env['res.partner'].search([('woocommerce_customer_id', '=', woocommerce_customer_id)])
        if odoo_customer_id:
            return odoo_customer_id
        else:
            try:
                customer_data = self.env['woocommerce.customer.data.queue'].fetch_customers_from_woocommerce_to_odoo(
                    instance_id, from_date=False, to_date=False, customer_id=woocommerce_customer_id)
                if customer_data:
                    customer_id, msg, fault, line_state = self.env[
                        'res.partner'].create_update_customer_woocommerce_to_odoo(log_id,
                                                                                  customer_data=False,
                                                                                  so_customer_data=customer_data,
                                                                                  instance_id=instance_id)
                    print(customer_id)
                    return customer_id
            except Exception as e:
                _logger.info(e)

    def get_price_list(self, currency_id, instance_id):
        price_list_object = self.env['product.pricelist']
        price_list_id = instance_id.woocommerce_price_list_id or False
        if not price_list_id:
            price_list_id = price_list_object.search([('currency_id', '=', currency_id.id)], limit=1)
        return price_list_id

    def create_or_update_payment_gateway_and_workflow(self, woocommerce_order_dictionary, instance_id, line):
        woocommerce_financial_status_object = self.env["woocommerce.financial.status.configuration"]
        payment_gateway_obj = self.env["woocommerce.payment.gateway"]
        try:
            # below code was used for find financial status from order response
            if (woocommerce_order_dictionary.get("transaction_id")) or (
                    woocommerce_order_dictionary.get("date_paid") and woocommerce_order_dictionary.get(
                "payment_method") != "cod" and woocommerce_order_dictionary.get(
                "status") == "processing"):
                financial_status = "paid"
            else:
                financial_status = "not_paid"

            # below code was used for find payment gateway object
            code = woocommerce_order_dictionary.get("payment_method", "")
            name = woocommerce_order_dictionary.get("payment_method_title", "")
            if not code:
                code = "no_payment_method"
                name = "No Payment Method"

            # Check order for full discount, when there is no payment gateway found.
            total_discount = 0
            total = woocommerce_order_dictionary.get("total")
            if woocommerce_order_dictionary.get("coupon_lines"):
                total_discount = woocommerce_order_dictionary.get("discount_total")
            if float(total) == 0 and float(total_discount) > 0:
                no_payment_gateway = True
            else:
                no_payment_gateway = False

            # based on payment gateway we found financial status using below code
            if no_payment_gateway:
                payment_gateway = payment_gateway_obj.search([("code", "=", "no_payment_method"),
                                                              ("instance_id", "=", instance_id.id)])
                woocommerce_financial_status = woocommerce_financial_status_object.search(
                    [("instance_id", "=", instance_id.id),
                     ("financial_status", "=", financial_status),
                     ("payment_gateway_id", "=", payment_gateway.id)],
                    limit=1)
            else:
                payment_gateway = payment_gateway_obj.search_or_create_woocommerce_payment_gateway(instance_id,
                                                                                                   code=code,
                                                                                                   name=name)
                woocommerce_financial_status = woocommerce_financial_status_object.search(
                    [('instance_id', '=', instance_id.id), ('payment_gateway_id.name', '=', payment_gateway.name),
                     ('financial_status', '=', financial_status)], limit=1)

            if not woocommerce_financial_status:
                message = "We cant find financial status for order number- {0}".format(
                    woocommerce_order_dictionary.get("number"))
                return False, None, message, True, 'failed'

            if not woocommerce_financial_status.sale_auto_workflow_id.policy_of_picking:
                message = ("- We cant find policy of picking in sale auto workflow - {0} for order {1}."
                           "- Configure Picking Policy here: Woo Connector -> Configuration -> Sale Auto Workflow").format(
                    woocommerce_financial_status.sale_auto_workflow_id.name, woocommerce_order_dictionary.get("number"))
                return False, None, message, True, 'failed'
            return True, woocommerce_financial_status, "Financial status found successfully", False, 'completed'
        except Exception as e:
            msg = "Unexpected error finding financial status for order {0}: {1}".format(
                woocommerce_order_dictionary.get("number"), str(e)
            )
            return False, None, msg, True, 'failed'

    def prepare_vals_for_sale_order_line(self, price, quantity, product_id, sale_order_id,
                                         is_delivery=False):
        price = float(price or 0.0)
        quantity = float(quantity or 1.0)

        vals = {
            'order_id': sale_order_id.id,
            'product_id': product_id.id,
            'product_uom_qty': quantity,
            'price_unit': price / quantity if quantity else 0.0,
            'is_delivery': is_delivery,
        }
        return vals

    def get_sku_from_woocommerce_sources(self, order_line_data, instance_id, log_id, sale_order_id,
                                         woocommerce_order_dictionary):
        """
        Find SKU from:
        1) Order line
        2) Listing Item (variant first, fallback to product)
        3) Import product if needed
        """

        wc_product_id = order_line_data.get("product_id")
        wc_variant_id = order_line_data.get("variation_id")
        product_sku = order_line_data.get("sku")

        ProductListingItem = self.env['woocommerce.product.listing.item']
        ProductListing = self.env['woocommerce.product.listing']

        # ✅ STEP 1: SKU already in order line
        if product_sku:
            return product_sku

        # ✅ STEP 2: Try from listing items
        listing_item = False

        # Try variant_id first
        if wc_variant_id and wc_variant_id != 0:
            listing_item = ProductListingItem.search([
                ('woocommerce_product_variant_id', '=', wc_variant_id)
            ], limit=1)

        # Fallback: try product_id
        if not listing_item:
            listing_item = ProductListingItem.search([
                ('woocommerce_product_listing_id.woocommerce_product_id', '=', wc_product_id)
            ], limit=1)

        # Found SKU
        if listing_item and listing_item.product_sku:
            return listing_item.product_sku

        # ✅ STEP 3: Import product because SKU still missing
        sale_order_id.message_post(
            body=f"SKU missing for '{order_line_data.get('name')}'. Attempting product import...")

        product_listing = ProductListing.woocommerce_create_products(
            product_queue_line=False,
            instance=instance_id,
            log_id=log_id,
            order_line_product_listing_id=wc_product_id
        )

        # If import failed → return False
        if not product_listing:
            return False

        # ✅ STEP 4: Retry finding SKU after product import

        # Try variant
        if wc_variant_id and wc_variant_id != 0:
            listing_item = ProductListingItem.search([
                ('woocommerce_product_variant_id', '=', wc_variant_id)
            ], limit=1)

        # Try product
        if not listing_item:
            listing_item = ProductListingItem.search([
                ('woocommerce_product_listing_id.woocommerce_product_id', '=', wc_product_id)
            ], limit=1)

        return listing_item.product_sku if listing_item and listing_item.product_sku else False

    def create_woocommerce_sale_order_line(self, sale_order_id, woocommerce_order_dictionary, woocommerce_taxes,
                                           instance_id, log_id=False, order_queue_line=False):
        """
        Create sale order lines in Odoo from WooCommerce order line items.
        Applies taxes based on WooCommerce instance configuration.
        """

        woocommerce_order_lines = woocommerce_order_dictionary.get("line_items", [])
        if isinstance(woocommerce_order_lines, dict):
            woocommerce_order_lines = [woocommerce_order_lines]

        Product = self.env['product.product']
        message = ''
        skip_auto_workflow = False

        for order_line_data in woocommerce_order_lines:

            # 1️⃣ Resolve product SKU
            product_sku = self.get_sku_from_woocommerce_sources(
                order_line_data, instance_id, log_id, sale_order_id, woocommerce_order_dictionary
            )

            if not product_sku:
                msg = (
                        "Skipping order line '%s' in Woo order %s: SKU not found."
                        % (order_line_data.get('name'), woocommerce_order_dictionary.get('number'))
                )
                self.env['woocommerce.log.line'].generate_woocommerce_process_line(
                    'order', 'import', instance_id, msg, False,
                    woocommerce_order_dictionary, log_id, True
                )
                sale_order_id.message_post(body=msg)
                skip_auto_workflow = True
                activity_vals = {
                    'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
                    'res_model_id': self.env['ir.model']._get_id(sale_order_id._name),
                    'res_id': sale_order_id.id,
                    'summary': "WooCommerce Sale Order Queue Process Error!",
                    'note': msg,
                    'user_id': self.woocommerce_instance_id.responsible_user_id.id if self.woocommerce_instance_id.responsible_user_id else self.env.user.id
                }
                self.env['mail.activity'].sudo().create(activity_vals)
                continue

            # 2️⃣ Resolve product
            product_id = Product.search([('default_code', '=', product_sku)], limit=1)

            if not product_id:
                self.env['woocommerce.product.listing'].woocommerce_create_products(
                    product_queue_line=False,
                    instance=instance_id,
                    log_id=log_id,
                    order_line_product_listing_id=order_line_data.get('product_id')
                )
                product_id = Product.search([('default_code', '=', product_sku)], limit=1)

            if not product_id:
                msg = (
                        "Product %s (%s) not found for Woo order %s."
                        % (product_sku, order_line_data.get('name'), woocommerce_order_dictionary.get('number'))
                )
                self.env['woocommerce.log.line'].generate_woocommerce_process_line(
                    'order', 'import', instance_id, msg, False,
                    woocommerce_order_dictionary, log_id, True
                )
                sale_order_id.message_post(body=msg)
                skip_auto_workflow = True
                activity_vals = {
                    'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
                    'res_model_id': self.env['ir.model']._get_id(sale_order_id._name),
                    'res_id': sale_order_id.id,
                    'summary': "WooCommerce Sale Order Queue Process Error!",
                    'note': msg,
                    'user_id': self.woocommerce_instance_id.responsible_user_id.id if self.woocommerce_instance_id.responsible_user_id else self.env.user.id
                }
                self.env['mail.activity'].sudo().create(activity_vals)
                continue

            # 3️⃣ Prepare sale order line values
            order_line_vals = self.prepare_vals_for_sale_order_line(
                order_line_data.get('total'),
                order_line_data.get('quantity'),
                product_id,
                sale_order_id
            )

            # 4️⃣ TAX HANDLING
            if instance_id.woocommerce_apply_tax_in_order == "create_woocommerce_tax":
                woo_taxes = order_line_data.get('taxes') or []

                line_taxes = []

                for tax_data in woo_taxes:
                    wc_tax_id = tax_data.get('id')

                    # 1️⃣ Try to get from prepared cache
                    cached_tax = woocommerce_taxes.get(wc_tax_id)
                    if cached_tax and cached_tax.get('account_tax'):
                        line_taxes.append(cached_tax['account_tax'].id)
                        continue

                    # 2️⃣ Not in cache → create & cache it
                    try:
                        with self.env.cr.savepoint():
                            account_tax, woo_tax = self._get_or_create_odoo_tax_from_woocommerce_tax(
                                instance_id, tax_data
                            )
                            if account_tax:
                                line_taxes.append(account_tax.id)
                    except Exception as e:
                        skip_auto_workflow = True
                        err = (
                                "Failed to process Woo tax ID %s for order %s.\n%s"
                                % (tax_data.get('id'), woocommerce_order_dictionary.get('number'), str(e))
                        )
                        self.env['woocommerce.log.line'].generate_woocommerce_process_line('order', 'import',
                                                                                           instance_id, err, False, err,
                                                                                           log_id, True)
                        activity_vals = {
                            'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
                            'res_model_id': self.env['ir.model']._get_id(sale_order_id._name),
                            'res_id': sale_order_id.id,
                            'summary': "WooCommerce Sale Order Queue Process Error!",
                            'note': err,
                            'user_id': self.woocommerce_instance_id.responsible_user_id.id if self.woocommerce_instance_id.responsible_user_id else self.env.user.id
                        }
                        self.env['mail.activity'].sudo().create(activity_vals)

                    order_line_vals["woo_tax_ids"] = woo_tax.id

                if line_taxes:
                    order_line_vals['tax_ids'] = [(6, 0, list(set(line_taxes)))]

            # 5️⃣ Woo order line reference
            order_line_vals['woocommerce_order_line_id'] = order_line_data.get('id')

            # 6️⃣ Create sale order line
            sale_order_line = self.env['sale.order.line'].create(order_line_vals)

            line_total_tax = float(order_line_data.get('total_tax', 0.0))
            if line_total_tax <= 0.0:
                sale_order_line.tax_ids = False

            # 7️⃣ Line description & discount info
            description = []

            if sale_order_line.name:
                description.append(sale_order_line.name)

            if order_line_data.get('name'):
                description.append(order_line_data.get('name'))

            discount_total = (
                    float(order_line_data.get('subtotal', 0.0)) -
                    float(order_line_data.get('total', 0.0))
            )
            if discount_total > 0:
                description.append(f"Discount applied: -{discount_total:.2f}")

            sale_order_line.name = "\n".join(description)
            sale_order_line.with_context(round=False)._compute_amount()

        sale_order_id.sudo()._compute_amounts()
        return True, message, False, 'draft', skip_auto_workflow

    def convert_woocommerce_order_date(self, order_response):
        if order_response.get("date_created", False):
            order_date = order_response.get("date_created", False)
            date_order = parser.parse(order_date).astimezone(utc).strftime("%Y-%m-%d %H:%M:%S")
        else:
            date_order = time.strftime("%Y-%m-%d %H:%M:%S")
            date_order = str(date_order)
        return date_order

    def woocommerce_prepare_tax_data(self, woocommerce_order_dict, line, instance, woocommerce_taxes):
        """
        Process WooCommerce taxes and always return:
            - updated woocommerce_taxes dict
            - account.tax recordset (all taxes)
        """

        tax_lines = woocommerce_order_dict.get("tax_lines", [])
        account_tax_set = self.env["account.tax"]

        # No taxes? Return empty tax set, but DO NOT break the import.
        if not tax_lines:
            return woocommerce_taxes, account_tax_set

        for order_tax in tax_lines:

            wc_tax_id = order_tax.get("rate_id")
            if not wc_tax_id:
                continue

            # Already processed → reuse
            if wc_tax_id in woocommerce_taxes:
                account_tax_set |= woocommerce_taxes[wc_tax_id]["account_tax"]
                continue

            # Inline tax rate (Woo 6.x+)
            if "rate_percent" in order_tax:
                tax_data = {
                    "id": wc_tax_id,
                    "name": order_tax.get("label"),
                    "rate": float(order_tax.get("rate_percent") or 0),
                }
            else:
                # Fetch via WC tax API
                url = f"{instance.woocommerce_url}/wp-json/wc/v3/taxes/{wc_tax_id}"

                try:
                    response_status, response_data, next_page = instance.woocommerce_api_calling_process("GET", url)

                    if not response_status:
                        # Log but DO NOT return False → avoid breaking the import
                        _logger.error(f"Cannot fetch tax {wc_tax_id} from WooCommerce: {response_data}")
                        continue

                    tax_data = {
                        "id": response_data.get("id"),
                        "name": response_data.get("name"),
                        "rate": float(response_data.get("rate") or 0),
                    }

                except Exception as e:
                    _logger.error(f"Woo tax API error: {e}")
                    queue = line.customer_queue_id if line else instance
                    activity_vals = {
                        'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
                        'res_model_id': self.env['ir.model']._get_id(queue._name),
                        'res_id': queue.id,
                        'summary': "WooCommerce Taxes Response Error!",
                        'note': "WooCommerce Taxes Response Error!",
                        'user_id': self.woocommerce_instance_id.responsible_user_id.id if self.woocommerce_instance_id.responsible_user_id else self.env.user.id
                    }
                    self.env['mail.activity'].sudo().create(activity_vals)
                    continue

            # Convert Woo tax → Odoo tax
            acc_tax, woo_tax = self._get_or_create_odoo_tax_from_woocommerce_tax(instance, tax_data)

            # Store in cache
            woocommerce_taxes[wc_tax_id] = {
                "id": tax_data["id"],
                "name": tax_data["name"],
                "rate": tax_data["rate"],
                "account_tax": acc_tax,
            }

            # Add to final tax set
            account_tax_set |= acc_tax

        return woocommerce_taxes, account_tax_set

    def _get_or_create_odoo_tax_from_woocommerce_tax(self, instance, tax_data):
        """
            Return an Odoo account.tax mapped to the given WooCommerce tax.
            Creates or updates the WooCommerce tax mapping and linked account tax if needed.
        """
        wc_tax_id = str(tax_data.get("id"))
        wc_tax_name = tax_data.get("name") or "Woo Tax"
        wc_rate = float(tax_data.get("rate") or 0.0)
        tax_class = tax_data.get("class") or "standard"
        country_code = tax_data.get("country")

        country_id = False
        if country_code:
            country = self.env['res.country'].search([('code', '=', country_code)], limit=1)
            country_id = country.id or False

        WooTax = self.env['woocommerce.taxes']
        AccTax = self.env['account.tax']

        # 1️⃣ Find or create Woo tax
        woo_tax = WooTax.search([
            ('woocommerce_tax_id', '=', int(wc_tax_id)),
            ('instance_id', '=', instance.id)
        ], limit=1)

        if not woo_tax:
            woo_tax = WooTax.create({
                'woocommerce_tax_id': wc_tax_id,
                'woocommerce_tax_name': wc_tax_name,
                'woocommerce_tax_rate': wc_rate,
                'woocommerce_tax_class': tax_class,
                'woocommerce_country_id': country_id,
                'instance_id': instance.id,
                'company_id': instance.company_id.id,
            })
        else:
            woo_tax.write({
                'woocommerce_tax_name': wc_tax_name,
                'woocommerce_tax_rate': wc_rate,
                'woocommerce_tax_class': tax_class,
                'woocommerce_country_id': country_id,
            })

        # 2️⃣ Find or create account.tax
        account_tax = AccTax.search([
            ('woocommerce_tax_id', '=', woo_tax.id),
            ('company_id', '=', instance.company_id.id)
        ], limit=1)

        if not account_tax:
            account_tax = AccTax.create({
                'name': f'Woo Tax {wc_tax_name}',
                'amount': wc_rate,
                'amount_type': 'percent',
                'type_tax_use': 'sale',
                'company_id': instance.company_id.id,
                'woocommerce_tax_id': woo_tax.id,
            })
        else:
            account_tax.write({
                'woocommerce_tax_id': woo_tax.id,
            })

        return account_tax, woo_tax

    def search_or_create_delivery_carrier(self, shipping_product_id, delivery_method, shipping_line):
        delivery_carrier_object = self.env["delivery.carrier"]
        shipping_method_object = self.env['woocommerce.shipping.method']
        carrier = delivery_carrier_object.search([("woocommerce_delivery_code", "=", delivery_method)], limit=1)
        woocommerce_shipping_method = shipping_method_object.search([("name", "ilike", delivery_method)],
                                                                    limit=1)
        if not carrier:
            carrier = delivery_carrier_object.search([("name", "=", delivery_method)], limit=1)
        if not carrier:
            carrier = delivery_carrier_object.search(["|", ("name", "ilike", delivery_method),
                                                      ("woocommerce_delivery_code", "ilike", delivery_method)], limit=1)
        if not carrier:
            carrier = delivery_carrier_object.create(
                {"name": delivery_method, "woocommerce_delivery_code": delivery_method,
                 "woocommerce_shipping_method_id": woocommerce_shipping_method.id,
                 "fixed_price": shipping_line.get("total"),
                 "product_id": shipping_product_id.id})
        return carrier

    def woocommerce_create_shipping_fee_coupon_lines(self, instance_id, woocommerce_order_dictionary, tax_included,
                                                     woo_taxes, sale_order_id):

        # below code was used for create shipping line
        shipping_product_id = instance_id.woocommerce_shipping_product_id
        for shipping_line in woocommerce_order_dictionary.get("shipping_lines"):
            delivery_method = shipping_line.get("method_title")
            if delivery_method:
                carrier = self.search_or_create_delivery_carrier(shipping_product_id, delivery_method, shipping_line)
                shipping_product = carrier.product_id
                self.write({"carrier_id": carrier.id})

                # taxes = []
                # if self.woo_instance_id.apply_tax == "create_woo_tax":
                #     taxes = [woo_taxes.get(tax["id"]) for tax in shipping_line.get("taxes") if tax.get("total")]

                total_shipping = float(shipping_line.get("total", 0.0))
                if tax_included:
                    total_shipping += float(shipping_line.get("total_tax", 0.0))
                shipping_line_vals = self.prepare_vals_for_sale_order_line(total_shipping, 1, shipping_product,
                                                                           sale_order_id, True)
                shipping_line_vals['woocommerce_order_line_id'] = shipping_line.get('id')
                shipping_line_id = self.env['sale.order.line'].create(shipping_line_vals)
                _logger.info("Shipping line is created for the sale order: %s.", self.name)

        # below code was used for add fee line in sale order
        for fee_line in woocommerce_order_dictionary.get("fee_lines"):
            if tax_included:
                total_fee = float(fee_line.get("total", 0.0)) + float(fee_line.get("total_tax", 0.0))
            else:
                total_fee = float(fee_line.get("total", 0.0))
            if total_fee:
                taxes = []
                # if instance_id.apply_tax == "create_woo_tax":
                #     taxes = [woo_taxes.get(tax["id"]) for tax in fee_line.get("taxes") if tax.get("total")]

                fee_line_vals = self.prepare_vals_for_sale_order_line(total_fee, 1,
                                                                      instance_id.woocommerce_fee_product_id,
                                                                      sale_order_id, True)
                # fee_line_vals.update({'price_unit': total_fee})
                fee_line_id = self.env['sale.order.line'].create(fee_line_vals)
                _logger.info("Fee line is created for the sale order %s.", self.name)
        return True

    def auto_confirm_woocommerce_sale_order(self, sale_order_id):
        """
        This method used for confirm sale order automatically if permission was granted in sale auto workflow for
        confirm sale order
        @param : instance_id : object of instance
                sale_order_id :object of created sale order
                log_id : object of main log
                line : object of log line
        """
        try:
            date_order = sale_order_id.date_order
            sale_order_id.action_confirm()
            sale_order_id.date_order = date_order
            return True, False, False, 'draft'
        except Exception as e:
            error_msg = 'Can not confirm sale order {0} \n Error: {1}'.format(sale_order_id.name, e)
            return False, error_msg, True, 'failed'

    def auto_validate_woocommerce_delivery_order(self, sale_order_id):
        """This method was used for validate delivery order based on sale auto work flow permission
                 @param : instance_id : object of instance
                        sale_order_id :object of created sale order
                        log_id : object of main log
                        line : object of log line
                """
        try:
            for picking_id in sale_order_id.picking_ids:
                picking_id.action_assign()
                for move_id in picking_id.move_ids:
                    if not move_id.move_line_ids:
                        # Create move line if missing
                        self.env['stock.move.line'].create({
                            'move_id': move_id.id,
                            'picking_id': picking_id.id,
                            'product_id': move_id.product_id.id,
                            'location_id': move_id.location_id.id,
                            'location_dest_id': move_id.location_dest_id.id,
                            'product_uom_id': move_id.product_uom.id,
                            'qty_done': move_id.product_uom_qty,
                        })
                    else:
                        # Set qty_done correctly per move line
                        remaining = move_id.product_uom_qty
                        for line in move_id.move_line_ids:
                            if remaining <= 0:
                                break
                            qty = min(remaining, line.quantity or remaining)
                            line.qty_done = qty
                            remaining -= qty
                # using below code we will validate delivery order automatically
                picking_id.with_context(skip_sms=True).button_validate()
                return True, 'Delivery Order Validated Successfully', False, 'completed'
        except Exception as e:
            error_msg = 'Can not validate delivery order of sale order - {0} \n Error: {1}'.format(
                sale_order_id.name, e)
            return False, error_msg, True, 'partially_completed'

    def auto_create_woocommerce_invoice(self, sale_order_id, sale_auto_workflow_id):
        """
        Auto-create and validate the invoice for a WooCommerce Sale Order
        based on workflow configuration.
        Also, auto-creates payment if WooCommerce shows the order is paid.
        """

        try:
            # 1. VALIDATE: Order must be invoiceable
            if sale_order_id.invoice_status != "to invoice":
                return False, f"No items to invoice for {sale_order_id.name}", False, 'skipped'

            # 2. GET INVOICE JOURNAL
            invoice_journal = sale_auto_workflow_id.invoice_journal_id
            if not invoice_journal:
                return False, (
                    f"No Invoice Journal configured in workflow for {sale_order_id.name}"
                ), True, 'failed'

            # 3. CREATE INVOICE
            ctx = {"default_journal_id": invoice_journal.id}
            invoices = sale_order_id.with_context(ctx)._create_invoices()

            if not invoices:
                return False, f"Invoice not created for {sale_order_id.name}", True, 'failed'

            invoice = invoices[0]
            # SET WOO INSTANCE ON INVOICE
            if sale_order_id.instance_id:
                invoice.woocommerce_instance_id = sale_order_id.instance_id.id
            # 4. VALIDATE INVOICE
            invoice.action_post()

            # 5. HANDLE PAYMENT (ONLY IF ORDER IS PAID IN WOOCOMMERCE)
            if sale_auto_workflow_id.register_payment and sale_order_id.woocommerce_order_status in ('processing',
                                                                                                     'completed'):
                result, msg, is_error, state = self.auto_create_woocommerce_payment(sale_order_id, invoices,
                                                                                    sale_auto_workflow_id)

                if state in ('failed', 'partially_completed'):
                    return True, msg, is_error, state

                return True, f"Invoice and payment processed successfully. {msg}", is_error, 'completed'

            # 6. SUCCESS
            return True, "Invoice created successfully. Payment registration skipped by workflow Configuration.", False, 'completed'

        except Exception as e:
            error_msg = f"Cannot create invoice for Sale Order {sale_order_id.name}\nError: {e}"
            return False, error_msg, True, 'failed'

    def auto_create_woocommerce_payment(self, sale_order, invoices, workflow):
        """
        Create, post, and reconcile payment(s) for WooCommerce invoices.
        """
        # self.ensure_one()
        Payment = self.env['account.payment']

        payment_journal = workflow.payment_journal_id if workflow.payment_journal_id else sale_order.company_id.payment_journal_id

        if not payment_journal:
            msg = (
                f"No payment journal configured for Order {self.name}. "
                f"Please configure it before payment creation."
                f"Configure it from WooConnector -> Configuration -> Sale Auto workflow. or From Companies -> WooCommerce Configuration(page) -> Payment Journal"
            )
            sale_order.message_post(body=msg)
            return False, msg, True, 'partially_completed'

        if payment_journal.type not in ('bank', 'cash'):
            msg = (
                f"Invalid Payment Journal '{payment_journal.name}'. "
                "Only Bank/Cash journals are allowed."
            )
            sale_order.message_post(body=msg)
            return False, msg, True, 'failed'

        payment_method_line = payment_journal.inbound_payment_method_line_ids[:1]

        if not payment_method_line:
            return False, (
                f"No inbound payment method found in journal '{payment_journal.name}'."
            ), True, 'failed'

        for invoice in invoices.filtered(lambda i: i.amount_residual > 0 and i.state == 'posted'):
            # Check existing payment
            existing_payment = Payment.search([
                ('memo', '=', sale_order.woocommerce_order_id or invoice.payment_reference),
                ('partner_id', '=', invoice.commercial_partner_id.id),
                ('amount', '=', invoice.amount_residual),
                ('state', '!=', 'cancel')
            ], limit=1)

            if existing_payment:
                self.auto_reconcile_payment_invoice(existing_payment, invoice)
                continue

            vals = {
                'payment_type': 'inbound',
                'partner_id': invoice.commercial_partner_id.id,
                'amount': invoice.amount_residual,
                'journal_id': payment_journal.id,
                'payment_method_line_id': payment_method_line.id,
                'memo': invoice.payment_reference or sale_order.name,
                'date': invoice.invoice_date or fields.Date.today(),
            }

            payment = Payment.create(vals)
            payment.action_post()

            self.auto_reconcile_payment_invoice(payment, invoice)

        return True, "Payments registered successfully and reconciled with invoices.", False, 'completed'

    def auto_reconcile_payment_invoice(self, payment_id, invoice):
        """
        Reconcile posted payment with posted invoice.
        """
        if payment_id.state != 'paid' or invoice.state != 'posted':
            return False

        # Receivable / Payable account
        account = invoice.line_ids.filtered(
            lambda l: l.account_id.account_type in ('asset_receivable', 'liability_payable')
        ).account_id

        if not account:
            return False

        invoice_lines = invoice.line_ids.filtered(
            lambda l: l.account_id == account and not l.reconciled
        )
        payment_lines = payment_id.move_id.line_ids.filtered(
            lambda l: l.account_id == account and not l.reconciled
        )

        if not invoice_lines or not payment_lines:
            return True

        # (invoice_lines + payment_lines).reconcile()
        for line in payment_lines:
            invoice.js_assign_outstanding_line(line.id)
        return True

    def check_automatic_workflow_process_for_woocommerce_order(self, instance_id, woocommerce_order_dictionary,
                                                               sale_order_id, financial_status, skip_auto_workflow):
        result = False
        log_msg = ''
        fault_or_not = False
        line_state = ''
        sale_auto_workflow_id = financial_status.sale_auto_workflow_id
        if skip_auto_workflow:
            result = True
            log_msg = "Order Created Successfully without perform sale auto workflow"
            line_state = 'completed'
            return result, log_msg, fault_or_not, line_state
        # This code confirms a sale order if the "confirm sale order" field is true in the sales auto workflow.
        if sale_auto_workflow_id and sale_auto_workflow_id.confirm_sale_order:
            result, log_msg, fault_or_not, line_state = self.auto_confirm_woocommerce_sale_order(sale_order_id)
            if not result:
                return result, log_msg, fault_or_not, line_state
        # This code confirms a delivery order if the "confirm delivery order" field is true in the sales auto workflow.
        if (
                sale_auto_workflow_id and sale_auto_workflow_id.confirm_sale_order and sale_auto_workflow_id.validate_delivery_order and
                sale_order_id.state == 'sale'):
            result, log_msg, fault_or_not, line_state = self.auto_validate_woocommerce_delivery_order(sale_order_id)
            if not result:
                return result, log_msg, fault_or_not, line_state
        if (
                sale_auto_workflow_id
                and sale_auto_workflow_id.create_invoice
                and sale_order_id.state == 'sale'
        ):
            result, log_msg, fault_or_not, line_state = self.auto_create_woocommerce_invoice(sale_order_id,
                                                                                             sale_auto_workflow_id)
            if not result:
                return result, log_msg, fault_or_not, line_state

        if sale_auto_workflow_id and sale_auto_workflow_id.validate_delivery_order and not sale_auto_workflow_id.confirm_sale_order:
            msg = ("Sale order created successfully."
                   "Delivery order was not validated because sale order confirmation is disabled in the auto workflow.")
            return True, msg, False, 'completed'

        #  If no workflow actions were triggered, still mark process as successful (not failed)
        if not sale_auto_workflow_id or (
                not sale_auto_workflow_id.confirm_sale_order
                and not sale_auto_workflow_id.validate_delivery_order
        ):
            result = True
            log_msg = "Sale order created successfully (no automatic workflow applied)"
            fault_or_not = False
            line_state = 'completed'

        return result, log_msg, fault_or_not, line_state

    def process_import_order_from_woocommerce(self, woocommerce_order_dictionary, instance_id, log_id=False, line=False,
                                              cancelled=False):
        """This method was used for import the order from woocommerce to odoo and process that order
            @param : woocommerce_order_dictionary : json response of specific order queue line
                     instance_id : object of instance__id
                     log_id : object of created log_id when process was start
                     line : object of specific order queue line
            return : sale order :- Object of sale order which is created in odoo based on order queue line response data
        """

        order_number = str(woocommerce_order_dictionary.get("number") or "")
        woocommerce_taxes = {}

        # 1️⃣ Check existing order
        existing_order = self.search([
            ("instance_id", "=", instance_id.id),
            ("woocommerce_order_number", "=", order_number)
        ], limit=1)

        if existing_order:
            line.sale_order_id = existing_order.id

            if cancelled:
                if existing_order.state != 'cancel':
                    existing_order.cancel_woocommerce_order()
                    return True, f"Order {existing_order.name} cancelled in Odoo.", False, 'completed'

                return True, f"Order {existing_order.name} already cancelled.", False, 'completed'

            return True, f"Order {existing_order.name} already exists in Odoo.", False, 'completed'

        # if cancelled:
        #     return False, f"Order {order_number} not found in Odoo — cannot cancel.", True, 'failed'

        # 2️⃣ Payment workflow & customer
        success, financial_status, message, _, _ = (
            self.create_or_update_payment_gateway_and_workflow(
                woocommerce_order_dictionary, instance_id, line
            )
        )
        if not success or not financial_status:
            return False, message, True, 'failed'

        customer = self.find_create_woocommerce_customer_in_odoo(
            instance_id, woocommerce_order_dictionary, log_id=False, line=False
        )
        if not customer:
            return False, "Customer not found in Woo order data.", True, 'failed'

        # 3️⃣ Prepare WooCommerce taxes (once)
        if instance_id.woocommerce_apply_tax_in_order == "create_woocommerce_tax":
            woocommerce_taxes, account_tax = self.woocommerce_prepare_tax_data(
                woocommerce_order_dictionary, line, instance_id, woocommerce_taxes
            )
            if isinstance(woocommerce_taxes, bool):
                return False, "Failed to prepare WooCommerce taxes.", True, 'failed'

        # 4️⃣ Create Sale Order
        currency = self.env['res.currency'].search(
            [('name', '=', woocommerce_order_dictionary.get('currency'))], limit=1
        )
        pricelist = self.get_price_list(currency, instance_id)
        date_order = self.convert_woocommerce_order_date(woocommerce_order_dictionary)

        sale_order = self.create({
            "partner_id": customer.id,
            "date_order": date_order,
            "company_id": instance_id.company_id.id,
            "warehouse_id": instance_id.warehouse_id.id,
            "pricelist_id": pricelist.id,
            "state": "draft",
            "woocommerce_order_status": woocommerce_order_dictionary.get("status"),
            "instance_id": instance_id.id,
        })
        woo_tax_applied = bool(float(woocommerce_order_dictionary.get("total_tax", 0.0)) > 0.0
                               or bool(woocommerce_order_dictionary.get("tax_lines")))

        sale_order.write({
            "picking_policy": financial_status.sale_auto_workflow_id.policy_of_picking,
            "payment_gateway_id": financial_status.payment_gateway_id.id if financial_status.payment_gateway_id else False,
            "note": woocommerce_order_dictionary.get("customer_note"),
            "woocommerce_order_number": order_number,
            "woocommerce_sale_auto_workflow_id": financial_status.sale_auto_workflow_id.id,
            "woocommerce_order_id": woocommerce_order_dictionary.get("id"),
            "woocommerce_is_paid": woocommerce_order_dictionary.get("status") in ('processing', 'completed'),
            "woo_tax_applied": woo_tax_applied,
        })

        line.sale_order_id = sale_order.id

        # 5️⃣ Create order lines
        order_created, msg, fault, state, skip_auto = (
            sale_order.create_woocommerce_sale_order_line(
                sale_order,
                woocommerce_order_dictionary,
                woocommerce_taxes,
                instance_id=instance_id,
                log_id=log_id,
                order_queue_line=line
            )
        )

        if not order_created:
            return False, msg, True, state

        # 6️⃣ Shipping / coupons
        sale_order.woocommerce_create_shipping_fee_coupon_lines(
            instance_id,
            woocommerce_order_dictionary,
            woocommerce_order_dictionary.get("prices_include_tax"),
            woocommerce_taxes,
            sale_order
        )

        # 7️⃣ Auto workflow
        success, log_msg, fault, state = (
            self.check_automatic_workflow_process_for_woocommerce_order(
                instance_id, woocommerce_order_dictionary, sale_order,
                financial_status, skip_auto
            )
        )

        sale_order.sudo()._compute_amounts()
        if cancelled or woocommerce_order_dictionary.get('status') == 'cancelled':
            if sale_order.state != 'cancel':
                success, log_msg, fault, state = sale_order.cancel_woocommerce_order()
                return success, log_msg, fault, state

        return success, log_msg or "Sale order created successfully.", fault, state

    def cancel_woocommerce_order(self):
        """
        Cancelled the sale order when it is cancelled in WooCommerce.
        """
        if "done" in self.picking_ids.mapped("state"):
            for picking_id in self.picking_ids:
                picking_id.message_post(
                    body=_(f"Order {self.woocommerce_order_number} has been canceled in the WooCommerce store."))
        self.with_context(disable_cancel_warning=True).action_cancel()
        return True, "Sale Order Created & Cancelled", False, 'completed'

    def _prepare_invoice(self):
        """
        This method is used to set instance id to invoice. for identified invoice.
        """
        invoice_vals = super(SaleOrder, self)._prepare_invoice()
        if self.instance_id:
            invoice_vals.update({'woocommerce_instance_id': self.instance_id.id})
        return invoice_vals


class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    woocommerce_order_line_id = fields.Char()
    woo_tax_ids = fields.Many2one('woocommerce.taxes')
