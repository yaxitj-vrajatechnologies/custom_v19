import json
import logging
import re
import time

import requests

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import plaintext2html

_logger = logging.getLogger(__name__)

# Hosts by environment: True = production, False = test (sandbox)
INPOST_SHIPX_URL = {True: 'https://api-shipx-pl.easypack24.net',
                    False: 'https://sandbox-api-shipx-pl.easypack24.net'}
INPOST_POINTS_URL = {True: 'https://api.inpost.pl',
                     False: 'https://sandbox-api-gateway-pl.easypack24.net'}
INPOST_TRACKING_URL = 'https://inpost.pl/sledzenie-przesylek?number=%s'
INPOST_TIMEOUT = (15, 60)  # (connect, read) seconds

INPOST_LOCKER_SERVICES = ('inpost_locker_standard', 'inpost_locker_economy', 'inpost_locker_pass_thru')
INPOST_LOCKER_TEMPLATES = ('small', 'medium', 'large')
INPOST_LOCKER_MAX_WEIGHT = 25.0
INPOST_DROPOFF_METHODS = ('parcel_locker', 'pok', 'courier_pok')
# Statuses before the shipment is bought; a shipment can be cancelled only in 'created' / 'offers_prepared'
INPOST_PENDING_STATUSES = ('created', 'offers_prepared', 'offer_selected')
INPOST_CANCEL_STATUSES = ('created', 'offers_prepared')
# The shipment is bought asynchronously: check its status this many times, waiting between checks
INPOST_STATUS_CHECK_ATTEMPTS = 10
INPOST_STATUS_CHECK_DELAY = 2


class DeliveryCarrier(models.Model):
    _inherit = 'delivery.carrier'

    delivery_type = fields.Selection(selection_add=[('inpost', 'InPost')],
                                     ondelete={'inpost': 'set default'})
    inpost_service_type = fields.Selection([
        ('inpost_locker_standard', 'Parcel Locker Standard'),
        ('inpost_locker_economy', 'Parcel Locker Economy'),
        ('inpost_locker_pass_thru', 'Parcel Locker Pass-Thru'),
        ('inpost_courier_standard', 'Courier Standard'),
        ('inpost_courier_express_1000', 'Courier Express 10:00'),
        ('inpost_courier_express_1200', 'Courier Express 12:00'),
        ('inpost_courier_express_1700', 'Courier Express 17:00'),
        ('inpost_courier_palette', 'Courier Pallet Standard'),
    ], string="InPost Service", default='inpost_locker_standard',
        help="InPost service used for the shipments of this shipping method.\n"
             "- Parcel Locker services: the parcel is delivered to the InPost parcel locker chosen for the order.\n"
             "- Courier services: the parcel is delivered by an InPost courier to the delivery address.\n"
             "Only services included in your InPost contract can be used.")
    inpost_use_locations = fields.Boolean(
        string="Use InPost Points", compute='_compute_inpost_use_locations',
        help="Technical field: set when the service delivers to a parcel locker. It enables the pick-up point "
             "selection of Odoo (website checkout) for this shipping method.")
    inpost_default_package_type_id = fields.Many2one(
        'stock.package.type', string="InPost Default Package Type", domain=[('package_carrier_type', '=', 'inpost')],
        help="Package type used for the products that are not put in a package, and to estimate the rate on the "
             "sales order. For courier services its length, width and height are sent to InPost in millimetres. "
             "For parcel locker services the Carrier Code of the package type can hold the locker size: "
             "small, medium or large.")
    inpost_locker_template = fields.Selection([
        ('small', 'Small (A) - 8 x 38 x 64 cm, up to 25 kg'),
        ('medium', 'Medium (B) - 19 x 38 x 64 cm, up to 25 kg'),
        ('large', 'Large (C) - 41 x 38 x 64 cm, up to 25 kg'),
    ], string="InPost Default Locker Size", default='small',
        help="Locker size sent for parcel locker shipments when the package type has no locker size in its "
             "Carrier Code (small, medium or large).")
    inpost_sending_method = fields.Selection([
        ('dispatch_order', 'Courier Pickup (Dispatch Order)'),
        ('parcel_locker', 'Drop Off at a Parcel Locker'),
        ('pop', 'Drop Off at a Parcel Point'),
        ('pok', 'Drop Off at a Customer Service Point'),
        ('courier_pok', 'Drop Off at a Customer Service Point (Courier Services)'),
        ('branch', 'Drop Off at an InPost Branch'),
        ('any_point', 'Drop Off at Any Parcel Locker or Parcel Point'),
    ], string="InPost Sending Method",
        help="How the parcels are handed over to InPost.\n"
             "- Courier Pickup: an InPost courier collects the parcels; create the pickup with the "
             "'Create InPost Dispatch Order' action on the delivery orders.\n"
             "- Drop Off options: you bring the parcels to the selected kind of InPost point.\n"
             "Leave empty to use the default sending method of your InPost account.")
    inpost_dropoff_point = fields.Char(
        string="InPost Drop Off Point Code",
        help="Code of the InPost point where you drop off the parcels (for example KRA010). "
             "Required for the sending methods Parcel Locker and Customer Service Point.")
    inpost_label_format = fields.Selection([
        ('pdf', 'PDF'),
        ('zpl', 'ZPL'),
        ('epl', 'EPL'),
    ], string="InPost Label Format", default='pdf',
        help="File format of the shipping label. PDF for office printers, ZPL or EPL for thermal label printers.")
    inpost_label_type = fields.Selection([
        ('A6', 'A6'),
        ('normal', 'Normal (A4)'),
        ('dpi300', '300 DPI (ZPL only)'),
    ], string="InPost Label Type", default='A6',
        help="Size of the shipping label. Courier services always return A6 labels. "
             "300 DPI is available only with the ZPL format.")
    inpost_cash_on_delivery = fields.Boolean(
        string="InPost Cash on Delivery",
        help="Collect the total amount of the sales order (in PLN) from the receiver at delivery. "
             "For courier services InPost requires insurance with cash on delivery, so the same amount is "
             "also insured.")
    inpost_insurance = fields.Boolean(
        string="InPost Insurance",
        help="Insure the shipment for the total amount of the sales order (declared value, in PLN).")
    inpost_sms_notification = fields.Boolean(
        string="InPost SMS Notification",
        help="InPost sends SMS notifications about the shipment to the receiver (additional service 'sms').")
    inpost_email_notification = fields.Boolean(
        string="InPost Email Notification",
        help="InPost sends email notifications about the shipment to the receiver (additional service 'email').")
    inpost_saturday_delivery = fields.Boolean(
        string="InPost Saturday Delivery",
        help="Courier services only: deliver the shipment on Saturday (additional service 'saturday').")
    inpost_delivery_time = fields.Selection([
        ('dor1720', 'Delivery 17:00 - 20:00 (Courier Standard only)'),
        ('forhour_9', 'Delivery by 9:00'),
        ('forhour_10', 'Delivery by 10:00'),
        ('forhour_11', 'Delivery by 11:00'),
        ('forhour_12', 'Delivery by 12:00'),
        ('forhour_13', 'Delivery by 13:00'),
        ('forhour_14', 'Delivery by 14:00'),
        ('forhour_15', 'Delivery by 15:00'),
        ('forhour_16', 'Delivery by 16:00'),
        ('forhour_17', 'Delivery by 17:00'),
    ], string="InPost Delivery Time",
        help="Courier services only, domestic, business days, charged on top of the base service.\n"
             "- Delivery 17:00 - 20:00: evening delivery, only with Courier Standard.\n"
             "- Delivery by an hour: delivery by the chosen full hour; the slots 9:00 to 12:00 are available "
             "only in selected towns.")
    inpost_point_limit = fields.Integer(
        string="InPost Max Points", default=10,
        help="Maximum number of InPost points returned by a point search (1 - 50).")

    @api.depends('delivery_type', 'inpost_service_type')
    def _compute_inpost_use_locations(self):
        for carrier in self:
            carrier.inpost_use_locations = (carrier.delivery_type == 'inpost'
                                            and carrier.inpost_service_type in INPOST_LOCKER_SERVICES)

    @api.constrains('delivery_type', 'inpost_label_format', 'inpost_label_type', 'inpost_point_limit')
    def _check_inpost_configuration(self):
        for carrier in self.filtered(lambda c: c.delivery_type == 'inpost'):
            if carrier.inpost_label_type == 'dpi300' and carrier.inpost_label_format != 'zpl':
                raise ValidationError(_("The InPost label type 300 DPI can be used only with the ZPL label format."))
            if not 1 <= carrier.inpost_point_limit <= 50:
                raise ValidationError(_("InPost Max Points of the shipping method %s must be between 1 and 50.",
                                        carrier.name))

    # ------------------------------------------------------------------
    # API request and error handling
    # ------------------------------------------------------------------

    def _inpost_get_company(self, company=False):
        """ Return the company holding the InPost credentials, or raise a clear error """
        company = company or self.company_id or self.env.company
        if (not company.use_inpost_shipping_provider or not (company.inpost_api_token or '').strip()
                or not (company.inpost_organization_id or '').strip()):
            raise UserError(_("InPost is not configured for the company %s.\nOpen Settings > Companies, select the "
                              "company, open the 'InPost Configuration' tab, enable InPost and fill in the "
                              "API Token and the Organization ID.", company.name))
        return company

    def _inpost_send_request(self, method, path, company, payload=None, params=None, api='shipx',
                             return_content=False):
        """ Send a request to InPost and return the JSON answer (or the file content).
            Every failure (no internet, timeout, expired token, InPost error) is raised as a readable UserError. """
        base_url = (INPOST_POINTS_URL if api == 'points' else INPOST_SHIPX_URL)[bool(self.prod_environment)]
        url = "%s%s" % (base_url, path)
        headers = {
            'Authorization': 'Bearer %s' % company.inpost_api_token.strip(),
            'Content-Type': 'application/json',
            'Accept-Language': 'en_GB',
        }
        data = json.dumps(payload) if payload is not None else None
        self.log_xml("%s %s\nParams: %s\nData: %s" % (method, url, params or '', data or ''), 'inpost_request')
        try:
            response = requests.request(method, url, headers=headers, data=data, params=params,
                                        timeout=INPOST_TIMEOUT)
        except requests.exceptions.Timeout:
            raise UserError(_("InPost did not answer in time. Please try again in a few minutes."))
        except requests.exceptions.ConnectionError:
            raise UserError(_("Odoo could not connect to InPost. Please check the internet connection of the "
                              "server and try again."))
        except requests.exceptions.RequestException as error:
            raise UserError(_("The request to InPost could not be sent: %s", error))

        self.log_xml("%s %s\n%s" % (response.status_code, url, '' if return_content else response.text),
                     'inpost_response')
        if response.status_code >= 400:
            _logger.info("InPost error %s on %s %s: %s", response.status_code, method, url, response.text)
            raise UserError(self._inpost_get_error_message(response))
        if return_content:
            return response.content
        if not response.content:
            return {}
        try:
            return response.json()
        except ValueError:
            _logger.info("InPost answer is not JSON on %s %s: %s", method, url, response.text)
            raise UserError(_("InPost returned an unexpected answer. Please try again later."))

    def _inpost_get_error_message(self, response):
        """ Build a readable message from an InPost error answer """
        status = response.status_code
        try:
            body = response.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        error_code = body.get('error') or body.get('key') or ''
        environment = _("production") if self.prod_environment else _("test (sandbox)")
        if status == 401:
            message = _("InPost refused the API token: it is missing, expired or not valid for the %s "
                        "environment.\nCreate a new token in InPost Parcel Manager (My Account > API) and update "
                        "it on the company (InPost Configuration tab).", environment)
        elif status == 403:
            message = _("InPost denied the access: the API token has no rights for this organization or action. "
                        "Check the Organization ID and the token on the company.")
        elif status == 404:
            message = _("InPost could not find the requested record. If this happens for every request, check "
                        "that the Organization ID belongs to the %s environment.", environment)
        elif status == 429:
            message = _("InPost received too many requests. Please wait a moment and try again.")
        elif status >= 500:
            message = _("The InPost service is temporarily unavailable (HTTP %s). Please try again later.", status)
        else:
            message = _("InPost could not process the request.")
        lines = [message]
        if body.get('message') and status not in (401, 403):
            lines.append(body['message'])
        if error_code:
            lines.append(_("Error code: %s", error_code))
        details = self._inpost_format_error_details(body.get('details'))
        if details:
            lines.append(_("Details:\n%s", "\n".join("- %s" % line for line in details)))
        return "\n".join(lines)

    def _inpost_format_error_details(self, details, prefix=''):
        """ Flatten the InPost 'details' (nested dict / list) to lines like 'receiver.phone: invalid_format' """
        lines = []
        if isinstance(details, dict):
            for key, value in details.items():
                lines += self._inpost_format_error_details(value, "%s.%s" % (prefix, key) if prefix else str(key))
        elif isinstance(details, list):
            if all(not isinstance(value, (dict, list)) for value in details):
                text = ", ".join(str(value) for value in details)
                if text:
                    lines.append("%s: %s" % (prefix, text) if prefix else text)
            else:
                for index, value in enumerate(details, start=1):
                    lines += self._inpost_format_error_details(value, "%s[%s]" % (prefix, index))
        elif details not in (None, ''):
            lines.append("%s: %s" % (prefix, details) if prefix else str(details))
        return lines

    # ------------------------------------------------------------------
    # Data helpers
    # ------------------------------------------------------------------

    def _inpost_is_locker(self):
        return self.inpost_service_type in INPOST_LOCKER_SERVICES

    def _inpost_get_contact(self, partner):
        """ A pick-up point address (website checkout) is a child of the real customer: use the customer """
        return partner.parent_id if partner.is_pickup_location and partner.parent_id else partner

    def _inpost_format_phone(self, phone):
        """ InPost expects the 9 digits of a Polish number, without +48 / 0048 """
        digits = re.sub(r'\D', '', phone or '')
        if len(digits) == 13 and digits.startswith('0048'):
            digits = digits[4:]
        elif len(digits) == 11 and digits.startswith('48'):
            digits = digits[2:]
        return digits

    def _inpost_format_zip(self, zip_code, country_code):
        """ Polish post codes are sent as NN-NNN """
        zip_code = (zip_code or '').strip()
        digits = re.sub(r'\D', '', zip_code)
        if country_code == 'PL' and len(digits) == 5:
            return "%s-%s" % (digits[:2], digits[2:])
        return zip_code

    def _inpost_split_street(self, partner):
        """ Return (street, building number) from the partner street """
        address_line = (partner.street or '').strip()
        house_number = (re.search(r'\s(\d{1,5}\s?[a-zA-Z]?(?:\s?[-/]\s?\d{1,5}\s?[a-zA-Z]?)?)\s*$', address_line)
                        or re.search(r'^(\d{1,5}\s?[a-zA-Z]?)\s', address_line))
        street = address_line
        building_number = ''
        if house_number:
            street = (address_line[:house_number.start(1)] + address_line[house_number.end(1):]).strip(" ,")
            building_number = house_number.group(1).replace(" ", "")
        if not building_number and partner.street2:
            building_number = partner.street2.strip()
        return street, building_number

    def _inpost_split_name(self, name):
        parts = (name or '').split()
        if len(parts) < 2:
            return (parts[0], parts[0]) if parts else ('', '')
        return " ".join(parts[:-1]), parts[-1]

    def _inpost_check_partner(self, partner, partner_label, need_address=True, need_email=False,
                              is_sender=False):
        """ Check the data InPost needs before sending the request, with a clear message """
        contact = self._inpost_get_contact(partner)
        missing = []
        if need_address:
            for field_name in ('street', 'city', 'zip', 'country_id'):
                if not partner[field_name]:
                    missing.append(partner._fields[field_name].string)
        if not contact.phone:
            missing.append(contact._fields['phone'].string)
        if need_email and not contact.email:
            missing.append(contact._fields['email'].string)
        if missing:
            raise UserError(_("InPost needs more data on the %(label)s %(name)s.\nMissing field(s): %(fields)s",
                              label=partner_label, name=contact.display_name, fields=", ".join(missing)))
        phone = self._inpost_format_phone(contact.phone)
        country_code = (partner.country_id.code or contact.country_id.code or 'PL') if need_address else 'PL'
        if (is_sender or country_code == 'PL') and len(phone) != 9:
            raise UserError(_("InPost needs a Polish phone number of 9 digits on the %(label)s %(name)s "
                              "(found: %(phone)s).", label=partner_label, name=contact.display_name,
                              phone=contact.phone))
        return True

    def _inpost_prepare_party(self, partner, with_address=True):
        """ Receiver / sender data """
        contact = self._inpost_get_contact(partner)
        first_name, last_name = self._inpost_split_name(contact.name)
        values = {
            'first_name': first_name,
            'last_name': last_name,
            'phone': self._inpost_format_phone(contact.phone),
        }
        company_name = contact.name if contact.is_company else contact.commercial_company_name
        if company_name:
            values['company_name'] = company_name
        if contact.email:
            values['email'] = contact.email
        if with_address:
            street, building_number = self._inpost_split_street(partner)
            values['address'] = {
                'street': street,
                'building_number': building_number,
                'city': partner.city or '',
                'post_code': self._inpost_format_zip(partner.zip, partner.country_id.code),
                'country_code': partner.country_id.code or '',
            }
        return values

    def _inpost_get_package_type(self):
        return self.inpost_default_package_type_id or self.env['stock.package.type']

    def _inpost_convert_weight_to_kg(self, weight):
        weight_uom = self.env['product.template']._get_weight_uom_id_from_ir_config_parameter()
        kg_uom = self.env.ref('uom.product_uom_kgm')
        return weight_uom._compute_quantity(weight, kg_uom, round=False)

    def _inpost_prepare_parcels(self, packages):
        """ Locker parcels are sent with a locker size, courier parcels with dimensions (mm) and weight (kg) """
        parcels = []
        for index, package in enumerate(packages, start=1):
            weight = round(self._inpost_convert_weight_to_kg(package.weight), 2)
            package_name = package.name or str(index)
            if self._inpost_is_locker():
                if weight > INPOST_LOCKER_MAX_WEIGHT:
                    raise UserError(_("InPost parcel locker parcels can weigh up to 25 kg. The package %(name)s "
                                      "weighs %(weight)s kg.", name=package_name, weight=weight))
                template = package.packaging_type if package.packaging_type in INPOST_LOCKER_TEMPLATES \
                    else self.inpost_locker_template
                parcels.append({'template': template})
            else:
                dimension = package.dimension
                if not all(dimension.values()):
                    raise UserError(_("InPost courier shipments need the length, width and height (in mm) of every "
                                      "package. Set them on the package type of the package %s, or on the "
                                      "InPost Default Package Type of the shipping method.", package_name))
                parcels.append({
                    'id': str(index),
                    'dimensions': {
                        'length': str(int(dimension['length'])),
                        'width': str(int(dimension['width'])),
                        'height': str(int(dimension['height'])),
                        'unit': 'mm',
                    },
                    'weight': {'amount': str(weight), 'unit': 'kg'},
                    'is_non_standard': False,
                })
        return parcels

    def _inpost_get_amount_pln(self, order, company):
        """ Order total in PLN, used for cash on delivery and insurance """
        if not order:
            return 0.0
        pln_currency = self.env.ref('base.PLN', raise_if_not_found=False)
        amount = order.amount_total
        if pln_currency and order.currency_id != pln_currency:
            amount = order.currency_id._convert(amount, pln_currency, company, fields.Date.context_today(self))
        return round(amount, 2)

    def _inpost_convert_from_pln(self, amount, company):
        pln_currency = self.env.ref('base.PLN', raise_if_not_found=False)
        if amount and pln_currency and company.currency_id != pln_currency:
            amount = pln_currency._convert(amount, company.currency_id, company, fields.Date.context_today(self))
        return amount

    def _inpost_prepare_shipment(self, receiver, sender, parcels, reference, amount, target_point):
        """ One InPost shipment (simplified mode) """
        is_locker = self._inpost_is_locker()
        values = {
            'receiver': self._inpost_prepare_party(receiver, with_address=not is_locker),
            'sender': self._inpost_prepare_party(sender),
            'parcels': parcels,
            'service': self.inpost_service_type,
        }
        if reference and len(reference) >= 3:
            values['reference'] = reference[:100]
        custom_attributes = {}
        if is_locker:
            custom_attributes['target_point'] = target_point
        if self.inpost_sending_method:
            custom_attributes['sending_method'] = self.inpost_sending_method
            if self.inpost_sending_method in INPOST_DROPOFF_METHODS:
                custom_attributes['dropoff_point'] = (self.inpost_dropoff_point or '').strip()
        if custom_attributes:
            values['custom_attributes'] = custom_attributes
        additional_services = []
        if self.inpost_sms_notification:
            additional_services.append('sms')
        if self.inpost_email_notification:
            additional_services.append('email')
        if not is_locker:
            if self.inpost_saturday_delivery:
                additional_services.append('saturday')
            if self.inpost_delivery_time:
                additional_services.append(self.inpost_delivery_time)
        if additional_services:
            values['additional_services'] = additional_services
        if amount:
            if self.inpost_cash_on_delivery:
                values['cod'] = {'amount': amount, 'currency': 'PLN'}
            if self.inpost_insurance or (self.inpost_cash_on_delivery and not is_locker):
                values['insurance'] = {'amount': amount, 'currency': 'PLN'}
        return values

    def _inpost_prepare_shipments(self, receiver, sender, parcels, reference, amount, target_point):
        """ A courier shipment carries all parcels; a locker shipment carries one parcel, so every locker
            parcel becomes its own shipment. Cash on delivery and insurance are set on the first shipment. """
        groups = [[parcel] for parcel in parcels] if self._inpost_is_locker() else [parcels]
        return [self._inpost_prepare_shipment(receiver, sender, group, reference, amount if index == 0 else 0.0,
                                              target_point)
                for index, group in enumerate(groups)]

    def _inpost_check_options(self, amount):
        if self.inpost_sending_method in INPOST_DROPOFF_METHODS and not (self.inpost_dropoff_point or '').strip():
            raise UserError(_("Set the InPost Drop Off Point Code on the shipping method %s: it is required for the "
                              "selected InPost sending method.", self.name))
        if (self.inpost_cash_on_delivery or self.inpost_insurance) and amount < 1:
            raise UserError(_("InPost cash on delivery and insurance use the sales order total. This delivery has "
                              "no sales order amount, so disable these options on the shipping method %s or ship "
                              "from a sales order.", self.name))

    # ------------------------------------------------------------------
    # Pick-up points (parcel lockers)
    # ------------------------------------------------------------------

    def _inpost_search_points(self, partner, company, limit=False):
        """ Parcel lockers closest to the post code of the partner, nearest first """
        country_code = partner.country_id.code
        if country_code and country_code != 'PL':
            raise UserError(_("InPost parcel lockers are available in Poland only. The delivery address country "
                              "is %s.", partner.country_id.name))
        post_code = self._inpost_format_zip(partner.zip, 'PL')
        if not post_code:
            raise UserError(_("To search InPost parcel lockers, the delivery address needs a post code."))
        params = {
            'relative_post_code': post_code,
            'type': 'parcel_locker',
            'sort_by': 'distance_to_relative_point',
            'sort_order': 'asc',
            'per_page': limit or self.inpost_point_limit or 10,
        }
        result = self._inpost_send_request('GET', '/v1/points', company, params=params, api='points')
        items = result.get('items') if isinstance(result, dict) else []
        return items or []

    def _inpost_prepare_point_values(self, point):
        details = point.get('address_details') or {}
        address = point.get('address') or {}
        street = " ".join(filter(None, [details.get('street'), details.get('building_number')])) \
            or address.get('line1') or ''
        try:
            distance = float(point.get('distance') or 0.0)
        except (TypeError, ValueError):
            distance = 0.0
        return {
            'name': point.get('name') or '',
            'location_description': point.get('location_description') or '',
            'street': street,
            'zip': details.get('post_code') or '',
            'city': details.get('city') or '',
            'distance': round(distance / 1000.0, 2),
            'opening_hours': '24/7' if point.get('location_247') else (point.get('opening_hours') or ''),
        }

    def _inpost_get_close_locations(self, partner_address, **kwargs):
        """ Pick-up point selection of Odoo (website checkout): called when inpost_use_locations is set """
        company = self._inpost_get_company()
        locations = []
        for point in self._inpost_search_points(partner_address, company):
            values = self._inpost_prepare_point_values(point)
            if not values['name']:
                continue
            location = point.get('location') or {}
            opening_hours = {str(day): ['00:00 - 24:00'] for day in range(7)} if point.get('location_247') else {}
            locations.append({
                'id': values['name'],
                'name': values['name'],
                'street': values['street'],
                'city': values['city'],
                'zip_code': values['zip'],
                'country_code': 'PL',
                'latitude': str(location.get('latitude') or ''),
                'longitude': str(location.get('longitude') or ''),
                'opening_hours': opening_hours,
                'additional_data': {'location_description': values['location_description'],
                                    'opening_hours': values['opening_hours']},
            })
        return locations

    def _inpost_get_order_point(self, order, company):
        """ Locker used to calculate the rate: the one chosen on the order, else the nearest one """
        location = order.pickup_location_data
        if isinstance(location, dict) and location.get('id'):
            return location['id']
        points = self._inpost_search_points(order.partner_shipping_id, company, limit=1)
        if not points or not points[0].get('name'):
            raise UserError(_("No InPost parcel locker was found near the delivery address."))
        return points[0]['name']

    # ------------------------------------------------------------------
    # Shipment status
    # ------------------------------------------------------------------

    def _inpost_get_shipment_state(self, shipment):
        """ Return 'confirmed', 'pending', 'failed' or 'canceled' for an InPost shipment """
        status = shipment.get('status')
        if status == 'canceled':
            return 'canceled'
        if any(transaction.get('status') == 'failure' for transaction in shipment.get('transactions') or []):
            return 'failed'
        if status in INPOST_PENDING_STATUSES:
            offers = shipment.get('offers') or []
            if status == 'offers_prepared' and offers and all(
                    offer.get('status') not in ('available', 'selected', 'bought') for offer in offers):
                return 'failed'
            return 'pending'
        return 'confirmed' if shipment.get('tracking_number') else 'pending'

    def _inpost_get_shipment_error(self, shipment):
        reasons = []
        for transaction in shipment.get('transactions') or []:
            if transaction.get('status') == 'failure':
                reasons += self._inpost_format_error_details(
                    transaction.get('details') or transaction.get('message') or _("payment failure"))
        for offer in shipment.get('offers') or []:
            if offer.get('status') not in ('available', 'selected', 'bought'):
                reasons += self._inpost_format_error_details(
                    offer.get('unavailability_reasons') or _("offer %s", offer.get('status') or _("unavailable")))
        return reasons or [_("InPost could not complete the shipment.")]

    def _inpost_wait_for_shipments(self, shipment_ids, company):
        """ The shipment is bought asynchronously: read it until it is no longer pending.
            A read failure stops the waiting (the shipment stays pending, it can be updated later). """
        shipments = {}
        for attempt in range(INPOST_STATUS_CHECK_ATTEMPTS):
            pending_ids = [shipment_id for shipment_id in shipment_ids
                           if self._inpost_get_shipment_state(shipments.get(shipment_id, {})) == 'pending']
            if not pending_ids:
                break
            time.sleep(INPOST_STATUS_CHECK_DELAY)
            try:
                for shipment_id in pending_ids:
                    shipments[shipment_id] = self._inpost_send_request('GET', '/v1/shipments/%s' % shipment_id,
                                                                       company)
            except UserError as error:
                _logger.info("InPost shipment status could not be read: %s", error)
                break
        return shipments

    def _inpost_delete_shipments(self, shipment_ids, company):
        """ Best effort cancellation of shipments that were not bought """
        for shipment_id in shipment_ids:
            try:
                self._inpost_send_request('DELETE', '/v1/shipments/%s' % shipment_id, company)
            except UserError as error:
                _logger.info("InPost shipment %s could not be cancelled: %s", shipment_id, error)

    def _inpost_get_shipment_price(self, shipment):
        offer = shipment.get('selected_offer') or {}
        try:
            return float(offer.get('rate') or 0.0)
        except (TypeError, ValueError):
            return 0.0

    def _inpost_download_label(self, picking, shipment_id, tracking_number, company):
        """ Return (file name, content) of the label, or None with a note on the delivery order """
        params = {'format': self.inpost_label_format, 'type': self.inpost_label_type}
        try:
            content = self._inpost_send_request('GET', '/v1/shipments/%s/label' % shipment_id, company,
                                                params=params, return_content=True)
        except UserError as error:
            picking.message_post(body=plaintext2html(_(
                "The InPost label of the tracking number %(tracking)s could not be downloaded. Use the "
                "'Get InPost Label' button to try again.\n%(error)s", tracking=tracking_number, error=error)))
            return None
        name = "%s-%s.%s" % (self._get_delivery_label_prefix(), tracking_number, self.inpost_label_format)
        return name, content

    def _inpost_update_picking(self, picking, shipments=None, all_labels=False):
        """ Store the status of the InPost shipments on the delivery order and attach the labels of the newly
            confirmed shipments (or of all confirmed shipments with all_labels).
            Return the new tracking numbers and their price in the company currency. """
        company = self._inpost_get_company(picking.company_id)
        shipment_ids = picking._inpost_get_shipment_ids()
        if shipments is None:
            shipments = {shipment_id: self._inpost_send_request('GET', '/v1/shipments/%s' % shipment_id, company)
                         for shipment_id in shipment_ids}
        known_tracking = picking._inpost_get_tracking_numbers()
        new_tracking, attachments, statuses, price = [], [], [], 0.0
        for shipment_id in shipment_ids:
            shipment = shipments.get(shipment_id)
            if not shipment:
                statuses.append("%s: %s" % (shipment_id, _("not checked")))
                continue
            statuses.append("%s: %s" % (shipment_id, shipment.get('status') or _("unknown")))
            tracking_number = shipment.get('tracking_number')
            if self._inpost_get_shipment_state(shipment) != 'confirmed' or not tracking_number:
                continue
            is_new = tracking_number not in known_tracking
            if is_new:
                new_tracking.append(tracking_number)
                price += self._inpost_get_shipment_price(shipment)
            if is_new or all_labels:
                label = self._inpost_download_label(picking, shipment_id, tracking_number, company)
                if label:
                    attachments.append(label)
        picking.inpost_shipment_status = "\n".join(statuses)
        if attachments:
            picking.message_post(body=_("InPost shipping label(s) attached."), attachments=attachments)
        return new_tracking, self._inpost_convert_from_pln(price, company)

    # ------------------------------------------------------------------
    # Odoo shipping provider API
    # ------------------------------------------------------------------

    def inpost_rate_shipment(self, order):
        """ Real-time rate from InPost (POST /shipments/calculate) """
        try:
            company = self._inpost_get_company(order.company_id)
            receiver = order.partner_shipping_id
            sender = order.warehouse_id.partner_id or order.company_id.partner_id
            is_locker = self._inpost_is_locker()
            self._inpost_check_partner(receiver, _("customer"), need_address=not is_locker, need_email=is_locker)
            self._inpost_check_partner(sender, _("warehouse address"), is_sender=True)
            amount = self._inpost_get_amount_pln(order, company)
            self._inpost_check_options(amount)
            packages = self._get_packages_from_order(order, self._inpost_get_package_type())
            parcels = self._inpost_prepare_parcels(packages)
            target_point = self._inpost_get_order_point(order, company) if is_locker else False
            shipments = self._inpost_prepare_shipments(receiver, sender, parcels, order.name, amount, target_point)
            for index, shipment in enumerate(shipments, start=1):
                shipment['id'] = str(index)
            result = self._inpost_send_request(
                'POST', '/v1/organizations/%s/shipments/calculate' % company.inpost_organization_id.strip(),
                company, {'shipments': shipments})
        except UserError as error:
            return {'success': False, 'price': 0.0, 'error_message': str(error), 'warning_message': False}

        if not isinstance(result, list) or not result:
            return {'success': False, 'price': 0.0, 'warning_message': False,
                    'error_message': _("InPost did not return a rate for this order.")}
        price, errors, without_price = 0.0, [], False
        for line in result:
            if line.get('key') or line.get('message'):
                errors.append(line.get('message') or line.get('key'))
            elif line.get('calculated_charge_amount') in (None, ''):
                without_price = True
            else:
                price += float(line['calculated_charge_amount'])
        if errors:
            return {'success': False, 'price': 0.0, 'warning_message': False,
                    'error_message': _("InPost could not calculate the rate:\n%s", "\n".join(errors))}
        if without_price:
            return {'success': True, 'price': 0.0, 'error_message': False,
                    'warning_message': _("InPost returned no price for this order. This is normal for postpaid "
                                         "(contract) accounts: the shipping cost is invoiced by InPost.")}
        return {'success': True, 'price': self._inpost_convert_from_pln(price, company), 'error_message': False,
                'warning_message': False}

    def inpost_send_shipping(self, pickings):
        """ Create the InPost shipment(s), wait until they are bought and attach the labels """
        result = []
        for picking in pickings:
            if picking.inpost_shipment_ref:
                # Shipment already created and waiting for InPost: never create it twice
                new_tracking, price = self._inpost_update_picking(picking)
                result.append({'exact_price': price, 'tracking_number': ",".join(new_tracking)})
                continue

            company = self._inpost_get_company(picking.company_id)
            is_locker = self._inpost_is_locker()
            receiver = picking.partner_id
            sender = picking.picking_type_id.warehouse_id.partner_id or picking.company_id.partner_id
            self._inpost_check_partner(receiver, _("customer"), need_address=not is_locker, need_email=is_locker)
            self._inpost_check_partner(sender, _("warehouse address"), is_sender=True)
            target_point = picking.inpost_target_point if is_locker else False
            if is_locker and not target_point:
                raise UserError(_("Select the InPost parcel locker for the delivery order %s: open the 'InPost' tab, "
                                  "click 'Search InPost Points' and select a point.", picking.name))
            amount = self._inpost_get_amount_pln(picking.sale_id, company)
            self._inpost_check_options(amount)
            packages = self._get_packages_from_picking(picking, self._inpost_get_package_type())
            parcels = self._inpost_prepare_parcels(packages)
            shipments_values = self._inpost_prepare_shipments(receiver, sender, parcels,
                                                              picking.origin or picking.name, amount, target_point)

            path = '/v1/organizations/%s/shipments' % company.inpost_organization_id.strip()
            shipment_ids = []
            try:
                for shipment_values in shipments_values:
                    response = self._inpost_send_request('POST', path, company, shipment_values)
                    if not response.get('id'):
                        raise UserError(_("InPost did not return a shipment number. Please try again."))
                    shipment_ids.append(str(response['id']))
            except UserError:
                self._inpost_delete_shipments(shipment_ids, company)
                raise

            shipments = self._inpost_wait_for_shipments(shipment_ids, company)
            failed_ids = [shipment_id for shipment_id in shipment_ids
                          if self._inpost_get_shipment_state(shipments.get(shipment_id, {})) == 'failed']
            if failed_ids:
                reasons = []
                for shipment_id in failed_ids:
                    reasons += self._inpost_get_shipment_error(shipments[shipment_id])
                self._inpost_delete_shipments(failed_ids, company)
                message = _("InPost could not buy the shipment for the delivery order %(name)s:\n%(reasons)s\n"
                            "For prepaid accounts, check the balance in InPost Parcel Manager.",
                            name=picking.name, reasons="\n".join("- %s" % reason for reason in reasons))
                if len(failed_ids) == len(shipment_ids):
                    raise UserError(message)
                picking.message_post(body=plaintext2html(message))
                shipment_ids = [shipment_id for shipment_id in shipment_ids if shipment_id not in failed_ids]

            picking.inpost_shipment_ref = ",".join(shipment_ids)
            new_tracking, price = self._inpost_update_picking(picking, shipments)
            if len(new_tracking) < len(shipment_ids):
                picking.message_post(body=_("InPost is still processing the shipment. Use the 'Update InPost "
                                            "Status' button on the delivery order to get the tracking number and "
                                            "the label."))
            result.append({'exact_price': price, 'tracking_number': ",".join(new_tracking)})
        return result

    def inpost_get_tracking_link(self, picking):
        tracking_numbers = picking._inpost_get_tracking_numbers()
        if len(tracking_numbers) > 1:
            return json.dumps([[number, INPOST_TRACKING_URL % number] for number in tracking_numbers])
        return INPOST_TRACKING_URL % (tracking_numbers[0] if tracking_numbers else '')

    def inpost_cancel_shipment(self, pickings):
        """ InPost cancels a shipment only before it is bought (status created / offers prepared) """
        for picking in pickings:
            company = self._inpost_get_company(picking.company_id)
            shipment_ids = picking._inpost_get_shipment_ids()
            shipment_states = {}
            for shipment_id in shipment_ids:
                shipment = self._inpost_send_request('GET', '/v1/shipments/%s' % shipment_id, company)
                shipment_states[shipment_id] = shipment.get('status')
                if shipment.get('status') not in INPOST_CANCEL_STATUSES and shipment.get('status') != 'canceled':
                    raise UserError(_("InPost cannot cancel the shipment %(id)s through the API: its status is "
                                      "'%(status)s'. InPost cancels a shipment only before its label is created. "
                                      "Cancel it in InPost Parcel Manager or contact InPost customer service.",
                                      id=shipment_id, status=shipment.get('status')))
            for shipment_id in shipment_ids:
                if shipment_states[shipment_id] != 'canceled':
                    self._inpost_send_request('DELETE', '/v1/shipments/%s' % shipment_id, company)
            picking.write({'inpost_shipment_ref': False, 'inpost_shipment_status': False,
                           'inpost_dispatch_order_ref': False})
            picking.message_post(body=_("InPost shipment(s) %s cancelled.", ", ".join(shipment_ids)))
        return True

    def inpost_create_dispatch_order(self, pickings):
        """ Order an InPost courier to collect the shipments of the pickings (same warehouse) """
        company = self._inpost_get_company(pickings[:1].company_id)
        warehouse_partner = pickings[:1].picking_type_id.warehouse_id.partner_id or company.partner_id
        self._inpost_check_partner(warehouse_partner, _("warehouse address"), is_sender=True)
        street, building_number = self._inpost_split_street(warehouse_partner)
        payload = {
            'shipments': [shipment_id for picking in pickings for shipment_id in picking._inpost_get_shipment_ids()],
            'name': warehouse_partner.name,
            'phone': self._inpost_format_phone(warehouse_partner.phone),
            'comment': ", ".join(pickings.mapped('name'))[:100],
            'address': {
                'street': street,
                'building_number': building_number,
                'city': warehouse_partner.city or '',
                'post_code': self._inpost_format_zip(warehouse_partner.zip, warehouse_partner.country_id.code),
                'country_code': warehouse_partner.country_id.code or '',
            },
        }
        if warehouse_partner.email:
            payload['email'] = warehouse_partner.email
        response = self._inpost_send_request(
            'POST', '/v1/organizations/%s/dispatch_orders' % company.inpost_organization_id.strip(), company,
            payload)
        reference = str(response.get('id') or '')
        pickings.write({'inpost_dispatch_order_ref': reference})
        for picking in pickings:
            picking.message_post(body=_("InPost dispatch order %(reference)s created: an InPost courier will collect "
                                        "the parcels (status: %(status)s).", reference=reference,
                                        status=response.get('status') or _("unknown")))
        return True
