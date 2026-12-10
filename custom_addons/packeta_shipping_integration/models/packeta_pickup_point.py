import logging
import math
import re

from odoo import api, fields, models, Command, _
from odoo.exceptions import UserError

from .packeta_api import PacketaClient, PacketaError, PACKETA_FEED_LANGUAGES

_logger = logging.getLogger(__name__)

WEEKDAYS = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')


class PacketaPickupPoint(models.Model):
    """Packeta pickup points, Z-BOXes and the pickup points of external carriers.
    Synchronised from the Packeta feeds, as Packeta asks (feeds are cached, at least once a day)."""
    _name = 'packeta.pickup.point'
    _description = "Packeta Pickup Point"
    _order = 'country_id, city, name'
    _rec_names_search = ['name', 'code', 'zip', 'city', 'street']

    point_type = fields.Selection([
        ('branch', 'Packeta Pickup Point'),
        ('zbox', 'Packeta Z-BOX'),
        ('carrier', 'Carrier Pickup Point'),
    ], string="Type", required=True, readonly=True, index=True)
    code = fields.Char(string="Point ID", required=True, readonly=True, index=True,
                       help="Packeta point id (addressId) or the code of the carrier pickup point (carrierPickupPoint).")
    packeta_carrier_id = fields.Many2one('packeta.carrier', string="Carrier", readonly=True, index=True,
                                         ondelete='cascade', help="Only for carrier pickup points.")
    name = fields.Char(string="Name", readonly=True)
    street = fields.Char(string="Street", readonly=True)
    city = fields.Char(string="City", readonly=True)
    zip = fields.Char(string="Zip", readonly=True)
    zip_normalized = fields.Char(readonly=True, index=True)
    country_id = fields.Many2one('res.country', string="Country", readonly=True, index=True)
    latitude = fields.Float(string="Latitude", digits=(10, 7), readonly=True)
    longitude = fields.Float(string="Longitude", digits=(10, 7), readonly=True)
    max_weight = fields.Float(string="Max Weight (kg)", readonly=True)
    cod_allowed = fields.Boolean(string="Cash on Delivery", default=True, readonly=True,
                                 help="Cash on delivery packets can be delivered to this point.")
    opening_hours = fields.Json(string="Opening Hours (website)", readonly=True)
    opening_hours_text = fields.Text(string="Opening Hours", readonly=True)
    url = fields.Char(string="Website", readonly=True)
    active = fields.Boolean(default=True, help="Closed or no longer accepting points are archived by the synchronisation.")

    @api.depends('name', 'code', 'zip', 'city')
    def _compute_display_name(self):
        for point in self:
            point.display_name = "%s - %s (%s %s)" % (point.code, point.name or "", point.zip or "", point.city or "")

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _packeta_normalize_zip(value):
        return re.sub(r"[\s\-]", "", value or "").upper()

    @staticmethod
    def _packeta_float(value):
        try:
            return float(value or 0.0)
        except (TypeError, ValueError):
            return 0.0

    def _packeta_opening_hours_vals(self, hours):
        """Feed format {'regular': {'monday': '09:00–12:00, 13:00–17:00', ...}} ->
        Odoo location selector format {'0': ['09:00–12:00', '13:00–17:00'], ...} (0 = Monday)."""
        regular = hours.get('regular') if isinstance(hours, dict) else None
        if not isinstance(regular, dict):
            return False, False
        schedule, lines = {}, []
        for index, day in enumerate(WEEKDAYS):
            value = regular.get(day)
            periods = [p.strip() for p in value.split(',') if p.strip()] if isinstance(value, str) else []
            schedule[str(index)] = periods
            lines.append("%s: %s" % (day.capitalize(), ", ".join(periods) if periods else _("Closed")))
        return schedule, "\n".join(lines)

    @staticmethod
    def _packeta_feed_list(data, key=None):
        if isinstance(data, dict):
            data = data.get(key) if key and key in data else data.get('data', data)
            if isinstance(data, dict):
                data = list(data.values())
        return data if isinstance(data, list) else []

    def _packeta_upsert(self, values_list, domain):
        """Create / update the points of one feed and archive the ones that disappeared from it."""
        existing = {p.code: p for p in self.with_context(active_test=False).search(domain)}
        seen, to_create = set(), []
        for vals in values_list:
            if vals['code'] in seen:
                continue
            seen.add(vals['code'])
            record = existing.get(vals['code'])
            if not record:
                to_create.append(vals)
                continue
            changed = {}
            for key, value in vals.items():
                current = record[key]
                if isinstance(current, models.BaseModel):
                    current = current.id
                if current != value:
                    changed[key] = value
            if changed:
                record.write(changed)
        if to_create:
            self.create(to_create)
        obsolete = self.browse([p.id for code, p in existing.items() if code not in seen and p.active])
        obsolete.write({'active': False})
        return len(seen)

    # ------------------------------------------------------------------ #
    # Synchronisation
    # ------------------------------------------------------------------ #
    @api.model
    def _packeta_sync_packeta_points(self, api_key, countries):
        """Packeta pickup points (branch feed) and Z-BOXes (box feed) of the given countries."""
        language = (self.env.user.lang or 'en')[:2]
        language = language if language in PACKETA_FEED_LANGUAGES else 'en'
        total = 0
        for country in countries:
            for feed, point_type in (('branch', 'branch'), ('box', 'zbox')):
                data = PacketaClient.download_feed(api_key, feed, {'lang': language, 'country': country.code.lower()})
                values_list = []
                for item in self._packeta_feed_list(data):
                    if not isinstance(item, dict) or not item.get('id'):
                        continue
                    status = item.get('status') or {}
                    status_id = str(status.get('statusId') if isinstance(status, dict) else status or '1')
                    if status_id != '1' or str(item.get('displayFrontend', '1')) == '0':
                        continue  # not accepting packets (capacity, holiday, technical, closed)
                    schedule, text = self._packeta_opening_hours_vals(item.get('openingHours'))
                    values_list.append({
                        'point_type': point_type,
                        'code': str(item.get('id')),
                        'packeta_carrier_id': False,
                        'name': item.get('name') or item.get('place') or str(item.get('id')),
                        'street': item.get('street') or False,
                        'city': (item.get('city') or '').strip() or False,
                        'zip': item.get('zip') or False,
                        'zip_normalized': self._packeta_normalize_zip(item.get('zip')),
                        'country_id': country.id,
                        'latitude': self._packeta_float(item.get('latitude')),
                        'longitude': self._packeta_float(item.get('longitude')),
                        'max_weight': self._packeta_float(item.get('maxWeight')),
                        'cod_allowed': str(item.get('codAllowed', '1')) != '0',
                        'opening_hours': schedule,
                        'opening_hours_text': text,
                        'url': item.get('url') or False,
                        'active': True,
                    })
                total += self._packeta_upsert(values_list, [
                    ('point_type', '=', point_type), ('country_id', '=', country.id)])
        return total

    @api.model
    def _packeta_sync_carrier_points(self, api_key, packeta_carriers):
        """Pickup points of the external carriers (carrier_point feed), one call per carrier."""
        total = 0
        countries = {c.code.upper(): c.id for c in self.env['res.country'].search([])}
        for carrier in packeta_carriers.filtered('pickup_points'):
            data = PacketaClient.download_feed(api_key, 'carrier_point', {'ids': carrier.carrier_code})
            values_list = []
            for block in self._packeta_feed_list(data, 'carriers'):
                if not isinstance(block, dict) or str(block.get('id')) != str(carrier.carrier_code):
                    continue
                for item in block.get('points') or []:
                    if not isinstance(item, dict) or not item.get('code'):
                        continue
                    if str(item.get('displayFrontend', '1')) == '0':
                        continue
                    coordinates = item.get('coordinates') or {}
                    street = " ".join(x for x in (item.get('street'), item.get('streetNumber')) if x)
                    values_list.append({
                        'point_type': 'carrier',
                        'code': str(item.get('code')),
                        'packeta_carrier_id': carrier.id,
                        'name': "%s %s" % (carrier.name, item.get('code')),
                        'street': street or False,
                        'city': item.get('city') or False,
                        'zip': item.get('zip') or False,
                        'zip_normalized': self._packeta_normalize_zip(item.get('zip')),
                        'country_id': countries.get((item.get('country') or '').upper(), carrier.country_id.id),
                        'latitude': self._packeta_float(coordinates.get('latitude')),
                        'longitude': self._packeta_float(coordinates.get('longitude')),
                        'max_weight': carrier.max_weight,
                        'cod_allowed': not carrier.disallows_cod and item.get('payment') != 'None available',
                        'opening_hours': False,
                        'opening_hours_text': item.get('payment') and _("Payment: %s", item.get('payment')) or False,
                        'url': False,
                        'active': True,
                    })
            total += self._packeta_upsert(values_list, [
                ('point_type', '=', 'carrier'), ('packeta_carrier_id', '=', carrier.id)])
        return total

    @api.model
    def _packeta_ensure_country_points(self, company, country):
        """Download the Packeta pickup points and Z-BOXes of `country` the first time they are needed
        (website checkout, sales order or delivery order). Afterwards the scheduled action keeps the
        country up to date, so the feed is not downloaded again on each search."""
        company = company.sudo()
        if not country or country in company.packeta_point_country_ids:
            return False
        api_key = company._packeta_check_api_key()
        # one download at a time per company: a parallel request waits here, then finds the country
        self.env.cr.execute("SELECT id FROM res_company WHERE id = %s FOR NO KEY UPDATE", [company.id])
        company.invalidate_recordset(['packeta_point_country_ids'])
        if country in company.packeta_point_country_ids:
            return False
        try:
            self.sudo()._packeta_sync_packeta_points(api_key, country)
        except PacketaError as error:
            raise UserError(_("Could not download the Packeta pickup points of %(country)s: %(error)s",
                              country=country.name, error=error.message))
        company.packeta_point_country_ids = [Command.link(country.id)]
        return True

    @api.model
    def _cron_packeta_sync_pickup_points(self):
        """Packeta recommends refreshing the pickup point data 4 times a day."""
        companies = self.env['res.company'].search([
            ('use_packeta_shipping_provider', '=', True), ('packeta_api_key', '!=', False)])
        for company in companies:
            try:
                company._packeta_sync_pickup_points()
                self.env.cr.commit()
            except (UserError, PacketaError) as error:
                self.env.cr.rollback()
                _logger.warning("Packeta pickup point sync failed for company %s: %s", company.name, error)
        return True

    # ------------------------------------------------------------------ #
    # Search of the nearest points
    # ------------------------------------------------------------------ #
    @staticmethod
    def _packeta_distance(lat1, lon1, lat2, lon2):
        """Great-circle distance in km."""
        lat1, lon1, lat2, lon2 = map(math.radians, (lat1, lon1, lat2, lon2))
        a = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
        return 6371.0 * 2 * math.asin(min(1.0, math.sqrt(a)))

    @api.model
    def _packeta_find_nearest(self, domain, country, zip_code=None, city=None, limit=10):
        """Nearest points of `domain` around the zip code (or city) of an address.

        The address has no coordinates, so its position is the centre of the points that have the
        same zip code (then the same city, then the same 3 first zip characters). The points are
        then sorted by their distance to that position."""
        if not country:
            return self.browse()
        domain = list(domain) + [('country_id', '=', country.id)]
        zip_norm = self._packeta_normalize_zip(zip_code)
        anchors = self.browse()
        if zip_norm:
            anchors = self.search(domain + [('zip_normalized', '=', zip_norm)], limit=50)
        if not anchors and city:
            anchors = self.search(domain + [('city', '=ilike', city.strip())], limit=50)
        if not anchors and len(zip_norm) >= 3:
            anchors = self.search(domain + [('zip_normalized', '=like', zip_norm[:3] + '%')], limit=50)
        anchors = anchors.filtered(lambda p: p.latitude or p.longitude)
        if not anchors:
            return self.browse()
        lat = sum(anchors.mapped('latitude')) / len(anchors)
        lon = sum(anchors.mapped('longitude')) / len(anchors)
        candidates = self.browse()
        for box in (0.15, 0.5, 1.5):
            candidates = self.search(domain + [
                ('latitude', '>=', lat - box), ('latitude', '<=', lat + box),
                ('longitude', '>=', lon - box * 1.6), ('longitude', '<=', lon + box * 1.6)])
            if len(candidates) >= limit:
                break
        return candidates.sorted(lambda p: self._packeta_distance(lat, lon, p.latitude, p.longitude))[:limit]

    def _packeta_location_data(self):
        """Format expected by Odoo's location selector (website checkout and sales order)."""
        self.ensure_one()
        return {
            'id': '%s-%s' % (self.point_type, self.id),
            'name': self.name or self.code,
            'street': self.street or '',
            'city': self.city or '',
            'zip_code': self.zip or '',
            'country_code': self.country_id.code or '',
            'state': '',
            'latitude': str(self.latitude or 0.0),
            'longitude': str(self.longitude or 0.0),
            'opening_hours': self.opening_hours or {},
            'additional_data': {'packeta_point_id': self.id, 'packeta_code': self.code},
        }

    def action_packeta_select_point(self):
        """Select this point on the delivery order the search was made from (button in the result list)."""
        self.ensure_one()
        picking = self.env['stock.picking'].browse(self.env.context.get('packeta_picking_id')).exists()
        if not picking:
            raise UserError(_("Open the delivery order to select a Packeta pickup point."))
        if picking.carrier_tracking_ref:
            raise UserError(_("The shipment is already created, the pickup point can no longer be changed."))
        picking.packeta_pickup_point_id = self
        return True
