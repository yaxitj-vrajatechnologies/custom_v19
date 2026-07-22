import logging
import json
from odoo import http

_logger = logging.getLogger("Woocommerce Controller")


class Main(http.Controller):

    @http.route('/woocommerce/webhook/customer_create', csrf=False, auth="public", type="jsonrpc", methods=['POST'])
    def customer_create_webhook(self):
        """
        Route for handling customer create webhook for Woocommerce. This route calls while new customer create
        in the Woocommerce store.
        """
        _logger.info("Creating Customer at webhook...")

        webhook_route = http.request.httprequest.path
        _logger.info("webhook route: %s", webhook_route)

        record_data, instance = self.get_basic_info(webhook_route)

        if not record_data:
            _logger.info("returning...res not Found res in response")

        if record_data.get("first_name") or record_data.get("last_name"):
            _logger.info("%s call for Customer: %s", webhook_route,
                         (record_data.get("first_name") + " " + record_data.get("last_name")))
            self.customer_webhook_process(instance, record_data)

    def customer_webhook_process(self, instance_id, res):
        """
        This method used for call child method of customer create process.
        """
        _logger.info("Woocommerce Customer response : {}".format(res))
        queue_id = http.request.env['woocommerce.customer.data.queue'].sudo().generate_woocommerce_customer_queue(
            instance_id)
        http.request.env['woocommerce.customer.data.queue.line'].sudo().create_woocommerce_customer_queue_line(res,
                                                                                                               instance_id,
                                                                                                               queue_id)
        queue_id.sudo().process_woocommerce_customer_queue()

    def get_basic_info(self, route):
        """
        This method is used to check that instance and webhook are active or not. If yes then return response and
        instance, If no then return response as False and instance.
        """
        _logger.info("Getting basic info...")
        _logger.info("HTTP request Data: %s", http.request.httprequest.data)

        create_data_dict = http.request.httprequest.data.decode("utf-8")
        record_data = json.loads(create_data_dict)
        _logger.info("Response data: %s", record_data)

        host = http.request.httprequest.headers.get("X-Wc-Webhook-Source")
        action = http.request.httprequest.headers.get("X-Wc-Webhook-Topic")

        _logger.info("Host and Action: %s %s", host, action)

        woocommerce_url = host.rstrip("/")
        instance = http.request.env["woocommerce.instance.integration"].sudo().with_context(active_test=False).search(
            [("woocommerce_url", "ilike", woocommerce_url)], limit=1)

        webhook = http.request.env["woocommerce.webhook"].sudo().search(
            [("webhook_action", "=", action), ("instance_id", "=", instance.id)], limit=1)
        _logger.info("webhook data: %s", webhook)

        if not instance.active or not webhook.state == "active":
            _logger.info("The method is skipped. It appears the instance:%s is not active or that "
                         "the webhook %s is not active.", instance.name, webhook.webhook_name)
            record_data = False
        return record_data, instance

    @http.route('/woocommerce/webhook/products_create', csrf=False, auth="public", type="jsonrpc", methods=['POST'])
    def create_product_using_webhook(self):
        """
        Route for handling Product create webhook for Woocommerce. This route calls while new Product create
        in the Woocommerce store.
        """
        _logger.info("Creating Product at webhook...")

        webhook_route = http.request.httprequest.path
        _logger.info("webhook route: %s", webhook_route)

        record_data, instance = self.get_basic_info(webhook_route)

        if not record_data:
            _logger.info("returning...res not Found res in response")

        _logger.info("%s call for Product: %s", webhook_route,
                     record_data.get('name'))
        self.product_webhook_process(instance, record_data)

    def product_webhook_process(self, instance, res):
        """
        This method used for creating Product at odoo using webhook.
        """
        _logger.info("Woocommerce Product response : {}".format(res))
        queue_id = http.request.env['woocommerce.product.data.queue'].sudo().generate_woocommerce_product_queue(
            instance)
        http.request.env['woocommerce.product.data.queue.line'].sudo().create_woocommerce_product_queue_line(res,
                                                                                                             instance,
                                                                                                             queue_id)
        queue_id.sudo().process_woocommerce_product_queue()

    @http.route('/woocommerce/webhook/orders_update', csrf=False, auth="public", type="jsonrpc", methods=['POST'])
    def create_order_using_webhook(self):
        """
        Route for handling Order create webhook for Woocommerce. This route calls while new Order create
        in the Woocommerce store.
        """
        _logger.info("Creating Order at webhook...")

        webhook_route = http.request.httprequest.path
        _logger.info("webhook route: %s", webhook_route)

        record_data, instance = self.get_basic_info(webhook_route)

        if not record_data:
            _logger.info("returning...res not Found res in response")

        _logger.info("%s call for Order: %s", webhook_route,
                     (record_data.get("id")))

        sale_order = http.request.env['sale.order'].sudo().search(
            [('woocommerce_order_id', '=', record_data.get('id')), ('instance_id', '=', instance.id)])

        if sale_order:
            self.order_update_webhook_process(instance, record_data, sale_order)
        else:
            self.order_webhook_process(instance, record_data)

    def order_webhook_process(self, instance, res):
        """
        This method used for creating Order at Odoo using webhook.
        """
        _logger.info("Woocommerce Order response : {}".format(res))
        queue_id = http.request.env['woocommerce.order.data.queue'].sudo().create({'instance_id': instance.id})
        http.request.env['woocommerce.order.data.queue.line'].sudo().create_woocommerce_order_queue_line(res, 'draft',
                                                                                                         instance,
                                                                                                         queue_id)
        queue_id.sudo().process_woocommerce_order_queue()

    def order_update_webhook_process(self, instance, record_data, sale_order):
        """
        Handle Woo order update webhook:
        - Cancel order in Odoo if status = cancelled
        - Create credit note if status = refunded
        """

        woo_status = record_data.get("status")
        refund_datas = record_data.get("refunds", [])
        _logger.info("Woocommerce Refund Data : %s", refund_datas)

        sale_order.woocommerce_order_status = woo_status

        # 1) CANCELLED ORDER
        if woo_status == "cancelled":
            self._cancel_odoo_sale_order(sale_order)
            return True

        # 2) REFUNDED ORDER
        if woo_status == "refunded" or refund_datas:
            if sale_order.state in ('sale', 'done'):
                self._process_woo_refunds(instance, sale_order, refund_datas)
                return True

            msg = f"Woo Refund Received but not processed because the Sale Order is not processed, Sale Order Current state is {sale_order.state}"
            sale_order.message_post(body=msg)
            return True

        if woo_status in ("processing", "completed"):
            if sale_order.woocommerce_sale_auto_workflow_id.create_invoice:
                if sale_order.invoice_ids:
                    sale_order.auto_create_woocommerce_payment(sale_order, sale_order.invoice_ids,
                                                               sale_order.woocommerce_sale_auto_workflow_id)
                else:
                    sale_order.auto_create_woocommerce_invoice(sale_order, sale_order.woocommerce_sale_auto_workflow_id)

        return True

    def _cancel_odoo_sale_order(self, sale_order):
        """
        Cancel Odoo sale order when Woo order is cancelled.
        """

        if sale_order.state == 'cancel':
            _logger.info("Sale Order %s already %s", sale_order.name, sale_order.state)
            return True

        try:
            sale_order.with_context(disable_cancel_warning=True).action_cancel()
            sale_order.message_post(body="Order cancelled from WooCommerce webhook.")
        except Exception as e:
            _logger.error("Failed to cancel Sale Order %s: %s", sale_order.name, str(e))

        return True

    def _process_woo_refunds(self, instance, sale_order, refund_datas):
        """
        Fetch Woo refunds and create credit notes in Odoo.
        """

        order_id = int(sale_order.woocommerce_order_id)

        # Get posted invoice
        invoice = sale_order.invoice_ids.filtered(lambda m: m.state == 'posted' and m.move_type == 'out_invoice')
        if not invoice:
            invoice = sale_order._create_invoices()
            invoice.action_post()
        invoice = invoice[0]

        # If refund IDs not passed, fetch all refunds
        if not refund_datas:
            refund_url = f"{instance.woocommerce_url}/wp-json/wc/v3/orders/{order_id}/refunds"
            status, refund_datas, _ = instance.woocommerce_api_calling_process("GET", refund_url, False, False)
            if not status or not refund_datas:
                _logger.info("Woo refund data not found.")
                return False

        for refund in refund_datas:
            refund_id = refund.get("id")
            if not refund_id:
                continue

            # 🔹 Fetch refund details using refund_id
            refund_detail_url = f"{instance.woocommerce_url}/wp-json/wc/v3/orders/{order_id}/refunds/{refund_id}"

            status, refund_detail, _ = instance.woocommerce_api_calling_process("GET", refund_detail_url, False, False)

            if not status or not refund_detail:
                continue

            # 🔹 Create credit note
            _logger.info("Refund detail data %s", refund_detail)
            self._create_credit_note_from_woo_refund(instance, sale_order, refund_detail, invoice)

        return True

    def _create_credit_note_from_woo_refund(self, instance, sale_order, refund_data, invoice):
        """
        Create PARTIAL credit note from WooCommerce refund
        using standard Odoo refund wizard.
        """

        AccountMove = http.request.env['account.move']

        woo_refund_id = refund_data.get('id')

        # 1️⃣ Prevent duplicate refund creation
        existing_refund = AccountMove.sudo().search([
            ('move_type', '=', 'out_refund'),
            ('woocommerce_refund_id', '=', woo_refund_id)
        ], limit=1)

        if existing_refund:
            _logger.info("Woo refund %s already processed", woo_refund_id)
            return True

        # 2️⃣ Calculate already refunded qty per sale line
        refunded_qty_map = {}
        existing_refunds = sale_order.invoice_ids.filtered(
            lambda m: m.move_type == 'out_refund' and m.state == 'posted'
        )

        for refund in existing_refunds:
            for line in refund.invoice_line_ids:
                sale_line = line.sale_line_ids[:1]
                if not sale_line:
                    continue
                refunded_qty_map.setdefault(sale_line.id, 0.0)
                refunded_qty_map[sale_line.id] += abs(line.quantity)

        # 3️⃣ Create refund using Odoo reversal wizard
        wizard = http.request.env['account.move.reversal'].with_context(
            active_ids=[invoice.id],
            active_id=invoice.id,
            active_model='account.move'
        ).sudo().create({
            'reason': refund_data.get('reason') or "Refund from WooCommerce",
            'journal_id': invoice.journal_id.id,
        })

        wizard.reverse_moves()

        # Get latest created credit note
        refund_move = sale_order.invoice_ids.filtered(
            lambda m: m.move_type == 'out_refund'
        ).sorted(key=lambda m: m.id)[-1]

        # 4️⃣ Detect FULL refund from Woo (no line items)
        is_full_refund = not refund_data.get('line_items', [])

        # 5️⃣ Map Woo refund lines by refunded order line id
        woo_refund_map = {}

        for woo_line in refund_data.get('line_items', []):
            for meta in woo_line.get('meta_data', []):
                if meta.get('key') == '_refunded_item_id':
                    woo_refund_map[str(meta.get('value'))] = woo_line

        # 3️⃣ Process PARTIAL refund lines
        for line in refund_move.invoice_line_ids:
            sale_line = line.sale_line_ids[:1]
            if not sale_line:
                line.unlink()
                continue

            ordered_qty = sale_line.product_uom_qty
            already_refunded = refunded_qty_map.get(sale_line.id, 0.0)
            remaining_qty = ordered_qty - already_refunded

            # Nothing left to refund
            if remaining_qty <= 0:
                line.unlink()
                continue

            original_unit_price = sale_line.price_unit

            # 🔹 PARTIAL refund → Woo provides line data
            if not is_full_refund:
                woo_line = woo_refund_map.get(
                    str(sale_line.woocommerce_order_line_id)
                )

                if not woo_line:
                    line.unlink()
                    continue

                refunded_qty = min(remaining_qty, abs(float(woo_line.get('quantity', remaining_qty))))
                refunded_total = abs(float(woo_line.get('total', 0.0)))
                price_unit = (refunded_total / refunded_qty if refunded_qty else original_unit_price)

            # 🔹 FULL / FINAL refund → refund remaining qty
            else:
                refunded_qty = remaining_qty
                price_unit = original_unit_price

            # Apply qty & price
            line.quantity = refunded_qty
            line.price_unit = price_unit

        # 7️⃣ Safety: remove empty refunds
        if not refund_move.invoice_line_ids:
            refund_move.unlink()
            _logger.info("Refund %s skipped — nothing left to refund", woo_refund_id)
            return False

        # 8️⃣ Save Woo reference
        refund_move.woocommerce_refund_id = woo_refund_id
        refund_move.is_refunded_in_woocommerce = True

        # 7️⃣ Post credit note
        refund_move.action_post()
        refund_move.message_post(
            body=f"Credit note created from WooCommerce refund #{woo_refund_id}"
        )

        return True
