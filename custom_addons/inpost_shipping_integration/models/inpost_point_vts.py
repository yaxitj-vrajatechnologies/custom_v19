from odoo import api, fields, models


class InpostPointVts(models.Model):
    _name = 'inpost.point.vts'
    _description = "InPost Point"
    _order = 'distance, id'

    sale_order_id = fields.Many2one('sale.order', string="Sales Order", ondelete='cascade', index='btree_not_null',
                                    help="Sales order for which this InPost point was found.")
    name = fields.Char(string="Point Code", required=True,
                       help="InPost point code (for example IT_ITMIL23621). It is sent to InPost as the target point.")
    location_description = fields.Char(string="Location",
                                       help="Description of where the point is placed, as given by InPost.")
    street = fields.Char(string="Street", help="Street and building number of the point.")
    zip = fields.Char(string="Zip", help="Post code of the point.")
    city = fields.Char(string="City", help="City of the point.")
    distance = fields.Float(string="Distance (km)", digits=(16, 2),
                            help="Distance between the delivery address post code and the point.")
    opening_hours = fields.Char(string="Opening Hours", help="Opening hours of the point, as given by InPost.")
    is_selected = fields.Boolean(string="Selected", compute='_compute_is_selected',
                                 help="Shows whether this point is the selected one of the sales order.")

    @api.depends('name', 'street', 'city')
    def _compute_display_name(self):
        for point in self:
            address = ", ".join(filter(None, [point.street, point.city]))
            point.display_name = "%s - %s" % (point.name, address) if address else point.name

    @api.depends('sale_order_id.pickup_location_data')
    def _compute_is_selected(self):
        for point in self:
            point.is_selected = (point.sale_order_id.pickup_location_data or {}).get('id') == point.name

    def action_inpost_select_point(self):
        """ Set the point on the sales order, in the same format as the website checkout """
        self.ensure_one()
        order = self.sale_order_id
        location = {
            'id': self.name,
            'name': "InPost %s" % self.name,
            'street': self.street or '',
            'city': self.city or '',
            'zip_code': self.zip or '',
            'country_code': self.name[:2],  # InPost point codes start with the country: IT_ITMIL23621
            'state': False,
        }
        order.pickup_location_data = location
        customer = order.partner_shipping_id
        while customer.is_pickup_location and customer.parent_id:
            customer = customer.parent_id
        if order.state != 'sale':
            # Odoo creates the address of the point when the order is confirmed
            if order.partner_shipping_id != customer:
                order.partner_shipping_id = customer
            return True

        # The order is already confirmed: move its delivery orders to the new point, except the shipped ones
        partner = self.env['res.partner'].search([
            ('parent_id', '=', customer.id), ('is_pickup_location', '=', True), ('name', '=', location['name']),
        ], limit=1) or self.env['res.partner'].sudo().create({
            'parent_id': customer.id,
            'type': 'delivery',
            'name': location['name'],
            'street': location['street'],
            'city': location['city'],
            'zip': location['zip_code'],
            'country_id': self.env['res.country'].search([('code', '=', location['country_code'])], limit=1).id,
            'email': customer.email,
            'phone': customer.phone,
            'is_pickup_location': True,
        })
        shipped = [(picking, picking.partner_id) for picking in order.picking_ids
                   if picking.carrier_tracking_ref or picking.state == 'cancel']
        order.with_context(update_delivery_shipping_partner=True).write({'partner_shipping_id': partner.id})
        for picking, address in shipped:
            picking.partner_id = address
        return True
