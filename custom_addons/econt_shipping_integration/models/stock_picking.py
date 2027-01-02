from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    econt_courier_request_id = fields.Char(
        string="Courier Request ID", copy=False, help="Number of the courier request, returned by Econt.")
    econt_courier_status = fields.Char(
        string="Courier Status", copy=False,
        help="Status of the courier request at Econt.\n"
             "unprocess: not processed yet\nprocess: assigned to a courier\ntaken: collected at your address\n"
             "reject: refused by Econt\nreject_client: cancelled by the client")
    econt_expected_delivery_date = fields.Char(
        string="Expected Delivery", copy=False, help="Expected delivery date returned by Econt.")
    econt_discount = fields.Char(
        string="Econt Discount", copy=False,
        help="Discount of your Econt contract for this shipment, returned by Econt. It is included in the shipping "
             "cost only when 'Negotiated Rate' is enabled on the shipping method.")
    econt_currency_id = fields.Many2one(
        'res.currency', compute='_compute_econt_currency_id', string="Econt Currency")
    econt_cod_amount = fields.Monetary(
        string="COD Amount", currency_field='econt_currency_id', copy=False,
        compute='_compute_econt_cod_amount', store=True, readonly=False,
        help="Amount Econt collects from the recipient for THIS delivery order (tax included).\n"
             "It is prefilled with the total of the sales order; you can change it.\n"
             "Backorders are not prefilled. Left at 0, it is filled with the value of the products of this delivery "
             "order when the shipment is created.\n"
             "Used only when 'Cash on Delivery' is enabled on the shipping method. Sent in EUR.")
    econt_declared_value = fields.Monetary(
        string="Declared Value", currency_field='econt_currency_id', copy=False,
        help="Value to insure for THIS delivery order.\n"
             "Left at 0, it is filled with the value of the products of this delivery order when the shipment is "
             "created; a value you enter is never overwritten.\n"
             "Used only when 'Declared Value (Insurance)' is enabled on the shipping method. Sent in EUR.")
    econt_customs_invoice = fields.Char(
        string="Customs Invoice", copy=False,
        help="Number and date of the invoice for the customs, for shipments that enter or leave the European Union "
             "(customsInvoice). Econt gives the date as dd.mm.yy, for example 31.12.21.")
    econt_pickup_point_id = fields.Many2one(
        related='sale_id.econt_set_pickup_point_id', string="Econt Pickup Point",
        help="Pickup point selected on the sales order or at the website checkout.")

    econt_carrier_cod = fields.Boolean(related='carrier_id.econt_cod', string="Econt Carrier COD")
    econt_carrier_declared_value = fields.Boolean(
        related='carrier_id.econt_declared_value', string="Econt Carrier Declared Value")
    econt_carrier_validate_address = fields.Boolean(
        related='carrier_id.econt_validate_address', string="Econt Carrier Validate Address")
    econt_carrier_use_locations = fields.Boolean(
        related='carrier_id.econt_use_locations', string="Econt Carrier Use Pickup Point locations")

    @api.depends('sale_id.currency_id', 'company_id.currency_id')
    def _compute_econt_currency_id(self):
        for picking in self:
            picking.econt_currency_id = picking.sale_id.currency_id or picking.company_id.currency_id

    @api.depends('sale_id', 'carrier_id', 'backorder_id')
    def _compute_econt_cod_amount(self):
        for picking in self:
            if picking.carrier_id.econt_cod and picking.sale_id and not picking.backorder_id:
                picking.econt_cod_amount = picking.sale_id.amount_total
            else:
                picking.econt_cod_amount = 0.0

    def action_econt_validate_address(self):
        """ Address validation of the sender and of the recipient (an office needs no validation) """
        self.ensure_one()
        carrier = self.carrier_id
        if carrier.econt_sender_type == 'address':
            carrier.econt_check_address(self.picking_type_id.warehouse_id.partner_id)
        if not carrier.econt_use_locations:
            carrier.econt_check_address(self.partner_id)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {'title': _("Econt address validation"),
                       'message': _("The addresses of this delivery order are valid for Econt."),
                       'type': 'success', 'sticky': False},
        }

    def get_econt_courier_status(self):
        """ Status of the courier request (getRequestCourierStatus) """
        self.ensure_one()
        response_status, response_data = self.carrier_id.econt_call_api(
            'Shipments/ShipmentService.getRequestCourierStatus.json',
            {'requestCourierIds': [self.econt_courier_request_id]})
        if not response_status:
            raise ValidationError(response_data)
        for result in response_data.get('requestCourierStatus') or []:
            if result.get('error'):
                raise ValidationError(_("Econt error: %s", self.carrier_id.econt_get_error_message(result['error'])))
            status = result.get('status') or {}
            self.econt_courier_status = " - ".join(
                filter(None, [status.get('status'), status.get('note'), status.get('reject_reason')]))
