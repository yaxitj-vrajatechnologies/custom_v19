from odoo import fields, models, _
from odoo.exceptions import ValidationError
from requests import request


class DHLParcelPickupPoint(models.Model):
    _name = 'dhl.parcel.pickup.point'
    _description = "DHL Parcel Pickup Point Location Details"

    name = fields.Char(string="Point Name")
    point_identifier = fields.Char(string="Point ID",
                                   help="ID of the DHL ParcelShop / Parcelstation (e.g. 8004-NL-132825). "
                                        "It is sent as option PS input.")
    street = fields.Char(string="Street")
    zip = fields.Char(string="Zip")
    city = fields.Char(string="City")
    country_id = fields.Many2one(comodel_name='res.country')
    sale_order_id = fields.Many2one("sale.order", string="Sales Order", ondelete='cascade')

    def _dhl_parcel_get_pickup_location_data(self):
        """ Single format for sale.order.pickup_location_data (website and backend). """
        self.ensure_one()
        return {
            'id': self.point_identifier,
            'name': self.name,
            'street': self.street,
            'city': self.city,
            'zip_code': self.zip,
            'country_code': self.country_id.code,
            'state': False,
        }

    def set_location(self):
        self.ensure_one()
        self.sale_order_id.pickup_location_data = self._dhl_parcel_get_pickup_location_data()
        self.sale_order_id.dhl_parcel_set_pickup_point_id = self

    def _dhl_parcel_get_opening_hours(self, dhl_opening_times):
        """ DHL openingTimes -> Odoo pickup popup format.
            DHL: [{'weekDay': 1, 'timeFrom': '09:30:00.000', 'timeTo': '12:00:00.000'}, ...], 1 = Monday ... 7 = Sunday,
                 several periods of the same day are several items, a day without item = closed.
            Odoo: {'0': ['09:30 - 12:00', '13:00 - 18:00'], ..., '6': []}, 0 = Monday, empty list = Closed. """
        periods = []
        for opening_time in dhl_opening_times if isinstance(dhl_opening_times, list) else []:
            if not isinstance(opening_time, dict):
                continue
            try:
                week_day = int(opening_time.get('weekDay'))
            except (TypeError, ValueError):
                continue
            time_from = opening_time.get('timeFrom')
            time_to = opening_time.get('timeTo')
            if 1 <= week_day <= 7 and isinstance(time_from, str) and isinstance(time_to, str):
                periods.append((week_day, time_from[:5], time_to[:5]))
        if not periods:
            return {}
        opening_hours = {str(index): [] for index in range(7)}
        for week_day, time_from, time_to in sorted(periods):
            opening_hours[str(week_day - 1)].append("%s - %s" % (time_from, time_to))
        return opening_hours

    def get_locations(self, order, partner=None):
        """ Return the DHL ParcelShops close to `partner` (default: the order's delivery address).
            ParcelShop locator: GET /parcel-shop-locations/{countryCode} (public, no token needed). """
        if not partner:
            partner = order.partner_shipping_id
            if order.pickup_location_data and order.state not in ('draft', 'sent'):
                # after confirmation partner_shipping_id is the pickup point, use the original address
                partner = partner.parent_id or order.partner_id
        carrier = order.carrier_id
        country = partner.country_id
        zip_code = (partner.zip or '').replace(' ', '')
        city = partner.city or ''
        if not country or not (zip_code or city):
            raise ValidationError(_("Set the Country and the ZIP or City on the delivery address '%s' to search "
                                    "DHL ParcelShops.") % partner.display_name)
        # the zip code is enough to find the closest ParcelShops, the city is only used without zip code
        params = {'zipCode': zip_code} if zip_code else {'city': city}
        params.update({'limit': 10, 'showUnavailable': 'false'})
        api_url = carrier.get_dhlparcel_url() + "/parcel-shop-locations/%s" % country.code
        try:
            response = request(method='GET', url=api_url, params=params, headers={"Accept": "application/json"},
                               timeout=60)
        except Exception as e:
            raise ValidationError(_("Could not connect to DHL Parcel ParcelShop locator: %s") % e)
        if response.status_code != 200:
            raise ValidationError(_("DHL Parcel ParcelShop search failed (HTTP %s): %s")
                                  % (response.status_code, response.text))
        try:
            shops = response.json()
        except ValueError:
            shops = []
        shops = [shop for shop in shops if isinstance(shop, dict) and shop.get('id')] \
            if isinstance(shops, list) else []
        if not shops:
            raise ValidationError(_("DHL found no ParcelShop near %(zip)s %(city)s. Check the zip code and city "
                                    "of the delivery address of the customer.", zip=zip_code, city=city))
        locations = []
        for shop in shops:
            address = shop.get('address') or {}
            geo_location = shop.get('geoLocation') or {}
            locations.append({
                'id': str(shop['id']),
                'name': shop.get('name') or '',
                'street': ' '.join(part for part in (address.get('street'), address.get('number')) if part),
                'city': address.get('city') or '',
                'zip_code': address.get('zipCode') or address.get('postalCode') or '',
                'country_code': address.get('countryCode') or country.code or '',
                'state': False,
                'latitude': str(geo_location.get('latitude') or ''),
                'longitude': str(geo_location.get('longitude') or ''),
                'opening_hours': self._dhl_parcel_get_opening_hours(shop.get('openingTimes')),
            })
        return locations
