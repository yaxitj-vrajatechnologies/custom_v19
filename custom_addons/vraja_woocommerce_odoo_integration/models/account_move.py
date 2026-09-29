# -*- coding: utf-8 -*-
# See LICENSE file for full copyright and licensing details.
import json
import logging
from odoo import models, fields, _
from odoo.exceptions import UserError

_logger = logging.getLogger("WooCommerce")


class AccountMove(models.Model):
    _inherit = "account.move"

    woocommerce_refund_id = fields.Char("WooCommerce Refund ID")
    woocommerce_instance_id = fields.Many2one("woocommerce.instance.integration", "WooCommerce Instance")
    is_refunded_in_woocommerce = fields.Boolean("Refunded In Woo Commerce", default=False)

    def refund_in_woocommerce(self):
        for refund in self:

            # Must be a credit note
            if refund.move_type != "out_refund":
                raise UserError(_("Refund can only be processed for Credit Notes."))

            # Must have Woo Instance
            if not refund.woocommerce_instance_id:
                raise UserError(_("WooCommerce Instance not set on this Credit Note."))

            instance = refund.woocommerce_instance_id

            # Do not allow double refund
            if refund.is_refunded_in_woocommerce:
                raise UserError(_("Refund already synced to WooCommerce."))

            # Detect Woo Order
            orders = refund.invoice_line_ids.sale_line_ids.order_id.filtered(
                lambda o: o.woocommerce_order_id
            )
            if not orders:
                raise UserError(_("No related WooCommerce order found for this refund."))

            if len(orders) > 1:
                raise UserError(_(
                    "This credit note belongs to multiple Woo orders.\n"
                    "Please split the credit note and refund individually."
                ))

            order = orders[0]

            woo_tax_applied = order.woo_tax_applied
            # 3️⃣ Build refund line_items
            line_items = []

            for line in refund.invoice_line_ids:

                sale_lines = line.sale_line_ids.filtered(
                    lambda l: l.order_id.id == order.id and l.woocommerce_order_line_id
                )

                for sale_line in sale_lines:

                    refund_line = {
                        "id": str(sale_line.woocommerce_order_line_id),
                        "quantity": int(line.quantity),
                        "refund_total": str(abs(line.price_subtotal)),
                    }

                    # 4️⃣ Taxes (Woo requires tax line IDs)
                    if woo_tax_applied:
                        refund_taxes = []
                        for tax in line.tax_ids:
                            if tax.woocommerce_tax_id:
                                refund_taxes.append({
                                    "id": str(tax.woocommerce_tax_id.woocommerce_tax_id),
                                    "refund_total": str(
                                        abs(line.price_subtotal * tax.amount / 100)
                                    )
                                })

                        if not refund_taxes and sale_line.woo_tax_ids:
                            refund_taxes = self._build_refund_tax_from_woo_tax_ids(
                                sale_line, abs(line.price_subtotal)
                            )

                        if refund_taxes:
                            refund_line["refund_tax"] = refund_taxes

                    line_items.append(refund_line)

            # Woo requires positive amount
            amount = abs(refund.amount_total) if woo_tax_applied else abs(refund.amount_untaxed)

            payload = {
                "amount": str(amount),
                "reason": refund.ref or refund.name or "Refund created in Odoo",
                "api_refund": False,
                "line_items": line_items
            }

            # Build API URL
            refund_url = f"{instance.woocommerce_url}/wp-json/wc/v3/orders/{order.woocommerce_order_id}/refunds"

            # Call WooCommerce API (using your common method)
            response_status, response_data, next_page_link = instance.woocommerce_api_calling_process(
                "POST", refund_url, json.dumps(payload), False
            )

            if not response_status:
                raise UserError(_("WooCommerce Refund Failed:\n%s") % response_data.text)

            # Save refund ID if WooCommerce gives one
            refund.woocommerce_refund_id = response_data.get("id")

            refund.is_refunded_in_woocommerce = True

        return True

    def _build_refund_tax_from_woo_tax_ids(self, sale_line, refund_subtotal):
        """
        Build Woo refund_tax using stored woo_tax_ids JSON
        Used when Odoo tax is not mapped to Woo tax
        """
        refund_taxes = []
        woo_tax_ids = sale_line.woo_tax_ids

        if not woo_tax_ids:
            return refund_taxes

        for tax in woo_tax_ids:
            refund_taxes.append({
                "id": str(tax.woocommerce_tax_id),  # Woo tax rate ID
                "refund_total": str(abs(refund_subtotal * tax.amount / 100))
            })

        return refund_taxes
