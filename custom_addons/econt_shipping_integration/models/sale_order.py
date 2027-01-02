from odoo import fields, models
from odoo.exceptions import UserError


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    econt_pickup_point_ids = fields.One2many(
        comodel_name='econt.pickup.point', inverse_name='sale_order_id', copy=False, string="Econt Pickup Points",
        help="Econt offices and automatic post stations close to the delivery address (button 'Get Locations').")
    econt_set_pickup_point_id = fields.Many2one(
        comodel_name='econt.pickup.point', copy=False, string="Econt Pickup Point",
        help="Econt office or automatic post station the parcel is delivered to.")
    econt_carrier_use_locations = fields.Boolean(
        related='carrier_id.econt_use_locations', string="Econt Carrier Use Pickup Point locations")

    def _econt_create_pickup_points(self, locations):
        self.ensure_one()
        countries = {country.code: country.id for country in self.env['res.country'].search(
            [('code', 'in', [location.get('country_code') for location in locations])])}
        return self.env['econt.pickup.point'].create([{
            'point_identifier': location.get('id'),
            'name': location.get('name'),
            'street': location.get('street'),
            'zip': location.get('zip_code'),
            'city': location.get('city'),
            'country_id': countries.get(location.get('country_code')),
            'sale_order_id': self.id,
        } for location in locations])

    def _econt_set_selected_location(self):
        self.ensure_one()
        data = self.pickup_location_data if isinstance(self.pickup_location_data, dict) else {}
        self.econt_pickup_point_ids.unlink()
        if not data.get('id'):
            self.econt_set_pickup_point_id = False
            return
        location = self._econt_create_pickup_points([data])
        self.econt_set_pickup_point_id = location
        self.pickup_location_data = location._econt_get_pickup_location_data()
        if not self.delivery_set or self.state not in ('draft', 'sent'):
            return
        if self.website_id:
            # the price shown before the selection is the one of the closest office: use the price of the chosen one
            rate = self.carrier_id.rate_shipment(self)
            if rate.get('success'):
                self.with_context(keep_pickup_location=True).set_delivery_line(self.carrier_id, rate['price'])
        else:
            self.recompute_delivery_price = True

    def get_econt_locations(self):
        self.ensure_one()
        if self.carrier_id.delivery_type != 'econt':
            raise UserError(self.env._("Please set an Econt delivery method on the order first."))
        locations = self.env['econt.pickup.point'].get_locations(self)
        selected = self.econt_set_pickup_point_id
        (self.econt_pickup_point_ids - selected).unlink()
        self._econt_create_pickup_points(
            [location for location in locations if location['id'] != selected.point_identifier])

    def _set_pickup_location(self, *args, **kwargs):
        res = super()._set_pickup_location(*args, **kwargs)
        # Website / pickup point map: store only the pickup point that was selected
        for order in self.sudo():
            if order.carrier_id.delivery_type == 'econt':
                order._econt_set_selected_location()
        return res

    def _get_pickup_locations(self, zip_code=None, country=None, **kwargs):
        self.ensure_one()
        if self.carrier_id.delivery_type == 'econt':
            kwargs.setdefault('order', self)
        return super()._get_pickup_locations(zip_code=zip_code, country=country, **kwargs)
