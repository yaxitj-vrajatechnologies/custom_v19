import csv
import requests
from odoo import fields, models, _
from odoo.exceptions import ValidationError
from odoo.tools import ormcache


class PostATPickupPoint(models.Model):
    _name = 'post.at.pickup.point'
    _description = "Post-AT Pickup Location"

    name = fields.Char(string="Location Name")
    point_identifier = fields.Char(string="Branchkey", help="Code of the pickup location that is sent to Post.")
    street = fields.Char(string="Street")
    zip = fields.Char(string="Zip")
    city = fields.Char(string="City")
    sale_order_id = fields.Many2one("sale.order", string="Sale Order", ondelete='cascade')

    def set_location(self):
        self.ensure_one()
        self.sale_order_id.pickup_location_data = {
            'id': self.point_identifier,
            'name': self.name,
            'street': self.street,
            'city': self.city,
            'zip_code': self.zip,
            'country_code': 'AT',
            'state': False,
        }
        self.sale_order_id.picking_ids.filtered(
            lambda p: p.state != 'done' and p.carrier_id.post_at_use_locations).post_at_pickup_code = self.point_identifier

    @ormcache('today')
    def _post_at_get_location_list(self, today):
        """Post has no API to search locations, only this list. It is downloaded once a day."""
        try:
            response = requests.get("https://secure.post.at/downloads/DepositoriesV2.csv", timeout=60)
            response.raise_for_status()
        except requests.RequestException as e:
            raise ValidationError(_("The list of Post pickup locations could not be downloaded: %s", e))
        try:
            content = response.content.decode('utf-8-sig')
        except UnicodeDecodeError:
            content = response.content.decode('cp1252')
        locations = []
        for row in csv.DictReader(content.splitlines(), delimiter=';'):
            try:
                latitude = float(row['LatitudeWGS84'].replace(',', '.'))
                longitude = float(row['LongitudeWGS84'].replace(',', '.'))
            except (KeyError, AttributeError, ValueError):
                continue
            # Opening hours: day + V/N (morning/afternoon) + A/Z (from/to), e.g. MoVA;MoVZ;MoNA;MoNZ
            opening_hours = {}
            for index, day in enumerate(['Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So']):
                times = [row.get(day + key) for key in ('VA', 'VZ', 'NA', 'NZ')]
                times = [time for time in times if time]
                opening_hours[str(index)] = ["%s - %s" % period for period in zip(times[::2], times[1::2])]
            locations.append({
                'type': row['Type'],
                'id': row['BranchKey'],
                'name': row['BranchLongName'] or row['FirstLineOfAddress'],
                'street': ("%s %s" % (row['StreetName'], row['StreetNumber'] or '')).strip(),
                'city': row['City'],
                'zip_code': row['PostalCode'],
                'country_code': 'AT',
                'state': False,
                'latitude': str(latitude),
                'longitude': str(longitude),
                'opening_hours': opening_hours,
            })
        return locations

    def get_locations(self, carrier, partner):
        """Return the 10 Post locations closest to the zip code of the partner."""
        zip_code = (partner.zip or '').strip()
        if partner.country_id.code != 'AT' or not zip_code.isdigit():
            raise ValidationError(_("Post pickup locations are only available in Austria. "
                                    "Enter an Austrian zip code in the delivery address."))
        if carrier.post_at_pickup_service == '053':
            location_types = ['ParcelLocker']
        elif carrier.post_at_cod:
            # Cash on Delivery is not possible in Hermes PaketShops (HPS) and Paket Punkte (ParcelPoint)
            location_types = ['PostOffice']
        else:
            location_types = ['PostOffice', 'HPS', 'ParcelPoint']
        locations = [location for location in self._post_at_get_location_list(fields.Date.today())
                     if location['type'] in location_types and location['zip_code'].isdigit()]
        if not locations:
            raise ValidationError(_("No Post pickup locations were found."))
        # The list has no distances: start from the location with the closest zip code and sort by coordinates
        start = min(locations, key=lambda location: abs(int(location['zip_code']) - int(zip_code)))
        # One degree of longitude is about 0.67 of one degree of latitude in Austria
        locations.sort(key=lambda location: (
            location['zip_code'] != zip_code,
            (float(location['latitude']) - float(start['latitude'])) ** 2 +
            ((float(location['longitude']) - float(start['longitude'])) * 0.67) ** 2))
        return locations[:10]
