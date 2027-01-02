from os.path import commonprefix

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class EcontPickupPoint(models.Model):
    _name = 'econt.pickup.point'
    _description = "Econt Pickup Point Location Details"

    name = fields.Char(string="Point Name")
    point_identifier = fields.Char(string="Office Code", help="Econt office code, sent as receiverOfficeCode.")
    street = fields.Char(string="Street")
    zip = fields.Char(string="Zip")
    city = fields.Char(string="City")
    country_id = fields.Many2one(comodel_name='res.country', string="Country")
    sale_order_id = fields.Many2one("sale.order", string="Sales Order", ondelete='cascade')
    is_selected = fields.Boolean(
        string="Selected", compute='_compute_is_selected', help="This pickup point is selected on the sales order.")

    @api.depends('sale_order_id.econt_set_pickup_point_id')
    def _compute_is_selected(self):
        for point in self:
            point.is_selected = point == point.sale_order_id.econt_set_pickup_point_id

    def _econt_get_pickup_location_data(self):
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
        self.sale_order_id.pickup_location_data = self._econt_get_pickup_location_data()
        self.sale_order_id.econt_set_pickup_point_id = self
        self.sale_order_id.recompute_delivery_price = self.sale_order_id.delivery_set

    def _econt_get_opening_hours(self, office):
        """ Econt business hours -> Odoo pickup popup format.
            Odoo: {'0': ['09:00 - 18:00'], ..., '6': []}, 0 = Monday, empty list = Closed.
            Econt: normalBusinessHours = Monday to Friday, halfDayBusinessHours = Saturday, empty = closed. """
        event = self.env['econt.tracking.event']
        hours = {}
        for day_type in ('normal', 'halfDay'):
            start = event.econt_format_date(office.get('%sBusinessHoursFrom' % day_type), "%H:%M")
            end = event.econt_format_date(office.get('%sBusinessHoursTo' % day_type), "%H:%M")
            hours[day_type] = ["%s - %s" % (start[:5], end[:5])] if start and end else []
        opening_hours = {str(day): hours['normal'] for day in range(5)}
        opening_hours.update({'5': hours['halfDay'], '6': []})
        return opening_hours

    def get_locations(self, order, partner=None, carrier=None):
        """ Return the Econt offices / automatic post stations close to `partner`
            (default: the order's delivery address). """
        carrier = carrier or order.carrier_id
        if not partner:
            partner = order.partner_shipping_id
            if partner.is_pickup_location:
                # after confirmation partner_shipping_id is the pickup point, use the original address
                partner = partner.parent_id or order.partner_id
        offices = []
        if partner.city:
            # offices sorted by distance from the delivery address
            response_status, response_data = carrier.econt_call_api(
                'Nomenclatures/AddressService.getNearestOffices.json',
                {'address': carrier.econt_get_address(partner), 'shipmentType': carrier.econt_shipment_type})
            if not response_status:
                raise ValidationError(response_data)
            offices = response_data.get('offices') or []
        if not offices:
            # search by zip only (pickup point map): getOffices needs the 3-letter code of the country
            response_status, response_data = carrier.econt_call_api(
                'Nomenclatures/NomenclaturesService.getCountries.json', {'GetCountriesRequest': ''})
            if not response_status:
                raise ValidationError(response_data)
            country_code = next((country.get('code3') for country in response_data.get('countries') or []
                                 if country.get('code2') == partner.country_id.code), False)
            if not country_code:
                raise ValidationError(_("Econt does not deliver to %s.", partner.country_id.name or ''))
            response_status, response_data = carrier.econt_call_api(
                'Nomenclatures/NomenclaturesService.getOffices.json', {'countryCode': country_code})
            if not response_status:
                raise ValidationError(response_data)
            offices = response_data.get('offices') or []
            zip_code = (partner.zip or '').replace(' ', '')

            def zip_distance(office):
                office_zip = str((((office.get('address') or {}).get('city')) or {}).get('postCode') or '')
                difference = (abs(int(office_zip) - int(zip_code))
                              if office_zip.isdigit() and zip_code.isdigit() else 0)
                return -len(commonprefix([office_zip, zip_code])), difference

            offices = sorted(offices, key=zip_distance)

        if carrier.econt_pickup_type == 'office':
            offices = [office for office in offices if not office.get('isAPS')]
        elif carrier.econt_pickup_type == 'aps':
            offices = [office for office in offices if office.get('isAPS')]
        if not offices:
            raise ValidationError(_("Econt returned no pickup point near %(zip)s %(city)s.",
                                    zip=partner.zip or '', city=partner.city or ''))
        locations = []
        for office in offices[:30]:
            address = office.get('address') or {}
            city = address.get('city') or {}
            location = address.get('location') or {}
            street = " ".join(filter(None, [address.get('street'), address.get('num')]))
            locations.append({
                'id': str(office.get('code') or ''),
                'name': office.get('nameEn') or office.get('name') or '',
                'street': address.get('fullAddressEn') or address.get('fullAddress') or street
                          or address.get('other') or '',
                'city': city.get('nameEn') or city.get('name') or '',
                'zip_code': str(city.get('postCode') or ''),
                'country_code': (city.get('country') or {}).get('code2') or partner.country_id.code or '',
                'state': False,
                'latitude': str(location.get('latitude') or ''),
                'longitude': str(location.get('longitude') or ''),
                'opening_hours': self._econt_get_opening_hours(office),
            })
        return locations
