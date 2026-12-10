from odoo import fields, models, _
from odoo.exceptions import UserError

from .packeta_api import PacketaClient, PacketaError, PACKETA_REST_URL


class ResCompany(models.Model):
    _inherit = 'res.company'

    use_packeta_shipping_provider = fields.Boolean(
        string="Use Packeta Shipping Provider?", copy=False, default=False,
        help="Enable this to use the Packeta shipping integration.")
    packeta_api_password = fields.Char(
        string="API Password", copy=False, groups="base.group_system",
        help="32 character API password (Packeta Client Section > User support > API credentials).")
    packeta_api_key = fields.Char(
        string="API Key", copy=False, groups="base.group_system",
        help="16 character API key (Packeta Client Section > User support). Needed to download the "
             "carrier list and the pickup points.")
    packeta_sender_label = fields.Char(
        string="Sender Indication", copy=False,
        help="Sender indication exactly as in Packeta Client Section > Senders (sent as 'eshop'). "
             "Can be overridden per delivery method. Use a dedicated TEST sender while testing.")
    packeta_api_url = fields.Char(
        string="API URL", copy=False, default=PACKETA_REST_URL,
        help="Packeta REST/XML endpoint. Packeta has no sandbox, the production URL is used for testing too.")
    packeta_point_country_ids = fields.Many2many(
        'res.country', 'packeta_company_point_country_rel', 'company_id', 'country_id',
        string="Pickup Point Countries", copy=False,
        help="Filled automatically: countries whose Packeta pickup points and Z-BOXes were downloaded the first "
             "time they were needed. The scheduled action keeps them up to date.")

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    def _packeta_check_api_key(self):
        self.ensure_one()
        company = self.sudo()
        if not company.packeta_api_key:
            raise UserError(_("Please enter the Packeta API key (16 characters) on company %s.", company.name))
        return company.packeta_api_key

    def _packeta_sync_carriers(self):
        """Carrier list + pickup points of the external carriers used by the delivery methods."""
        self.ensure_one()
        api_key = self._packeta_check_api_key()
        count = self.env['packeta.carrier'].sudo()._packeta_sync_carriers(api_key)
        delivery_methods = self.env['delivery.carrier'].sudo().search([
            ('delivery_type', '=', 'packeta'), ('packeta_delivery_mode', '=', 'carrier_pudo'),
            ('company_id', 'in', (False, self.id))])
        points = self.env['packeta.pickup.point'].sudo()._packeta_sync_carrier_points(
            api_key, delivery_methods.mapped('packeta_carrier_ids'))
        return count, points

    def _packeta_sync_pickup_points(self):
        self.ensure_one()
        api_key = self._packeta_check_api_key()
        if not self.packeta_point_country_ids:
            return 0
        return self.env['packeta.pickup.point'].sudo()._packeta_sync_packeta_points(
            api_key, self.packeta_point_country_ids)

    @staticmethod
    def _packeta_notification(message, notification_type='success'):
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'title': _("Packeta"), 'type': notification_type, 'sticky': False, 'message': message},
        }

    # ------------------------------------------------------------------ #
    # Buttons
    # ------------------------------------------------------------------ #
    def action_packeta_test_connection(self):
        """Safe credential check, nothing is created at Packeta.
        With a sender indication: senderGetReturnRouting checks the password AND the sender.
        Without: packetStatus on a non-existing packet (a wrong password gives IncorrectApiPasswordFault)."""
        self.ensure_one()
        company = self.sudo()
        if not company.packeta_api_password:
            raise UserError(_("Please enter the Packeta API password first."))
        client = PacketaClient(company.packeta_api_password, company.packeta_api_url)
        if company.packeta_sender_label:
            try:
                client.sender_get_return_routing(company.packeta_sender_label)
            except PacketaError as error:
                if error.fault == 'IncorrectApiPasswordFault':
                    raise UserError(_("Packeta rejected the API password: %s", error.message))
                if error.fault == 'SenderNotExists':
                    raise UserError(_("The sender indication '%s' does not exist in your Packeta account "
                                      "(Client Section > Senders).", company.packeta_sender_label))
                raise UserError(error.message)
            return self._packeta_notification(
                _("Connection successful, the API password and the sender indication are accepted."))
        try:
            client.packet_status("0")
        except PacketaError as error:
            if error.fault == 'IncorrectApiPasswordFault':
                raise UserError(_("Packeta rejected the API password: %s", error.message))
            if error.fault is None:
                raise UserError(error.message)
        return self._packeta_notification(_("Connection successful, the API password is accepted."))

    def action_packeta_sync_carriers(self):
        self.ensure_one()
        try:
            count, points = self._packeta_sync_carriers()
        except PacketaError as error:
            raise UserError(error.message)
        return self._packeta_notification(
            _("%(count)s Packeta carriers and %(points)s carrier pickup points synchronised.",
              count=count, points=points))
