from odoo import fields, models, _
from odoo.exceptions import UserError

from ..models.packeta_api import PacketaError


class PacketaStoredUntilWizard(models.TransientModel):
    _name = 'packeta.stored.until.wizard'
    _description = "Packeta: Change Storage Time"

    packet_id = fields.Many2one('packeta.packet', string="Packet", required=True, readonly=True)
    stored_until = fields.Date(string="Stored Until", required=True,
                               help="New last day the recipient can collect the packet at the pickup point.")

    def action_confirm(self):
        """packetSetStoredUntil, then the status is read again (the new date is confirmed by Packeta)."""
        self.ensure_one()
        packet = self.packet_id
        if packet.state != 'active':
            raise UserError(_("The packet %s is cancelled.", packet.barcode))
        try:
            packet._get_client().packet_set_stored_until(packet.packet_id,
                                                         fields.Date.to_string(self.stored_until))
        except PacketaError as error:
            raise UserError(_("Packeta could not change the storage time of %(barcode)s:\n%(error)s",
                              barcode=packet.barcode, error=error.message))
        packet._packeta_refresh_status()
        packet.picking_id.message_post(body=_("Packeta storage time of %(barcode)s changed to %(date)s.",
                                              barcode=packet.barcode, date=self.stored_until))
        return {'type': 'ir.actions.act_window_close'}
