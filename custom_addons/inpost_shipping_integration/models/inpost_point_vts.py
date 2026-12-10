from odoo import api, fields, models


class InpostPointVts(models.Model):
    _name = 'inpost.point.vts'
    _description = "InPost Point"
    _order = 'distance, id'

    picking_id = fields.Many2one('stock.picking', string="Delivery Order", required=True, ondelete='cascade',
                                 help="Delivery order for which this InPost point was found.")
    name = fields.Char(string="Point Code", required=True,
                       help="InPost point code (for example KRA010). It is sent to InPost as the target point.")
    location_description = fields.Char(string="Location",
                                       help="Description of where the point is placed, as given by InPost.")
    street = fields.Char(string="Street", help="Street and building number of the point.")
    zip = fields.Char(string="Zip", help="Post code of the point.")
    city = fields.Char(string="City", help="City of the point.")
    distance = fields.Float(string="Distance (km)", digits=(16, 2),
                            help="Distance between the delivery address post code and the point.")
    opening_hours = fields.Char(string="Opening Hours", help="Opening hours of the point, as given by InPost.")
    is_selected = fields.Boolean(string="Selected", compute='_compute_is_selected',
                                 help="Shows whether this point is the selected target point of the delivery order.")

    @api.depends('name', 'street', 'city')
    def _compute_display_name(self):
        for point in self:
            address = ", ".join(filter(None, [point.street, point.city]))
            point.display_name = "%s - %s" % (point.name, address) if address else point.name

    @api.depends('picking_id.inpost_point_id')
    def _compute_is_selected(self):
        for point in self:
            point.is_selected = point.picking_id.inpost_point_id == point

    def action_inpost_select_point(self):
        self.ensure_one()
        self.picking_id.inpost_point_id = self
        return True
