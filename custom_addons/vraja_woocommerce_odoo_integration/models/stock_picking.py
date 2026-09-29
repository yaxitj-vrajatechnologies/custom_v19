import logging
import json
from datetime import datetime
from odoo import api, fields, models, _
from odoo.exceptions import UserError
from odoo.tools.misc import split_every

_logger = logging.getLogger(__name__)


class StockPicking(models.Model):
    _inherit = "stock.picking"

    woocommerce_tracking_synced = fields.Boolean(default=False)

    @api.model
    def cron_export_order_tracking_status(self, instance):
        """
        Export tracking number + update order status on WooCommerce
        using WooCommerce Batch API (single API request per instance).
        """
        # Pickings ready to sync
        pickings = self.search([
            ('state', '=', 'done'),
            ('carrier_tracking_ref', '!=', False),
            ('woocommerce_tracking_synced', '=', False),
            ('sale_id.woocommerce_order_id', '!=', False),
            ('sale_id.instance_id', '!=', False),
        ])
        order = self.sale_id

        if not pickings:
            return

        # Group pickings by WooCommerce instance
        instance_map = {}
        for picking in pickings:
            instance_id = picking.sale_id.instance_id
            if instance_id not in instance_map:
                instance_map[instance_id] = self.env['stock.picking']
            instance_map[instance_id] |= picking

        # Process each instance separately
        for instance, instance_pickings in instance_map.items():
            try:
                self.woocommerce_order_batch_update(instance, instance_pickings)
                instance_pickings.write({'woocommerce_tracking_synced': True})
                order.write({'woocommerce_order_status': 'completed'})

            except Exception as e:
                _logger.error("WooCommerce Tracking Sync Failed: %s", str(e))

    def woocommerce_order_batch_update(self, instance, pickings):

        base_url = instance.woocommerce_url.rstrip('/')

        endpoint = "/wp-json/wc/v3/orders/batch"
        api_url = f"{base_url}{endpoint}"

        update_data = []

        for picking in pickings:
            order = picking.sale_id

            order_body = {
                "id": order.woocommerce_order_id,
                "status": "completed",
                "meta_data": [],
            }
            # Tracking Number
            if picking.carrier_tracking_ref:
                order_body["meta_data"].append({
                    "key": "_tracking_number",
                    "value": picking.carrier_tracking_ref})

            # Tracking provider
            if picking.carrier_id:
                order_body["meta_data"].append({
                    "key": "_tracking_provider",
                    "value": picking.carrier_id.name,
                })

            update_data.append(order_body)

        # Final WooCommerce batch payload
        payload_json = {"update": update_data}

        request_data = json.dumps(payload_json)

        # Call using your existing API wrapper
        success, response, next_page = instance.woocommerce_api_calling_process(
            request_type="POST",
            api_url=api_url,
            request_data=request_data,
            params=None,
        )

        if not success:
            raise Exception(f"Error Updating WooCommerce Orders: {response}")

        _logger.info("WooCommerce Tracking Export Successful for %s orders.", len(update_data))
        return True

    def action_export_tracking_to_woocommerce(self):
        """
        Export tracking number for a single picking via button.
        """

        self.ensure_one()

        sale = self.sale_id

        # 1. Validate that this is a WooCommerce order
        if not sale or not sale.woocommerce_order_id or not sale.instance_id:
            self.message_post(
                body=_("This picking order is not linked to a WooCommerce order.")
            )
            return False

        # 2. Validate tracking number exists
        if not self.carrier_tracking_ref:
            self.message_post(
                body=_("No tracking number found on this picking. Cannot export to WooCommerce.")
            )
            return False

        # 3. Call batch update method, but only for this picking
        try:
            self.woocommerce_order_batch_update(sale.instance_id, self)
            sale.woocommerce_order_status = 'completed'
            self.woocommerce_tracking_synced = True
            return {
                "effect": {
                    "fadeout": "slow",
                    "message": _("Successfully Order status and tracking exported to WooCommerce!."),
                    "type": "rainbow_man",
                }
            }
        except Exception as e:
            self.message_post(
                body=_("WooCommerce Tracking Sync Failed:<br/>%s") % e
            )
            _logger.error("WooCommerce Tracking Sync Failed: %s", str(e))

    def import_stock_from_woocommerce_to_odoo(self, instance, auto_validate_inventory_in_odoo):
        """
        This method is used to import stock from woocommerce. In which Prepare stock data and auto apply inventory.
        :param instance:
        :param auto_validate_inventory_in_odoo:
        :return:
        """
        date = datetime.now().strftime("%d-%m-%Y")
        inventory_name = f"WooCommerce-Inventory-{date}"
        products_stock_data, log_id = self.prepare_and_import_woocommerce_stock_data(instance)

        if products_stock_data:
            _logger.info("Create inventory adjustment for WooCommerce....")
            self.env['stock.quant'].apply_woocommerce_stock_inventory(products_stock_data,
                                                                      instance.warehouse_id.lot_stock_id,
                                                                      auto_validate_inventory_in_odoo,
                                                                      inventory_name)
            _logger.info("Created inventory adjustment and inventory adjustment line Successfully.")

        action = {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": "Stock Import",
                "message": "Stock Imported Successfully!",
                "sticky": True,
                "type": "success",
            },
        }
        return True, action

    def prepare_and_import_woocommerce_stock_data(self, instance):
        """
        This method is used for prepare data for import stock.
        """
        woo_product = self.env['woocommerce.product.listing.item']
        products_stock = {}
        duplicate_woo_products = set()
        log_id = self.env['woocommerce.log'].generate_woocommerce_logs('inventory', 'import', instance,
                                                                       'Process Started')

        woo_products = woo_product.search(
            [('exported_in_woocommerce', '=', True), ('woocommerce_instance_id', '=', instance.id)])
        product_sku = woo_products.mapped('product_sku')
        product_fields = 'id,name,sku,manage_stock,stock_quantity'

        for sku_chunk in split_every(100, product_sku):
            res_products = self._fetch_woocommerce_stock_data(sku_chunk, instance, product_fields, log_id)
            for res_product in res_products:
                if isinstance(res_product, str):
                    continue
                products_stock, duplicate_woo_products = self._map_woocommerce_stock_to_inventory(woo_products,
                                                                                                 res_product, instance,
                                                                                                 duplicate_woo_products,
                                                                                                 products_stock, log_id)

        log_id.woocommerce_operation_message = 'Process Completed Successfully.'
        if not log_id.woocommerce_operation_line_ids:
            log_id.unlink()
        return products_stock, log_id

    def _fetch_woocommerce_stock_data(self, sku_chunk, instance, product_fields, log_id):
        """
        Fetch product stock data from WooCommerce by SKU chunk.

        :param sku_chunk: list of SKUs
        :param instance: woocommerce.instance.integration record
        :param product_fields: comma-separated API fields
        :return: (list of dicts)
        """
        product_response = []
        try:
            url = f"{instance.woocommerce_url}/wp-json/wc/v3/products"
            sku_str = ",".join(sku_chunk)
            params = {'sku': sku_str, '_fields': product_fields, 'per_page': 100}
            response_status, response_data, next_page_link = instance.woocommerce_api_calling_process("GET", url,
                                                                                                      params=params)
            if not response_status:
                error_msg = "Getting Error While importing product stock"
                self.env['woocommerce.log.line'].generate_woocommerce_process_line('inventory', 'import',
                                                                                   instance, error_msg,
                                                                                   False, response_data,
                                                                                   log_id, True)
                return response_data

            product_response = response_data

        except Exception as error:
            error_msg = f"Exception while importing product stock {error}"
            self.env['woocommerce.log.line'].generate_woocommerce_process_line('inventory', 'import',
                                                                               instance, error_msg, False, error_msg,
                                                                               log_id, error=True)

        return product_response

    def _map_woocommerce_stock_to_inventory(self, woo_products, response_product, instance, processed_products,
                                            products_stock, log_id):
        """
        Map WooCommerce stock response to Odoo inventory adjustment data.

        :param woo_products: woocommerce.product.listing.item recordset
        :param response_product: dict from WooCommerce API
        :param processed_products: set of processed product.product IDs
        :param products_stock: dict {product_id: qty}
        :return: (products_stock, processed_products)
        """
        variant_id = response_product.get('id')
        stock_qty = response_product.get('stock_quantity')

        product = woo_products.filtered(lambda p: int(p.woocommerce_product_variant_id) == variant_id)

        if not product:
            message = f"Product not found in Odoo for Woo SKU: {response_product.get('sku')}"
            self.env['woocommerce.log.line'].generate_woocommerce_process_line('inventory', 'import',
                                                                               instance, message,
                                                                               False, response_product,
                                                                               log_id, True)

            return products_stock, processed_products

        product = product[0]

        if (response_product.get(
                'manage_stock') and stock_qty is not None and product.product_id.type == 'consu' and product.product_id.is_storable):
            if product.product_id.id not in processed_products:
                _logger.info(f"Preparing stock update for {product.name} (WooCommerce Product ID: {variant_id})")
                products_stock[product.product_id.id] = stock_qty
                processed_products.add(product.product_id.id)
            else:
                _logger.info(f"Duplicate WooCommerce product detected: {product.product_sku}")

        return products_stock, processed_products
