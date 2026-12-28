from odoo import _, api, fields, models, Command
from odoo.exceptions import ValidationError


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    inpost_use_locations = fields.Boolean(compute='_compute_inpost_use_locations',
                                          help="Set when the shipping method is InPost and 'Use Pickup Point "
                                               "locations' is enabled on it.")
    inpost_point_ids = fields.One2many('inpost.point.vts', 'sale_order_id', string="InPost Points", copy=False,
                                       help="InPost points found near the delivery address of the customer.")
    inpost_selected_point = fields.Char(string="Selected InPost Point", compute='_compute_inpost_selected_point',
                                        help="Point selected on this sales order or by the customer on the website. "
                                             "All delivery orders of this sales order are sent to it.")

    @api.depends('carrier_id.delivery_type', 'carrier_id.inpost_use_locations')
    def _compute_inpost_use_locations(self):
        for order in self:
            order.inpost_use_locations = (order.carrier_id.delivery_type == 'inpost'
                                          and order.carrier_id.inpost_use_locations)

    @api.depends('pickup_location_data', 'inpost_use_locations')
    def _compute_inpost_selected_point(self):
        for order in self:
            location = order.pickup_location_data if order.inpost_use_locations else False
            order.inpost_selected_point = ", ".join(
                location[key] for key in ('id', 'street', 'zip_code', 'city') if location.get(key)
            ) if isinstance(location, dict) else False

    def action_inpost_search_points(self):
        """ Search the InPost points near the delivery address of the customer """
        self.ensure_one()
        # After the confirmation the delivery address is the point itself: use the address of the customer
        partner = self.partner_shipping_id
        while partner.is_pickup_location and partner.parent_id:
            partner = partner.parent_id
        points = self.carrier_id._inpost_get_close_locations(partner)
        if not points:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {'type': 'warning', 'message': _("InPost returned no point near this post code.")},
            }
        self.inpost_point_ids.unlink()
        self.inpost_point_ids = [Command.create({
            'name': point['id'],
            'location_description': point['additional_data']['location_description'],
            'street': point['street'],
            'zip': point['zip_code'],
            'city': point['city'],
            'distance': point['additional_data']['distance'],
            'opening_hours': point['additional_data']['opening_hours'],
        }) for point in points]
        return True

    def set_delivery_line(self, carrier, amount):
        """ A point of the previous InPost shipping method must not become the address of another carrier, but it is
            kept when only the shipping cost is updated """
        kept_locations = {}
        for order in self:
            if order.carrier_id.delivery_type != 'inpost':
                continue
            if order.carrier_id == carrier:
                kept_locations[order] = order.pickup_location_data
            else:
                order.pickup_location_data = False
                order.inpost_point_ids.unlink()
        result = super().set_delivery_line(carrier, amount)
        # website_sale empties the point when it removes the old delivery line: write it back
        for order, location in kept_locations.items():
            if location:
                order.pickup_location_data = location
        return result

    def _check_cart_is_ready_to_be_paid(self):
        """ The website must not accept a payment while the InPost point is missing """
        super()._check_cart_is_ready_to_be_paid()
        if self.inpost_use_locations and not self.pickup_location_data:
            raise ValidationError(_("Please select an InPost point before you pay."))