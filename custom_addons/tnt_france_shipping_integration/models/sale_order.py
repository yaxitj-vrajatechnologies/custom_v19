from odoo import fields, models
from odoo.exceptions import UserError


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    tnt_fr_pickup_point_ids = fields.One2many(comodel_name='tnt.pickup.point', inverse_name='sale_order_id',
                                              help="List Of All The Pickup Point Based On The Selected Shipping Method",
                                              copy=False,
                                              string="TNT Pickup Points")
    tnt_fr_set_pickup_point_id = fields.Many2one(comodel_name='tnt.pickup.point', copy=False,
                                                 help="Set Pickup Point As Location",
                                                 string="Locations")
    tnt_fr_carrier_use_locations = fields.Boolean(related='carrier_id.tnt_fr_use_locations',
                                                  string="TNT Carrier Use Pickup Point locations")

    def _tnt_fr_set_selected_location(self):
        self.ensure_one()
        data = self.pickup_location_data if isinstance(self.pickup_location_data, dict) else {}
        self.tnt_fr_pickup_point_ids.unlink()
        if not data.get('id'):
            self.tnt_fr_set_pickup_point_id = False
            return
        country = self.env['res.country'].search([('code', '=', data.get('country_code'))], limit=1)
        location = self.env['tnt.pickup.point'].create({
            'point_identifier': data.get('id'),
            'point_type': self.carrier_id.tnt_fr_pickup_type,
            'name': data.get('name'),
            'street': data.get('street'),
            'street2': data.get('street2'),
            'zip': data.get('zip_code'),
            'city': data.get('city'),
            'country_id': country.id,
            'sale_order_id': self.id,
        })
        self.tnt_fr_set_pickup_point_id = location
        self.pickup_location_data = location._tnt_fr_get_pickup_location_data()

    def get_tnt_fr_locations(self):
        self.ensure_one()
        if self.carrier_id.delivery_type != 'tnt_fr':
            raise UserError(self.env._("Please set a TNT France delivery method on the order first."))
        if not self.carrier_id.tnt_fr_use_locations:
            raise UserError(self.env._("Enable 'Use Pickup Point locations' on the shipping method %s first "
                                       "(TNT Configuration tab).", self.carrier_id.name))
        partner = self.partner_shipping_id
        if self.pickup_location_data and self.state not in ('draft', 'sent'):
            # after confirmation partner_shipping_id is the pickup point, use the original address
            partner = partner.parent_id or self.partner_id
        shops = self.env['tnt.pickup.point'].get_locations(self)
        if not shops:
            raise UserError(self.env._("No TNT Pickup locations found for partner %s.", partner.display_name))
        selected = self.tnt_fr_set_pickup_point_id
        (self.tnt_fr_pickup_point_ids - selected).unlink()
        countries = {c.code: c.id for c in self.env['res.country'].search(
            [('code', 'in', [shop['country_code'] for shop in shops])])}
        self.env['tnt.pickup.point'].create([{
            'point_identifier': shop['id'],
            'point_type': self.carrier_id.tnt_fr_pickup_type,
            'name': shop['name'],
            'street': shop['street'],
            'street2': shop['street2'],
            'zip': shop['zip_code'],
            'city': shop['city'],
            'country_id': countries.get(shop['country_code']),
            'sale_order_id': self.id,
        } for shop in shops if shop['id'] != selected.point_identifier])

    def _set_pickup_location(self, *args, **kwargs):
        res = super()._set_pickup_location(*args, **kwargs)
        # Website: store only the pickup point the customer selected
        for order in self.sudo():
            if order.carrier_id.delivery_type == 'tnt_fr':
                order._tnt_fr_set_selected_location()
        return res

    def _get_pickup_locations(self, zip_code=None, country=None, **kwargs):
        self.ensure_one()
        if self.carrier_id.delivery_type == 'tnt_fr':
            kwargs.setdefault('order', self)
        return super()._get_pickup_locations(zip_code=zip_code, country=country, **kwargs)
