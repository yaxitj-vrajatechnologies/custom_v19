import logging

from odoo import api, fields, models, _
from odoo.exceptions import UserError

from .packeta_api import PacketaClient, PacketaError

_logger = logging.getLogger(__name__)


class PacketaCarrier(models.Model):
    """Packeta home delivery carriers and external carriers with pickup points.
    Synchronised from the Packeta carrier list (https://pickup-point.api.packeta.com/v5/<key>/carrier/json).
    The carrier id is sent as 'addressId' for home delivery and carrier pickup point packets."""
    _name = 'packeta.carrier'
    _description = "Packeta Carrier"
    _order = 'country_id, name'
    _rec_names_search = ['name', 'carrier_code']

    name = fields.Char(string="Carrier", required=True, readonly=True)
    carrier_code = fields.Integer(string="Carrier ID", required=True, readonly=True, index=True,
                                  help="Packeta carrier id, sent as 'addressId'.")
    country_id = fields.Many2one('res.country', string="Destination Country", readonly=True)
    currency = fields.Char(string="Currency", readonly=True, help="Currency accepted by the carrier.")
    max_weight = fields.Float(string="Max Weight (kg)", readonly=True)
    pickup_points = fields.Boolean(string="Pickup Points", readonly=True,
                                   help="The carrier delivers to its own pickup points (carrier pickup point mode). "
                                        "If not set, it is a home delivery carrier.")
    api_allowed = fields.Boolean(string="Carrier Label", readonly=True,
                                 help="The carrier's own label can be printed through the API.")
    separate_house_number = fields.Boolean(string="Separate House Number", readonly=True,
                                           help="The carrier requires the house number in a separate field.")
    customs_declarations = fields.Boolean(string="Customs Declaration", readonly=True,
                                          help="The carrier requires a customs declaration (outside the EU).")
    requires_email = fields.Boolean(string="Requires Email", readonly=True)
    requires_phone = fields.Boolean(string="Requires Phone", readonly=True)
    requires_size = fields.Boolean(string="Requires Size", readonly=True,
                                   help="Packet dimensions are mandatory for this carrier.")
    disallows_cod = fields.Boolean(string="No Cash on Delivery", readonly=True)
    active = fields.Boolean(default=True, help="Unavailable or removed carriers are archived by the synchronisation.")

    _carrier_code_uniq = models.Constraint('unique(carrier_code)', "This Packeta carrier already exists.")

    @api.depends('name', 'carrier_code')
    def _compute_display_name(self):
        for carrier in self:
            carrier.display_name = "[%s] %s" % (carrier.carrier_code, carrier.name)

    # ------------------------------------------------------------------ #
    # Synchronisation
    # ------------------------------------------------------------------ #
    @staticmethod
    def _packeta_bool(value):
        return str(value).strip().lower() in ('true', '1')

    @api.model
    def _packeta_sync_carriers(self, api_key):
        data = PacketaClient.download_feed(api_key, 'carrier')
        if isinstance(data, dict):
            data = data.get('carriers') or data.get('data') or list(data.values())
        countries = {c.code.lower(): c.id for c in self.env['res.country'].search([])}
        existing = {c.carrier_code: c for c in self.with_context(active_test=False).search([])}
        seen = set()
        to_create = []
        for item in data or []:
            if not isinstance(item, dict):
                continue
            try:
                code = int(item.get('id'))
            except (TypeError, ValueError):
                continue
            try:
                max_weight = float(item.get('maxWeight') or 0.0)
            except (TypeError, ValueError):
                max_weight = 0.0
            vals = {
                'name': item.get('name') or str(code),
                'carrier_code': code,
                'country_id': countries.get((item.get('country') or '').lower(), False),
                'currency': (item.get('currency') or '').upper(),
                'max_weight': max_weight,
                'pickup_points': self._packeta_bool(item.get('pickupPoints')),
                'api_allowed': self._packeta_bool(item.get('apiAllowed')),
                'separate_house_number': self._packeta_bool(item.get('separateHouseNumber')),
                'customs_declarations': self._packeta_bool(item.get('customsDeclarations')),
                'requires_email': self._packeta_bool(item.get('requiresEmail')),
                'requires_phone': self._packeta_bool(item.get('requiresPhone')),
                'requires_size': self._packeta_bool(item.get('requiresSize')),
                'disallows_cod': self._packeta_bool(item.get('disallowsCod')),
                'active': self._packeta_bool(item.get('available')),
            }
            seen.add(code)
            record = existing.get(code)
            if record:
                changed = {k: v for k, v in vals.items()
                           if (record[k].id if k == 'country_id' else record[k]) != v}
                if changed:
                    record.write(changed)
            else:
                to_create.append(vals)
        if to_create:
            self.create(to_create)
        obsolete = self.browse([rec.id for code, rec in existing.items() if code not in seen and rec.active])
        obsolete.write({'active': False})
        return len(seen)

    @api.model
    def _cron_packeta_sync_carriers(self):
        """Daily: carrier list + pickup points of the external carriers used by the delivery methods."""
        companies = self.env['res.company'].search([
            ('use_packeta_shipping_provider', '=', True), ('packeta_api_key', '!=', False)])
        for company in companies:
            try:
                company._packeta_sync_carriers()
                self.env.cr.commit()
            except (UserError, PacketaError) as error:
                self.env.cr.rollback()
                _logger.warning("Packeta carrier sync failed for company %s: %s", company.name, error)
        return True

    def action_view_pickup_points(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Pickup Points of %s", self.name),
            'res_model': 'packeta.pickup.point',
            'view_mode': 'list,form',
            'domain': [('packeta_carrier_id', '=', self.id)],
        }
