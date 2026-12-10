import logging

from markupsafe import Markup

from odoo import api, fields, models, _
from odoo.exceptions import UserError

from .packeta_api import (PacketaError, as_list, PACKETA_TRACKING_URL, PACKETA_STATUS_CANCELLED,
                          PACKETA_STATUS_CODES, PACKETA_FINAL_STATUS_CODES)

_logger = logging.getLogger(__name__)


class PacketaPacket(models.Model):
    """One record per packet created at Packeta (one packet = one parcel = one label)."""
    _name = 'packeta.packet'
    _description = "Packeta Packet"
    _order = 'id desc'
    _rec_name = 'barcode'

    picking_id = fields.Many2one('stock.picking', string="Delivery Order", required=True,
                                 ondelete='cascade', index=True)
    company_id = fields.Many2one(related='picking_id.company_id', store=True)
    packet_type = fields.Selection([('outgoing', 'Shipment'), ('return', 'Return')], string="Type",
                                   default='outgoing', required=True, readonly=True)
    packet_id = fields.Char(string="Packet ID", required=True, index=True, readonly=True)
    barcode = fields.Char(string="Barcode", readonly=True, help="Tracking number, e.g. Z123456789")
    barcode_text = fields.Char(string="Barcode (text)", readonly=True)
    number = fields.Char(string="Order Number Sent", readonly=True,
                         help="The 'number' attribute sent to Packeta.")
    attempt = fields.Integer(string="Attempt", default=0, readonly=True,
                             help="0 for the first shipment, +1 each time the shipment was cancelled and re-sent.")
    consign_password = fields.Char(string="Consign Password", readonly=True,
                                   help="Return packets: password the customer gives at the Packeta point "
                                        "or Z-BOX to hand in the return without a label.")
    weight = fields.Float(string="Weight (kg)", readonly=True)
    value = fields.Float(string="Declared Value", readonly=True)
    cod = fields.Float(string="Cash on Delivery", readonly=True)
    currency = fields.Char(string="Currency", readonly=True)
    courier_number = fields.Char(string="Carrier Tracking Number", readonly=True,
                                 help="Number of the packet in the external carrier's system.")
    courier_tracking_url = fields.Char(string="Carrier Tracking URL", readonly=True)
    shipment_barcode = fields.Char(string="Shipment", readonly=True,
                                   help="Barcode of the Packeta shipment (handover) the packet belongs to.")
    state = fields.Selection([('active', 'Active'), ('cancelled', 'Cancelled')],
                             default='active', required=True, readonly=True)
    status_code = fields.Integer(string="Status Code", readonly=True)
    status_text = fields.Char(string="Packeta Status", readonly=True)
    status_date = fields.Char(string="Status Date", readonly=True)
    is_returning = fields.Boolean(string="Returning to Sender", readonly=True)
    stored_until = fields.Date(string="Stored Until", readonly=True,
                               help="Last day the recipient can collect the packet at the pickup point.")
    tracking_history = fields.Html(string="Tracking History", readonly=True, sanitize=True)
    tracking_url = fields.Char(string="Tracking URL", compute='_compute_tracking_url')

    @api.depends('barcode')
    def _compute_tracking_url(self):
        for packet in self:
            packet.tracking_url = PACKETA_TRACKING_URL % packet.barcode if packet.barcode else False

    # ------------------------------------------------------------------ #
    def _get_client(self):
        self.ensure_one()
        return self.picking_id.carrier_id._packeta_get_client(self.picking_id.company_id)

    def action_open_tracking(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_url', 'url': self.tracking_url, 'target': 'new'}

    def action_open_courier_tracking(self):
        self.ensure_one()
        if not self.courier_tracking_url:
            raise UserError(_("No carrier tracking link is available for this packet yet."))
        return {'type': 'ir.actions.act_url', 'url': self.courier_tracking_url, 'target': 'new'}

    def action_refresh_status(self):
        for packet in self:
            packet._packeta_refresh_status(raise_on_error=True, with_history=True)
        return True

    def action_packeta_set_stored_until(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Change Storage Time"),
            'res_model': 'packeta.stored.until.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_packet_id': self.id, 'default_stored_until': self.stored_until},
        }

    # ------------------------------------------------------------------ #
    # Status
    # ------------------------------------------------------------------ #
    @staticmethod
    def _packeta_status_is_cancelled(code, text):
        return code == PACKETA_STATUS_CANCELLED or 'cancel' in (text or '').lower()

    @api.model
    def _packeta_is_final(self, code):
        return code in PACKETA_FINAL_STATUS_CODES

    def _packeta_status_vals(self, data):
        try:
            code = int(data.get('statusCode') or 0)
        except (TypeError, ValueError):
            code = 0
        text = " - ".join(x for x in (data.get('codeText') or PACKETA_STATUS_CODES.get(code),
                                       data.get('statusText')) if x)
        vals = {
            'status_code': code,
            'status_text': text,
            'status_date': (data.get('dateTime') or '').replace('T', ' ') or False,
            'is_returning': str(data.get('isReturning') or '').lower() in ('true', '1'),
            'stored_until': data.get('storedUntil') or False,
        }
        if self._packeta_status_is_cancelled(code, text):
            vals['state'] = 'cancelled'
        return vals

    def _packeta_refresh_status(self, raise_on_error=False, with_history=False):
        """packetStatus (+ packetTracking / packetCourierTracking / packetInfo for the history)."""
        self.ensure_one()
        try:
            client = self._get_client()
            vals = self._packeta_status_vals(client.packet_status(self.packet_id))
            if with_history:
                vals['tracking_history'] = self._packeta_render_history(
                    client.packet_tracking(self.packet_id),
                    self._packeta_courier_history(client))
                if not self.courier_tracking_url and self.picking_id.carrier_id.packeta_delivery_mode != 'pudo':
                    vals.update(self._packeta_courier_info(client))
        except (PacketaError, UserError) as error:
            message = error.message if isinstance(error, PacketaError) else error.args[0]
            if raise_on_error:
                raise UserError(_("Packeta status error for %(barcode)s: %(error)s",
                                  barcode=self.barcode, error=message))
            _logger.warning("Packeta status refresh failed for %s: %s", self.barcode, message)
            return False
        self.write(vals)
        return True

    def _packeta_courier_history(self, client):
        if self.picking_id.carrier_id.packeta_delivery_mode == 'pudo':
            return []
        try:
            return client.packet_courier_tracking(self.packet_id)
        except PacketaError:
            return []  # the packet is not handed to the external carrier yet

    def _packeta_courier_info(self, client):
        """packetInfo: carrier tracking numbers and tracking URL of the external carrier."""
        try:
            info = client.packet_info(self.packet_id)
        except PacketaError:
            return {}
        vals = {}
        courier_info = (info.get('courierInfo') or {})
        for item in as_list(courier_info.get('courierInfoItem') if isinstance(courier_info, dict) else courier_info):
            if not isinstance(item, dict):
                continue
            numbers = item.get('courierTrackingNumbers') or item.get('courierNumbers') or {}
            number = as_list(numbers.get('courierTrackingNumber') or numbers.get('courierNumber')) \
                if isinstance(numbers, dict) else as_list(numbers)
            urls = item.get('courierTrackingUrls') or {}
            url_items = as_list(urls.get('courierTrackingUrl')) if isinstance(urls, dict) else as_list(urls)
            url = next((u.get('url') for u in url_items if isinstance(u, dict) and u.get('lang') == 'en'), False) \
                or next((u.get('url') for u in url_items if isinstance(u, dict) and u.get('url')), False)
            if number and not self.courier_number:
                vals['courier_number'] = number[0]
            if url:
                vals['courier_tracking_url'] = url
                break
        return vals

    @staticmethod
    def _packeta_render_history(records, courier_records):
        rows = []
        for rec in records or []:
            if isinstance(rec, dict):
                rows.append(((rec.get('dateTime') or '').replace('T', ' '), "Packeta",
                             rec.get('statusText') or rec.get('codeText') or ''))
        for rec in courier_records or []:
            if isinstance(rec, dict):
                rows.append(((rec.get('dateTime') or '').replace('T', ' '), rec.get('carrierClass') or _("Carrier"),
                             rec.get('externalStatusName') or rec.get('externalNote') or ''))
        if not rows:
            return False
        rows.sort(key=lambda row: row[0], reverse=True)
        body = Markup("").join(
            Markup("<tr><td>%s</td><td>%s</td><td>%s</td></tr>") % row for row in rows)
        return Markup("<table class='table table-sm'><thead><tr><th>%s</th><th>%s</th><th>%s</th></tr></thead>"
                      "<tbody>%s</tbody></table>") % (_("Date"), _("Source"), _("Status"), body)
