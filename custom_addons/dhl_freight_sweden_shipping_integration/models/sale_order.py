from odoo import models, fields
from odoo.exceptions import UserError

class SaleOrder(models.Model):
    _inherit = "sale.order"

    dhl_freight_sweden_shipping_charge_ids = fields.One2many("dhl.freight.sweden.charge", "sale_order_id", string="DHL Freight Sweden Rate Matrix")
    dhl_freight_sweden_shipping_charge_id = fields.Many2one("dhl.freight.sweden.charge", string="DHL Freight Sweden Service",copy=False)

    # ── Service point (pickup location)
    dhl_freight_sweden_service_point_ids = fields.One2many(
        "dhl.freight.sweden.service.point", "sale_order_id", string="DHL Service Points", copy=False,
        help="Nearest DHL service points found for the delivery address. Click 'Set Location' on one of them.")
    dhl_freight_sweden_service_point_id = fields.Many2one(
        "dhl.freight.sweden.service.point", string="DHL Service Point", copy=False,
        help="Service point / parcel shop where DHL delivers the shipment (products 103 and 109 only).\n"
             "Leave empty for delivery to the recipient's address.")
    dhl_freight_sweden_carrier_use_locations = fields.Boolean(
        related="carrier_id.dhl_freight_sweden_provider_use_locations",
        string="DHL Carrier Use Pickup Point locations")

    def _dhl_freight_sweden_set_selected_location(self):
        """Website: store the pickup point the customer selected as the DHL service point of the order."""
        self.ensure_one()
        data = self.pickup_location_data if isinstance(self.pickup_location_data, dict) else {}
        self.dhl_freight_sweden_service_point_ids.unlink()
        if not data.get('id'):
            self.dhl_freight_sweden_service_point_id = False
            return
        additional_data = data.get('additional_data') or {}
        location = self.env['dhl.freight.sweden.service.point'].create({
            'sale_order_id': self.id,
            'code': data.get('id'),
            'name': data.get('name'),
            'street': data.get('street'),
            'zip': data.get('zip_code'),
            'city': data.get('city'),
            'country_code': data.get('country_code'),
            'location_type': additional_data.get('location_type'),
            'distance': additional_data.get('distance'),
            'distance_unit': additional_data.get('distance_unit'),
            'service_types': additional_data.get('service_types'),
            'cod_available': additional_data.get('cod_available'),
        })
        self.dhl_freight_sweden_service_point_id = location
        self.pickup_location_data = location._dhl_freight_sweden_get_pickup_location_data()

    def action_dhl_freight_sweden_find_service_points(self):
        """Button: search the nearest DHL service points for the delivery address."""
        self.ensure_one()
        carrier = self.carrier_id
        if carrier.delivery_type != 'dhl_freight_sweden_provider':
            raise UserError(self.env._("Please set a DHL Freight Sweden delivery method on the order first."))
        if not carrier.dhl_freight_sweden_provider_use_locations:
            raise UserError(self.env._("Enable 'Use Pickup Point locations' on the shipping method %s first "
                                       "(DHL Freight Sweden Configuration tab).", carrier.name))
        # after confirmation partner_shipping_id can be the pickup point, use the original address
        partner = carrier.dhl_freight_sweden_get_recipient_address(self.partner_shipping_id)
        error = carrier.check_address_details(partner, ['zip', 'city', 'country_id', 'street'])
        if error:
            raise UserError(self.env._("Recipient '%(name)s': %(error)s", name=partner.display_name, error=error))
        points = carrier.dhl_freight_sweden_find_service_points(partner)
        selected = self.dhl_freight_sweden_service_point_id
        (self.dhl_freight_sweden_service_point_ids - selected).unlink()
        self.env['dhl.freight.sweden.service.point'].create([{
            'sale_order_id': self.id,
            'code': point['id'],
            'name': point['name'],
            'street': point['street'],
            'zip': point['zip_code'],
            'city': point['city'],
            'country_code': point['country_code'],
            **point['additional_data'],
        } for point in points if point['id'] != selected.code])

    def _set_pickup_location(self, *args, **kwargs):
        res = super()._set_pickup_location(*args, **kwargs)
        # Website: store only the pickup point the customer selected
        for order in self.sudo():
            if order.carrier_id.delivery_type == 'dhl_freight_sweden_provider':
                order._dhl_freight_sweden_set_selected_location()
        return res

    def _get_pickup_locations(self, zip_code=None, country=None, **kwargs):
        self.ensure_one()
        if self.carrier_id.delivery_type == 'dhl_freight_sweden_provider':
            kwargs.setdefault('order', self)
        return super()._get_pickup_locations(zip_code=zip_code, country=country, **kwargs)
