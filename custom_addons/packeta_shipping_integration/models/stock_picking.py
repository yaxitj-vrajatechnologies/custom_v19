import base64
import logging
from datetime import timedelta

from odoo import api, fields, models, _
from odoo.exceptions import UserError

from .packeta_api import PacketaError, PACKETA_FINAL_STATUS_CODES

_logger = logging.getLogger(__name__)


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    packeta_delivery_mode = fields.Selection(related='carrier_id.packeta_delivery_mode', string="Packeta Mode")
    packeta_packet_ids = fields.One2many('packeta.packet', 'picking_id', string="Packeta Packets", copy=False)
    packeta_has_active_packet = fields.Boolean(compute='_compute_packeta_has_active_packet')
    packeta_pickup_point_id = fields.Many2one(
        'packeta.pickup.point', string="Pickup Point", copy=False,
        compute='_compute_packeta_pickup_point_id', store=True, readonly=False,
        help="Packeta pickup point / Z-BOX or carrier pickup point the packet is sent to. Filled automatically "
             "with the point the customer selected on the website / sales order.")
    packeta_nearby_point_ids = fields.Many2many(
        'packeta.pickup.point', 'packeta_picking_nearby_point_rel', 'picking_id', 'point_id',
        string="Nearest Pickup Points", copy=False)
    packeta_currency = fields.Char(string="Currency", compute='_compute_packeta_currency')
    packeta_value = fields.Float(
        string="Declared Value", compute='_compute_packeta_value', store=True, readonly=False, copy=False,
        help="Value of the goods (tax included), used by Packeta for insurance. Must be greater than 0.")
    packeta_cod_amount = fields.Float(
        string="Cash on Delivery", compute='_compute_packeta_cod_amount', store=True, readonly=False, copy=False,
        help="Amount the recipient pays on delivery, 0 = no cash on delivery. Pre-filled with the unpaid amount "
             "of the sales order when the delivery method allows Cash on Delivery.")
    packeta_adult_content = fields.Boolean(
        string="Adult Content", compute='_compute_packeta_adult_content', store=True, readonly=False, copy=False,
        help="Packeta checks the recipient's ID (18+) on handover.")
    packeta_deliver_on = fields.Date(string="Deliver On", copy=False,
                                     help="Delayed delivery: Packeta delivers on or after this date "
                                          "(maximum 14 days ahead).")
    packeta_note = fields.Char(string="Note for Packeta", copy=False,
                               help="Sender's note printed on the label (max 128 characters, no \" or ; characters).")
    packeta_requires_customs = fields.Boolean(compute='_compute_packeta_requires_customs')
    packeta_customs_ead = fields.Selection([
        ('carrier', 'Carrier'), ('create', 'Packeta'), ('own', 'Own')],
        string="Customs Declaration", compute='_compute_packeta_customs_ead', store=True, readonly=False, copy=False,
        help="Carrier: the partner carrier clears the goods.\nPacketa: Packeta creates the export declaration "
             "(needs the invoice).\nOwn: own export declaration (needs the invoice, the MRN and the EAD).")
    packeta_customs_invoice_id = fields.Many2one(
        'account.move', string="Customs Invoice", copy=False,
        domain="[('move_type', '=', 'out_invoice'), ('state', '=', 'posted')]",
        help="Invoice sent with the customs declaration. Empty = the last posted invoice of the sales order.")
    packeta_customs_mrn = fields.Char(string="MRN", copy=False,
                                      help="Movement Reference Number (18 characters) of the own export declaration.")
    packeta_customs_ead_file = fields.Binary(string="EAD Document", copy=False, attachment=True)
    packeta_customs_ead_filename = fields.Char(copy=False)

    # ------------------------------------------------------------------ #
    # Computes
    # ------------------------------------------------------------------ #
    @api.depends('packeta_packet_ids.state', 'packeta_packet_ids.packet_type')
    def _compute_packeta_has_active_packet(self):
        for picking in self:
            picking.packeta_has_active_packet = any(
                p.state == 'active' and p.packet_type == 'outgoing' for p in picking.packeta_packet_ids)

    @api.depends('sale_id.pickup_location_data', 'carrier_id')
    def _compute_packeta_pickup_point_id(self):
        """Point selected by the customer in Odoo's location selector (website checkout / sales order)."""
        for picking in self:
            data = picking.sale_id.pickup_location_data or {}
            point_id = (data.get('additional_data') or {}).get('packeta_point_id') if isinstance(data, dict) else False
            point = self.env['packeta.pickup.point'].sudo().with_context(active_test=False).browse(
                point_id).exists() if point_id and picking.carrier_id.packeta_use_locations else False
            picking.packeta_pickup_point_id = point or picking.packeta_pickup_point_id

    @api.depends('sale_id.currency_id', 'company_id.currency_id')
    def _compute_packeta_currency(self):
        for picking in self:
            currency = picking.sale_id.currency_id or picking.company_id.currency_id
            picking.packeta_currency = currency.name if currency else False

    @api.depends('move_ids.product_uom_qty', 'move_ids.product_id', 'move_ids.state',
                 'move_ids.sale_line_id.price_total', 'move_ids.sale_line_id.product_uom_qty')
    def _compute_packeta_value(self):
        """Value (tax included) of the goods of this delivery order, from the sales order lines."""
        for picking in self:
            value = 0.0
            for move in picking.move_ids.filtered(lambda m: m.state != 'cancel'):
                line = move.sale_line_id
                if line and line.product_uom_qty:
                    qty = move.product_uom._compute_quantity(move.product_uom_qty, line.product_uom_id)
                    value += line.price_total / line.product_uom_qty * qty
                else:
                    value += move.product_id.lst_price * move.product_qty
            picking.packeta_value = round(value, 2)

    @api.depends('carrier_id.delivery_type', 'carrier_id.allow_cash_on_delivery', 'sale_id.amount_total',
                 'packeta_value')
    def _compute_packeta_cod_amount(self):
        """Cash on delivery: the unpaid amount of the sales order, collected with its first delivery order."""
        for picking in self:
            cod = 0.0
            carrier = picking.carrier_id
            if carrier.delivery_type == 'packeta' and carrier.allow_cash_on_delivery:
                sale = picking.sale_id
                if sale:
                    first = sale.picking_ids.filtered(
                        lambda p: p.picking_type_code == 'outgoing' and p.state != 'cancel').sorted('id')[:1]
                    if not first or first == picking:
                        cod = max(0.0, sale.amount_total - sale.amount_paid)
                else:
                    cod = picking.packeta_value
            picking.packeta_cod_amount = cod

    @api.depends('carrier_id.packeta_adult_content')
    def _compute_packeta_adult_content(self):
        for picking in self:
            picking.packeta_adult_content = picking.carrier_id.packeta_adult_content

    @api.depends('carrier_id.packeta_customs_ead')
    def _compute_packeta_customs_ead(self):
        for picking in self:
            picking.packeta_customs_ead = picking.carrier_id.packeta_customs_ead or 'carrier'

    @api.depends('carrier_id', 'partner_id.country_id', 'packeta_pickup_point_id')
    def _compute_packeta_requires_customs(self):
        for picking in self:
            requires = False
            if picking.carrier_id.delivery_type == 'packeta' and picking.carrier_id.packeta_delivery_mode != 'pudo':
                try:
                    requires = picking.carrier_id._packeta_destination_carrier(picking).customs_declarations
                except UserError:
                    requires = False
            picking.packeta_requires_customs = requires

    # ------------------------------------------------------------------ #
    # Buttons
    # ------------------------------------------------------------------ #
    def _packeta_check_carrier(self):
        self.ensure_one()
        if self.carrier_id.delivery_type != 'packeta':
            raise UserError(_("Please set a Packeta delivery method on this delivery order."))

    def action_packeta_validate(self):
        """Ask Packeta to validate the packet data. Creates NO packet, safe to use in production."""
        self._packeta_check_carrier()
        self.carrier_id.packeta_validate_picking(self)
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'title': _("Packeta"), 'type': 'success', 'sticky': False,
                       'message': _("Packeta accepted the packet data. Nothing was created at Packeta.")},
        }

    def action_packeta_find_pickup_points(self):
        """Nearest pickup points of the delivery address (the country's points are downloaded the first time)."""
        self._packeta_check_carrier()
        if self.packeta_delivery_mode not in ('pudo', 'carrier_pudo'):
            raise UserError(_("The delivery method does not deliver to pickup points."))
        address = self.carrier_id._packeta_recipient(self)[0]
        if not address.country_id or not (address.zip or address.city):
            raise UserError(_("The customer address needs a country and a zip code or city."))
        points = self.carrier_id._packeta_nearest_points(address.country_id, zip_code=address.zip,
                                                         city=address.city, company=self.company_id)
        if not points:
            raise UserError(_("No Packeta pickup point found near this delivery address in %s.",
                              address.country_id.name))
        self.packeta_nearby_point_ids = [fields.Command.set(points.ids)]
        return True

    def _packeta_attach(self, attachments, message):
        created = self.env['ir.attachment']
        for name, content in attachments:
            created |= self.env['ir.attachment'].create({
                'name': name, 'datas': base64.b64encode(content), 'res_model': self._name, 'res_id': self.id,
                'mimetype': 'text/plain' if name.endswith('.zpl') else 'application/pdf'})
        self.message_post(body=message, attachment_ids=created.ids)
        return created

    def action_packeta_print_label(self):
        """Download the label(s) of the active packets again and attach them to the delivery order."""
        self._packeta_check_carrier()
        packets = self.packeta_packet_ids.filtered(lambda p: p.state == 'active' and p.packet_type == 'outgoing')
        if not packets:
            raise UserError(_("There is no active Packeta packet on this delivery order."))
        client = self.carrier_id._packeta_get_client(self.company_id)
        attachments, warnings = self.carrier_id._packeta_get_label_attachments(self, packets, client)
        if not attachments:
            raise UserError("\n".join(warnings) or _("Packeta returned no label."))
        created = self._packeta_attach(attachments, _("Packeta label downloaded again."))
        return {'type': 'ir.actions.act_url', 'target': 'self',
                'url': '/web/content/%s?download=true' % created[0].id}

    def action_packeta_update_status(self):
        self._packeta_check_carrier()
        packets = self.packeta_packet_ids.filtered(lambda p: p.state == 'active')
        if not packets:
            raise UserError(_("There is no active Packeta packet on this delivery order."))
        packets.action_refresh_status()
        return True

    def action_packeta_create_return(self):
        """Packeta return packet (consign password + return label) for this delivery order."""
        self._packeta_check_carrier()
        self.carrier_id.packeta_get_return_label(self)
        return True

    def action_packeta_create_shipment(self):
        """createShipment: group the packets of the selected delivery orders under one barcode for the
        handover to the Packeta driver (one shipment per company)."""
        pickings = self.filtered(lambda p: p.carrier_id.delivery_type == 'packeta')
        if not pickings:
            raise UserError(_("Select delivery orders shipped with Packeta."))
        barcodes = []
        for company in pickings.company_id:
            company_pickings = pickings.filtered(lambda p: p.company_id == company)
            packets = company_pickings.packeta_packet_ids.filtered(
                lambda p: p.state == 'active' and p.packet_type == 'outgoing' and not p.shipment_barcode
                and p.status_code not in PACKETA_FINAL_STATUS_CODES)
            if not packets:
                continue
            client = company_pickings[0].carrier_id._packeta_get_client(company)
            try:
                shipment = client.create_shipment(packets.mapped('packet_id'))
            except PacketaError as error:
                raise UserError(_("Packeta could not create the shipment: %s", error.message))
            packets.write({'shipment_barcode': shipment['barcode']})
            barcodes.append(shipment['barcode'])
            attachments = []
            try:
                attachments = [("Packeta Shipment-%s.png" % shipment['barcode'], client.barcode_png(shipment['barcode']))]
            except PacketaError as error:
                _logger.warning("Packeta shipment barcode image not available: %s", error.message)
            for picking in packets.picking_id:
                picking.message_post(body=_("Packeta shipment %(barcode)s created with %(count)s packet(s).",
                                            barcode=shipment['barcode'], count=len(packets)),
                                     attachments=attachments)
        if not barcodes:
            raise UserError(_("There is no Packeta packet to hand over in the selected delivery orders "
                              "(already in a shipment, cancelled or delivered)."))
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'title': _("Packeta"), 'type': 'success', 'sticky': True,
                       'message': _("Packeta shipment created: %s", ", ".join(barcodes))},
        }

    # ------------------------------------------------------------------ #
    # Cron: keep the Packeta status of open packets up to date
    # ------------------------------------------------------------------ #
    @api.model
    def _cron_packeta_update_status(self, limit=200):
        since = fields.Datetime.now() - timedelta(days=60)
        packets = self.env['packeta.packet'].search([
            ('state', '=', 'active'),
            ('status_code', 'not in', list(PACKETA_FINAL_STATUS_CODES)),
            ('create_date', '>=', since),
        ], limit=limit, order='write_date asc')
        for packet in packets:
            try:
                if packet.picking_id.carrier_id.delivery_type == 'packeta':
                    packet._packeta_refresh_status()
            except Exception as error:  # one broken packet must not stop the others
                _logger.warning("Packeta status cron failed for %s: %s", packet.barcode, error)
        return True
