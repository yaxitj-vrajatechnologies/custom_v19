from odoo import _, api, fields, models, Command


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    correos_use_locations = fields.Boolean(compute='_compute_correos_use_locations',
                                          help="Set when the service of the shipping method delivers to an "
                                               "office or a Citypaq.")
    correos_point_ids = fields.One2many('correos.point.vts', 'sale_order_id', string="Correos Points", copy=False,
                                       help="Correos points found near the delivery address of the customer.")
    correos_selected_point = fields.Char(string="Selected Correos Point", compute='_compute_correos_selected_point',
                                        help="Point selected on this sales order or by the customer on the website. "
                                             "All delivery orders of this sales order are sent to it.")

    @api.depends('carrier_id.delivery_type', 'carrier_id.correos_provider_use_locations')
    def _compute_correos_use_locations(self):
        for order in self:
            order.correos_use_locations = (order.carrier_id.delivery_type == 'correos_provider'
                                          and order.carrier_id.correos_provider_use_locations)

    @api.depends('pickup_location_data', 'correos_use_locations')
    def _compute_correos_selected_point(self):
        for order in self:
            location = order.pickup_location_data if order.correos_use_locations else False
            order.correos_selected_point = ", ".join(
                location[key] for key in ('id', 'street', 'zip_code', 'city') if location.get(key)
            ) if isinstance(location, dict) else False

    def action_correos_search_points(self):
        """ Search the Correos points near the delivery address of the customer """
        self.ensure_one()
        # After the confirmation the delivery address is the point itself: use the address of the customer
        partner = self.partner_shipping_id
        while partner.is_pickup_location and partner.parent_id:
            partner = partner.parent_id
        points = self.carrier_id._correos_provider_get_close_locations(partner, all_points=True)
        if not points:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {'type': 'warning', 'message': _("Correos returned no point near this post code.")},
            }
        self.correos_point_ids.unlink()
        self.correos_point_ids = [Command.create({
            'name': point['id'],
            'point_name': point['name'],
            'street': point['street'],
            'zip': point['zip_code'],
            'city': point['city'],
            'opening_hours': point['additional_data']['opening_hours'],
        }) for point in points]
        return True

    def set_delivery_line(self, carrier, amount):
        """ A point of the previous Correos shipping method must not become the address of another carrier, but it is
            kept when only the shipping cost is updated """
        kept_locations = {}
        for order in self:
            if order.carrier_id.delivery_type != 'correos_provider':
                continue
            if order.carrier_id == carrier:
                kept_locations[order] = order.pickup_location_data
            else:
                order.pickup_location_data = False
                order.correos_point_ids.unlink()
        result = super().set_delivery_line(carrier, amount)
        # website_sale empties the point when it removes the old delivery line: write it back
        for order, location in kept_locations.items():
            if location:
                order.pickup_location_data = location
        return result
