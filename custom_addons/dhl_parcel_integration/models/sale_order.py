from odoo import fields, models
from odoo.exceptions import UserError


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    dhl_parcel_pickup_point_ids = fields.One2many(comodel_name='dhl.parcel.pickup.point',
                                                  inverse_name='sale_order_id',
                                                  help="List Of All The Pickup Point Based On The Selected "
                                                       "Shipping Method",
                                                  copy=False,
                                                  string="DHL Pickup Points")
    dhl_parcel_set_pickup_point_id = fields.Many2one(comodel_name='dhl.parcel.pickup.point', copy=False,
                                                     help="Set Pickup Point As Location",
                                                     string="Locations")
    dhl_parcel_carrier_use_locations = fields.Boolean(related='carrier_id.dhl_parcel_use_locations',
                                                      string="DHL Carrier Use Pickup Point locations")

    def _dhl_parcel_set_selected_location(self):
        self.ensure_one()
        data = self.pickup_location_data if isinstance(self.pickup_location_data, dict) else {}
        self.dhl_parcel_pickup_point_ids.unlink()
        if not data.get('id'):
            self.dhl_parcel_set_pickup_point_id = False
            return
        country = self.env['res.country'].search([('code', '=', data.get('country_code'))], limit=1)
        location = self.env['dhl.parcel.pickup.point'].create({
            'point_identifier': data.get('id'),
            'name': data.get('name'),
            'street': data.get('street'),
            'zip': data.get('zip_code'),
            'city': data.get('city'),
            'country_id': country.id,
            'sale_order_id': self.id,
        })
        self.dhl_parcel_set_pickup_point_id = location
        self.pickup_location_data = location._dhl_parcel_get_pickup_location_data()

    def get_dhl_parcel_locations(self):
        self.ensure_one()
        if self.carrier_id.delivery_type != 'dhl_parcel':
            raise UserError(self.env._("Please set a DHL Parcel delivery method on the order first."))
        if not self.carrier_id.dhl_parcel_use_locations:
            raise UserError(self.env._("Enable 'Use Pickup Point locations' on the shipping method %s first "
                                       "(DHL Configuration tab).", self.carrier_id.name))
        partner = self.partner_shipping_id
        if self.pickup_location_data and self.state not in ('draft', 'sent'):
            # after confirmation partner_shipping_id is the pickup point, use the original address
            partner = partner.parent_id or self.partner_id
        shops = self.env['dhl.parcel.pickup.point'].get_locations(self)
        if not shops:
            raise UserError(self.env._("No DHL Pickup locations found for partner %s.", partner.display_name))
        selected = self.dhl_parcel_set_pickup_point_id
        (self.dhl_parcel_pickup_point_ids - selected).unlink()
        countries = {c.code: c.id for c in self.env['res.country'].search(
            [('code', 'in', [shop['country_code'] for shop in shops])])}
        self.env['dhl.parcel.pickup.point'].create([{
            'point_identifier': shop['id'],
            'name': shop['name'],
            'street': shop['street'],
            'zip': shop['zip_code'],
            'city': shop['city'],
            'country_id': countries.get(shop['country_code']),
            'sale_order_id': self.id,
        } for shop in shops if shop['id'] != selected.point_identifier])

    def _set_pickup_location(self, *args, **kwargs):
        res = super()._set_pickup_location(*args, **kwargs)
        # Website: store only the pickup point the customer selected
        for order in self.sudo():
            if order.carrier_id.delivery_type == 'dhl_parcel':
                order._dhl_parcel_set_selected_location()
        return res

    def _get_pickup_locations(self, zip_code=None, country=None, **kwargs):
        self.ensure_one()
        if self.carrier_id.delivery_type == 'dhl_parcel':
            kwargs.setdefault('order', self)
        return super()._get_pickup_locations(zip_code=zip_code, country=country, **kwargs)
