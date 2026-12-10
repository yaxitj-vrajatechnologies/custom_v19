from odoo import fields, models, _
import xml.etree.ElementTree as etree
from odoo.exceptions import ValidationError


class TntPickupPoint(models.Model):
    _name = 'tnt.pickup.point'
    _description = "TNT Pickup Point Location Details"

    name = fields.Char(string="Point Name")
    point_identifier = fields.Char(string="Point ID",
                                   help="XETT code of the partner shop or PEX code of the TNT depot.")
    point_type = fields.Selection([('DROPOFFPOINT', 'Partner Shop'), ('DEPOT', 'TNT Depot')], string="Point Type")
    street = fields.Char(string="Street")
    street2 = fields.Char(string="Street 2")
    zip = fields.Char(string="Zip")
    city = fields.Char(string="City")
    country_id = fields.Many2one(comodel_name='res.country')
    sale_order_id = fields.Many2one("sale.order", string="Sales Order")

    def _tnt_fr_get_pickup_location_data(self):
        """ Single format for sale.order.pickup_location_data (website and backend). """
        self.ensure_one()
        return {
            'id': self.point_identifier,
            'name': self.name,
            'street': self.street,
            'street2': self.street2,
            'city': self.city,
            'zip_code': self.zip,
            'country_code': self.country_id.code,
            'state': False,
        }

    def set_location(self):
        self.ensure_one()
        self.sale_order_id.pickup_location_data = self._tnt_fr_get_pickup_location_data()
        self.sale_order_id.tnt_fr_set_pickup_point_id = self

    def _tnt_fr_get_opening_hours(self, tnt_opening_hours):
        """ TNT openingHours -> Odoo pickup popup format.
            TNT: {'monday': {'am': '09:30 - 12:00', 'pm': '13:00 - 18:00'}, ...}, 'FERME' = closed.
            Odoo: {'0': ['09:30 - 12:00', '13:00 - 18:00'], ..., '6': []}, 0 = Monday, empty list = Closed. """
        if not isinstance(tnt_opening_hours, dict):
            return {}
        opening_hours = {}
        for index, day in enumerate(('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')):
            periods = tnt_opening_hours.get(day) or {}
            if not isinstance(periods, dict):
                periods = {}
            opening_hours[str(index)] = [
                period.strip() for period in (periods.get('am'), periods.get('pm'))
                if isinstance(period, str) and period.strip() and 'FERME' not in period.upper()
            ]
        return opening_hours

    def get_locations(self, order, partner=None):
        """ Return the TNT pickup points close to `partner` (default: the order's delivery address).
            Partner shops (dropOffPoints) or TNT depots (tntDepots), as set on the shipping method. """
        if not partner:
            partner = order.partner_shipping_id
            if order.pickup_location_data and order.state not in ('draft', 'sent'):
                # after confirmation partner_shipping_id is the pickup point, use the original address
                partner = partner.parent_id or order.partner_id
        carrier = order.carrier_id
        company = carrier.company_id
        zip_code = (partner.zip or '').replace(' ', '')[:5]
        # partner shops need a zip / city pair known by TNT (the city is looked up when only a zip is given);
        # TNT depots only use the department (2 first digits of the zip)
        city = ''
        if carrier.tnt_fr_pickup_type != 'DEPOT':
            city = carrier.tnt_fr_check_zip_city(partner, allow_empty_city=True)

        envelope_root = etree.Element("soapenv:Envelope")
        envelope_root.attrib['xmlns:soapenv'] = "http://schemas.xmlsoap.org/soap/envelope/"
        envelope_root.attrib['xmlns:cxf'] = "http://cxf.ws.app.tnt.fr/"

        header_root = etree.SubElement(envelope_root, 'soapenv:Header')
        security_node = etree.SubElement(header_root, "wsse:Security")
        security_node.attrib['soapenv:mustUnderstand'] = "1"
        security_node.attrib[
            'xmlns:wsse'] = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"

        username_token = etree.SubElement(security_node, 'wsse:UsernameToken')
        etree.SubElement(username_token, 'wsse:Username').text = "{}".format(company.tnt_userid)
        password = etree.SubElement(username_token, "wsse:Password")
        password.attrib[
            'Type'] = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordText"
        password.text = "{}".format(company.tnt_password)

        body_tag = etree.SubElement(envelope_root, 'soapenv:Body')
        if carrier.tnt_fr_pickup_type == 'DEPOT':
            depots_tag = etree.SubElement(body_tag, 'cxf:tntDepots')
            etree.SubElement(depots_tag, 'department').text = zip_code[:2]
        else:
            drop_off_tag = etree.SubElement(body_tag, 'cxf:dropOffPoints')
            etree.SubElement(drop_off_tag, 'zipCode').text = zip_code
            etree.SubElement(drop_off_tag, 'city').text = city

        response_status, response_data = carrier.tnt_fr_call_api(etree.tostring(envelope_root))
        if not response_status:
            raise ValidationError(response_data)
        body = (response_data.get('Envelope') or {}).get('Body') or {}
        if carrier.tnt_fr_pickup_type == 'DEPOT':
            points = (body.get('tntDepotsResponse') or {}).get('DepotInfo')
            identifier_key = 'pexCode'
        else:
            points = (body.get('dropOffPointsResponse') or {}).get('DropOffPoint')
            identifier_key = 'xETTCode'
        if isinstance(points, dict):
            points = [points]
        if not points:
            raise ValidationError(_("TNT found no pickup point near %(zip)s %(city)s. Check the zip code and city "
                                    "of the delivery address of the customer, or change the pickup point type "
                                    "(Partner Shop / TNT Depot) on the shipping method '%(carrier)s'.",
                                    zip=zip_code, city=city, carrier=carrier.name))
        return [{
            'id': point.get(identifier_key) or '',
            'name': point.get('name') or '',
            'street': point.get('address1') or '',
            'street2': point.get('address2') or '',
            'city': point.get('city') or '',
            'zip_code': point.get('zipCode') or '',
            'country_code': partner.country_id.code or 'FR',
            'state': False,
            'latitude': str(point.get('latitude') or ''),
            'longitude': str(point.get('longitude') or ''),
            'opening_hours': self._tnt_fr_get_opening_hours(point.get('openingHours')),
        } for point in points]
