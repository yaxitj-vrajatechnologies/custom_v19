# -*- coding: utf-8 -*-
from odoo import _, api, fields, models


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    no_of_packages = fields.Char(string="No Of Packages",default=1,copy=False)

    tnt_it_cash_on_delivery = fields.Boolean(
        string="TNT Cash On Delivery", copy=False,
        help="Tick to ask TNT to collect the COD Amount from the recipient on delivery.\n"
             "Domestic shipments only (Italy, San Marino, Vatican City). Printed on the TNT label as "
             "\"contrassegno\".\n"
             "The amount is per delivery order: a backorder starts empty and gets the value of its own products.")
    tnt_it_cod_amount = fields.Float(
        string="TNT COD Amount ", copy=False, digits=(13, 2),
        help="Amount in EUR that TNT collects from the recipient for this delivery order only.\n"
             "Filled automatically (tax included) from the sale order prices of the products in this delivery order "
             "when COD is ticked and the amount is 0; you can change it, your value is never overwritten.\n"
             "The sale order shipping charge is not included; add it here if the recipient must pay it.\n"
             "Limit: 99,999,999,999.99 EUR (TNT field: 11 digits + 2 decimals).")
    tnt_it_insurance = fields.Boolean(
        string="TNT Insurance", copy=False,
        help="Tick to insure this delivery order with TNT for the Insured Value.\n"
             "Insurance is an extra TNT service and must be active on your TNT contract.\n"
             "Note: the TNT label has no insurance box, so the insured value is not printed on the label; "
             "TNT keeps it with the consignment (visible in myTNT).")
    tnt_it_insurance_value = fields.Float(
        string="TNT Insured Value ", copy=False, digits=(13, 2),
        help="Value in EUR to insure for this delivery order only.\n"
             "Filled automatically (tax included) from the sale order prices of the products in this delivery order "
             "when Insurance is ticked and the value is 0; you can change it, your value is never overwritten.\n"
             "Limit: 99,999,999,999.99 EUR (TNT field: 11 digits + 2 decimals).")
    tnt_it_declared_value = fields.Float(
        string="TNT Declared Value ", copy=False, digits=(13, 2),
        help="Value in EUR of the goods in this delivery order, sent to TNT as the invoice value (customs).\n"
             "International shipments only (TNT: \"solo per internazionale\"); not sent for Italy, San Marino "
             "and Vatican City.\n"
             "If you leave it at 0, it is filled automatically (tax included) from the sale order prices of the "
             "products in this delivery order when the label is created; your own value is never overwritten.\n"
             "Limit: 99,999,999,999.99 EUR.")
    tnt_it_goods_description = fields.Char(
        string="TNT Goods Description", copy=False, size=30,
        help="Short description of the goods for customs on international shipments (TNT field goodsdesc).\n"
             "Maximum 30 characters. If empty, the product names of this delivery order are used (cut to 30 "
             "characters). Not sent for domestic shipments: the TNT domestic label does not print it.")
    tnt_it_is_international = fields.Boolean(
        string="TNT International Shipment", compute="_compute_tnt_it_is_international",
        help="True when TNT handles this delivery order as international (not Italy, San Marino or Vatican City).")

    @api.depends('partner_id.country_id', 'picking_type_id.warehouse_id.partner_id.country_id', 'carrier_id')
    def _compute_tnt_it_is_international(self):
        for picking in self:
            sender_id = picking.picking_type_id.warehouse_id.partner_id
            picking.tnt_it_is_international = bool(
                picking.carrier_id.delivery_type == 'tnt_it' and picking.partner_id.country_id
                and sender_id.country_id
                and picking.carrier_id.tnt_it_is_international(sender_id, picking.partner_id))

    def action_tnt_it_check_address(self):
        """Check the recipient town/ZIP/province with the TNT CheckAddress service and show the result"""
        self.ensure_one()
        is_valid, message = self.carrier_id.tnt_it_check_address(self)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {'title': _("TNT Address Check"),
                       'message': message,
                       'type': 'success' if is_valid else 'danger',
                       'sticky': not is_valid},
        }

    @api.onchange('tnt_it_cash_on_delivery')
    def _onchange_tnt_it_cash_on_delivery(self):
        """Suggest the COD amount from this delivery order only when no amount is set yet"""
        if self.tnt_it_cash_on_delivery and not self.tnt_it_cod_amount:
            self.tnt_it_cod_amount = self.tnt_it_get_order_value()

    @api.onchange('tnt_it_insurance')
    def _onchange_tnt_it_insurance(self):
        """Suggest the insured value from this delivery order only when no value is set yet"""
        if self.tnt_it_insurance and not self.tnt_it_insurance_value:
            self.tnt_it_insurance_value = self.tnt_it_get_order_value()

    def tnt_it_get_order_value(self):
        """Return the value in EUR (tax included) of the products in this delivery order,
        taken from the related sale order lines in proportion to the quantity of this delivery order,
        so a backorder only gets the value of its own products."""
        self.ensure_one()
        amount = 0.0
        sale_currency = self.sale_id.currency_id
        for move in self.move_ids.filtered(lambda m: m.state != 'cancel' and m.sale_line_id):
            sale_line = move.sale_line_id
            if sale_line.product_uom_qty:
                amount += sale_line.price_total / sale_line.product_uom_qty * move.product_uom_qty
        currency = self.company_id.currency_id
        if amount and sale_currency and sale_currency != currency:
            amount = sale_currency._convert(amount, currency, self.company_id, fields.Date.context_today(self))
        return currency.round(amount)
