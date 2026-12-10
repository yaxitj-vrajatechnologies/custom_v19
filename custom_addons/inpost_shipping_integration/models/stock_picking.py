from collections import defaultdict

from odoo import _, api, fields, models, Command
from odoo.exceptions import UserError


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    inpost_use_locations = fields.Boolean(related='carrier_id.inpost_use_locations',
                                          help="Set when the InPost service of the carrier delivers to a parcel "
                                               "locker.")
    inpost_point_ids = fields.One2many('inpost.point.vts', 'picking_id', string="InPost Points", copy=False,
                                       help="InPost parcel lockers found near the delivery address.")
    inpost_point_id = fields.Many2one('inpost.point.vts', string="Selected InPost Point", copy=False,
                                      domain="[('picking_id', '=', id)]",
                                      help="Parcel locker selected on the delivery order. It is used instead of "
                                           "the locker chosen by the customer on the website.")
    inpost_target_point = fields.Char(string="InPost Target Point", compute='_compute_inpost_target_point',
                                      help="Code of the parcel locker the shipment is sent to: the point selected "
                                           "on the delivery order, else the point chosen on the sales order "
                                           "(website checkout).")
    inpost_shipment_ref = fields.Char(string="InPost Shipment Number", copy=False, readonly=True,
                                      help="InPost shipment number(s), comma separated. Used to update the "
                                           "status, download the label, cancel and create the dispatch order.")
    inpost_shipment_status = fields.Text(string="InPost Shipment Status", copy=False, readonly=True,
                                         help="Last status of each InPost shipment, as returned by InPost.")
    inpost_dispatch_order_ref = fields.Char(string="InPost Dispatch Order", copy=False, readonly=True,
                                            help="Number of the InPost dispatch order (courier pickup) that "
                                                 "includes the shipments of this delivery order.")

    @api.depends('inpost_point_id', 'sale_id.pickup_location_data', 'sale_id.carrier_id')
    def _compute_inpost_target_point(self):
        for picking in self:
            location = picking.sale_id.pickup_location_data if picking.sale_id.carrier_id.delivery_type == 'inpost' \
                else False
            website_point = location.get('id') if isinstance(location, dict) else False
            picking.inpost_target_point = picking.inpost_point_id.name or website_point or False

    def _inpost_get_shipment_ids(self):
        self.ensure_one()
        return [shipment_id.strip() for shipment_id in (self.inpost_shipment_ref or '').split(',')
                if shipment_id.strip()]

    def _inpost_get_tracking_numbers(self):
        self.ensure_one()
        return [number.strip() for number in (self.carrier_tracking_ref or '').split(',') if number.strip()]

    def _inpost_check_carrier(self):
        self.ensure_one()
        if self.carrier_id.delivery_type != 'inpost':
            raise UserError(_("Please set an InPost carrier on the delivery order %s.", self.name))
        return self.carrier_id

    def action_inpost_search_points(self):
        """ Search the parcel lockers near the delivery address """
        self.ensure_one()
        carrier = self._inpost_check_carrier()
        company = carrier._inpost_get_company(self.company_id)
        points = carrier._inpost_search_points(self.partner_id, company)
        if not points:
            raise UserError(_("No InPost parcel locker was found near the delivery address."))
        self.inpost_point_id = False
        self.inpost_point_ids.unlink()
        self.inpost_point_ids = [Command.create(carrier._inpost_prepare_point_values(point)) for point in points
                                 if point.get('name')]
        return True

    def action_inpost_update_status(self):
        """ Read the status of the InPost shipments; add tracking number and label once a shipment is confirmed """
        for picking in self:
            carrier = picking._inpost_check_carrier()
            if not picking.inpost_shipment_ref:
                raise UserError(_("The delivery order %s has no InPost shipment.", picking.name))
            new_tracking = carrier._inpost_update_picking(picking)[0]
            if new_tracking:
                picking.carrier_tracking_ref = ",".join(picking._inpost_get_tracking_numbers() + new_tracking)
                picking.message_post(body=_("InPost tracking number(s): %s", ", ".join(new_tracking)))
        return True

    def action_inpost_get_label(self):
        """ Download the labels of all confirmed InPost shipments again """
        for picking in self:
            carrier = picking._inpost_check_carrier()
            if not picking.inpost_shipment_ref:
                raise UserError(_("The delivery order %s has no InPost shipment.", picking.name))
            new_tracking = carrier._inpost_update_picking(picking, all_labels=True)[0]
            if new_tracking:
                picking.carrier_tracking_ref = ",".join(picking._inpost_get_tracking_numbers() + new_tracking)
        return True

    def action_inpost_cancel_shipment(self):
        """ Cancel InPost shipments that are not bought yet (no tracking number) """
        for picking in self:
            picking._inpost_check_carrier().inpost_cancel_shipment(picking)
        return True

    def action_inpost_create_dispatch_order(self):
        """ Order an InPost courier pickup for the confirmed shipments; one dispatch order per warehouse """
        pickings = self.filtered(lambda p: p.delivery_type == 'inpost' and p.inpost_shipment_ref
                                 and p.carrier_tracking_ref)
        if not pickings:
            raise UserError(_("Select delivery orders with a confirmed InPost shipment (with a tracking number)."))
        already_dispatched = pickings.filtered('inpost_dispatch_order_ref')
        if already_dispatched:
            raise UserError(_("These delivery orders are already in an InPost dispatch order: %s",
                              ", ".join(already_dispatched.mapped('name'))))
        groups = defaultdict(lambda: self.env['stock.picking'])
        for picking in pickings:
            groups[(picking.carrier_id, picking.company_id, picking.picking_type_id.warehouse_id)] |= picking
        for (carrier, company, warehouse), group in groups.items():
            carrier.inpost_create_dispatch_order(group)
        return True
