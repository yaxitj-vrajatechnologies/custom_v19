from odoo import api, fields, models, _
from odoo.exceptions import UserError


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    post_at_pickup_point_ids = fields.One2many('post.at.pickup.point', 'sale_order_id', copy=False,
                                               string="Post-AT Pickup Locations",
                                               help="Post pickup locations close to the zip code of the delivery address.")
    post_at_selected_location = fields.Char(string="Selected Location", compute='_compute_post_at_selected_location',
                                            help="Pickup location selected here or by the customer on the website.")
    post_at_carrier_use_locations = fields.Boolean(related='carrier_id.post_at_use_locations')

    @api.depends('pickup_location_data')
    def _compute_post_at_selected_location(self):
        for order in self:
            location = order.pickup_location_data
            order.post_at_selected_location = location and "%s, %s, %s %s (%s)" % (
                location.get('name'), location.get('street'), location.get('zip_code'), location.get('city'), location.get('id'))

    def get_post_at_locations(self):
        self.ensure_one()
        if not self.carrier_id.post_at_use_locations:
            raise UserError(_("Enable 'Use Pickup Point Locations' on the shipping method %s first.", self.carrier_id.name))
        partner = self.partner_shipping_id
        if partner.is_pickup_location:
            # After the confirmation the delivery address is the pickup location, use the address of the customer
            partner = partner.parent_id
        self.post_at_pickup_point_ids.unlink()
        self.env['post.at.pickup.point'].create([{
            'name': location['name'],
            'point_identifier': location['id'],
            'street': location['street'],
            'zip': location['zip_code'],
            'city': location['city'],
            'sale_order_id': self.id,
        } for location in self.env['post.at.pickup.point'].get_locations(self.carrier_id, partner)])
