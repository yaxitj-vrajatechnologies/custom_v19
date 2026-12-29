import base64
import json
import math
import re
import uuid

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import plaintext2html

# Outer size of the locker sizes in millimetres: height, width, length
INPOST_LOCKER_DIMENSIONS = {'small': (80, 380, 640), 'medium': (190, 380, 640), 'large': (410, 380, 640)}
INPOST_MAX_LENGTH = 255  # longest text accepted by InPost
INPOST_UK_COUNTRIES = ('GB', 'IM', 'GG', 'JE')
INPOST_WEEK_DAYS = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')


class DeliveryCarrier(models.Model):
    _inherit = 'delivery.carrier'

    delivery_type = fields.Selection(selection_add=[('inpost', 'InPost')],
                                     ondelete={'inpost': 'set default'})
    inpost_service = fields.Selection([
        ('door_to_door', 'Door to Door'),
        ('door_to_locker', 'Door to Locker'),
        ('locker_to_door', 'Locker to Door'),
        ('locker_to_locker', 'Locker to Locker'),
    ], string="InPost Service",
        help="Door to Door: a courier collects the parcel at the warehouse and delivers it to the customer.\n"
             "Door to Locker: a courier collects the parcel at the warehouse, the customer collects it from an InPost "
             "point.\n"
             "Locker to Door: you drop off the parcel at an InPost point, a courier delivers it to the customer.\n"
             "Locker to Locker: you drop off the parcel at an InPost point, the customer collects it from an InPost "
             "point.")
    inpost_use_locations = fields.Boolean(
        string="Use Pickup Point locations", compute='_compute_inpost_use_locations', store=True, readonly=False,
        help="Enabled: the customer chooses the InPost point on a map at the website checkout, and you can choose it "
             "on the sales order (tab 'InPost Points').\n"
             "Disabled: no point can be chosen and the tab 'InPost Points' is hidden.\n"
             "It is enabled automatically for the services that deliver to a locker.")
    inpost_pickup_type = fields.Selection([
        ('APM,PUDO', 'Parcel Lockers and Parcel Points'),
        ('APM', 'Parcel Lockers'),
        ('PUDO', 'Parcel Points'),
    ], string="Pickup Point Type", default='APM,PUDO',
        help="Points offered to the customer.\n"
             "Parcel Lockers and Parcel Points: all InPost points.\n"
             "Parcel Lockers: only the automatic parcel machines.\n"
             "Parcel Points: only the shops and service points where the parcel is handed over by a person.")
    inpost_drop_off_method = fields.Selection([
        ('ANY_POINT', 'Any InPost Point'),
        ('APM', 'Parcel Locker'),
        ('PUDO', 'Parcel Point'),
        ('HUB', 'InPost Branch'),
    ], string="InPost Drop Off At", default='ANY_POINT',
        help="Where you hand over the parcels of the services Locker to Door and Locker to Locker. Every parcel "
             "becomes its own shipment.")
    inpost_default_package_type_id = fields.Many2one(
        'stock.package.type', string="InPost Default Package Type",
        domain=[('package_carrier_type', '=', 'inpost')],
        help="Used for products that are not packed. Courier shipments need its height, width and length in mm.")
    inpost_locker_template = fields.Selection([
        ('small', 'Small (A) - 8 x 38 x 64 cm'),
        ('medium', 'Medium (B) - 19 x 38 x 64 cm'),
        ('large', 'Large (C) - 41 x 38 x 64 cm'),
    ], string="InPost Default Locker Size", default='small',
        help="Dimensions used for locker shipments when the package has none.")
    inpost_label_format = fields.Selection([
        ('application/pdf+json;format=A6', 'PDF A6'),
        ('application/pdf+json;format=A4', 'PDF A4'),
        ('text/zpl+json;dpi=203', 'ZPL 203 dpi'),
        ('text/zpl+json;dpi=300', 'ZPL 300 dpi'),
        ('text/epl2+json;dpi=203', 'EPL2 203 dpi (Poland only)'),
    ], string="InPost Label Format", default='application/pdf+json;format=A6',
        help="PDF for office printers, ZPL for Zebra printers. EPL2 works for shipments inside Poland only.")
    inpost_cash_on_delivery = fields.Boolean(
        string="InPost Cash on Delivery",
        help="InPost collects the amount of the delivery order from the customer. Maximum 5000, in PLN inside "
             "Poland and in EUR for other shipments. Your InPost contract must include it. Not available in Italy.")
    inpost_insurance = fields.Boolean(
        string="InPost Insurance",
        help="Insures the goods of the delivery order. Maximum 5000 per shipment, in PLN inside Poland and in EUR "
             "for other shipments. Your InPost contract must include it.")
    inpost_sms_notification = fields.Boolean(
        string="InPost SMS Notification",
        help="InPost informs the customer by SMS. Courier shipments from address to address inside Poland only.")
    inpost_email_notification = fields.Boolean(
        string="InPost Email Notification",
        help="InPost informs the customer by email. Courier shipments from address to address inside Poland only.")
    inpost_saturday_delivery = fields.Boolean(
        string="InPost Saturday Delivery",
        help="Inside Poland only: courier shipments from address to address, or weekend collection for shipments "
             "from a parcel locker to a parcel locker that is open 24/7.")
    inpost_evening_delivery = fields.Boolean(
        string="InPost Evening Delivery",
        help="Standard courier shipments from address to address inside Poland only. Not possible with Express.")
    inpost_priority = fields.Selection(
        [('STANDARD', 'Standard'), ('EXPRESS', 'Express')], string="InPost Priority",
        help="Express works only for courier shipments from address to address inside Poland. Leave it empty to "
             "use the default of InPost.")
    inpost_export_reason = fields.Selection([
        ('SALES', 'Sale'),
        ('GIFT', 'Gift'),
        ('SAMPLE', 'Sample'),
        ('PERSONAL', 'Personal Goods'),
    ], string="InPost Export Reason", default='SALES',
        help="Reason for export sent to the customs. Used only for shipments that need a customs declaration.")

    @api.depends('inpost_service')
    def _compute_inpost_use_locations(self):
        for carrier in self:
            carrier.inpost_use_locations = carrier.inpost_service in ('door_to_locker', 'locker_to_locker')

    def _compute_can_generate_return(self):
        super()._compute_can_generate_return()
        self.filtered(lambda carrier: carrier.delivery_type == 'inpost').can_generate_return = True

    # ------------------------------------------------------------------
    # Odoo shipping provider methods
    # ------------------------------------------------------------------

    def inpost_rate_shipment(self, order):
        """ InPost has no price request: use the fixed price of the delivery method """
        return {'success': True, 'price': self.fixed_price, 'error_message': False, 'warning_message': False}

    def inpost_send_shipping(self, pickings):
        """ Create the InPost shipment(s) of every delivery order and attach the labels """
        if not self.inpost_service:
            raise UserError(_("Select the InPost Service on the shipping method %s.", self.name))
        from_locker = self.inpost_service in ('locker_to_door', 'locker_to_locker')
        to_locker = self.inpost_service in ('door_to_locker', 'locker_to_locker')
        result = []
        for picking in pickings:
            # 1. Countries, point and currencies of the delivery order
            company = picking.company_id.sudo()
            organization_id = (company.inpost_organization_id or '').strip()
            route = self._inpost_get_route(picking)
            if to_locker and not route['point']:
                raise UserError(_("Select an InPost point on the sales order of %s (tab 'InPost Points') before you "
                                  "validate the delivery order.", picking.name))

            # 2. Sender, receiver and addresses
            sender_data = self._inpost_prepare_party(route['sender'])
            receiver_data = self._inpost_prepare_party(route['receiver'])
            if from_locker:
                origin = {'countryCode': route['origin'],
                          'shippingMethod': self.inpost_drop_off_method or 'ANY_POINT'}
                if route['origin'] == 'GB':
                    origin['subdivisionCode'] = 'GB-NIR' if route['from_northern_ireland'] else 'GB-GBN'
            else:
                origin = self._inpost_prepare_address(route['sender'])
            if to_locker:
                destination = {'countryCode': route['destination'], 'pointId': route['point']}
            else:
                destination = self._inpost_prepare_address(route['receiver'])

            # 3. Parcels: size (mm) and weight (kg) of every package
            packages = self._get_packages_from_picking(picking, self.inpost_default_package_type_id)
            parcels = []
            for number, package in enumerate(packages, start=1):
                height, width, length = [int(package.dimension.get(key) or 0) for key in ('height', 'width', 'length')]
                if not (height and width and length) and (from_locker or to_locker):
                    # A locker shipment without dimensions uses the size of a locker
                    height, width, length = INPOST_LOCKER_DIMENSIONS.get(
                        package.packaging_type, INPOST_LOCKER_DIMENSIONS[self.inpost_locker_template or 'small'])
                # InPost prints one line only: package, order and delivery order
                label_text = " - ".join(filter(None, [
                    "%s (%s/%s)" % (package.name or '', number, len(packages)), picking.origin, picking.name]))
                parcels.append({
                    'type': 'STANDARD',
                    'dimensions': {'length': length, 'width': width, 'height': height, 'unit': 'MM'},
                    'weight': {'amount': round(self._inpost_convert_weight_to_kg(package.weight), 2), 'unit': 'KG'},
                    'remarks': {'label': [{'type': 'PLAIN_TEXT', 'content': label_text[:INPOST_MAX_LENGTH]}]},
                    'references': {'custom': {'package': package.name or picking.name}},
                })
            # 4. Services enabled on the delivery method
            door_to_door = self.inpost_service == 'door_to_door'
            services = []
            if self.inpost_priority:
                services.append({'id': 'priority', 'value': self.inpost_priority})
            if door_to_door and self.inpost_sms_notification:
                services.append({'id': 'smsNotification', 'value': True})
            if door_to_door and self.inpost_email_notification:
                services.append({'id': 'emailNotification', 'value': True})
            if door_to_door and self.inpost_evening_delivery:
                services.append({'id': 'eveningDelivery', 'value': True})
            if self.inpost_saturday_delivery and (door_to_door or (
                    self.inpost_service == 'locker_to_locker' and self.inpost_drop_off_method == 'APM')):
                services.append({'id': 'saturdayDelivery', 'value': True})

            # 5. Amounts and customs. Outside Poland InPost gives a label only for the first parcel of a shipment, and
            # shipments from / to a point hold one parcel only: every package becomes its own shipment
            self._inpost_set_picking_amounts(picking)
            one_parcel = from_locker or to_locker or route['origin'] != 'PL' or route['destination'] != 'PL'
            parcel_groups = [[parcel] for parcel in parcels] if one_parcel else [parcels]
            customs = self._inpost_prepare_customs(picking, packages, parcels, len(parcel_groups))
            cod_amount = picking.inpost_cod_amount if self.inpost_cash_on_delivery else 0.0
            covers = [picking.inpost_insurance_amount if self.inpost_insurance else 0.0]
            if len(parcel_groups) > 1:
                # Share the insurance by the value of the goods in every parcel
                goods = [self._inpost_get_goods_value(
                    self._inpost_get_move_lines(picking, package), picking.inpost_currency_id) for package in packages]
                covers = [round(covers[0] * value / sum(goods) if sum(goods) else covers[0] / len(goods), 2)
                          for value in goods]

            shipments = []
            for index, group in enumerate(parcel_groups):
                amounts = []
                cover = covers[index]
                if cod_amount and index == 0:
                    amounts.append({'id': 'cashOnDelivery', 'value': cod_amount,
                                    'currency': picking.inpost_currency_id.name})
                    if door_to_door:
                        cover = max(cover, cod_amount)  # courier shipments: insurance >= cash on delivery
                if cover:
                    amounts.append({'id': 'additionalCover', 'value': cover,
                                    'currency': picking.inpost_currency_id.name})
                shipment = {
                    'sender': sender_data,
                    'recipient': receiver_data,
                    'origin': origin,
                    'destination': destination,
                    'references': {'custom': {'order': (picking.origin or picking.name)[:100]}},
                }
                if services or amounts:
                    shipment['valueAddedServices'] = services + amounts
                shipment['parcels'] = group
                if customs:
                    shipment['customsClearance'] = customs
                shipments.append(shipment)

            # 6. Send the shipments
            tracking_numbers = []
            for index, shipment in enumerate(shipments):
                # The same key is sent when Odoo repeats the request, so InPost does not create the shipment twice
                key = "%s-%s-%s-%s-%s" % (self.env.cr.dbname, picking.id, picking.inpost_attempt, index,
                                          json.dumps(shipment, sort_keys=True))
                try:
                    response = self._inpost_send_request(
                        'POST', '/shipping/v2/organizations/%s/shipments' % organization_id,
                        company, data=shipment,
                        headers={'X-Deduplication-Id': str(uuid.uuid5(uuid.NAMESPACE_URL, key))})
                    if not response.get('trackingNumber'):
                        raise UserError(_("InPost did not return a tracking number: %s", json.dumps(response)))
                except UserError as error:
                    if not tracking_numbers:
                        raise
                    # Keep the shipments already created, else their numbers would be lost
                    picking.message_post(body=plaintext2html(_(
                        "Only %(done)s of %(total)s InPost shipments were created. Create the others in the InPost "
                        "Merchant Portal.\n%(error)s",
                        done=len(tracking_numbers), total=len(shipments), error=error)))
                    break
                tracking_numbers.append(response['trackingNumber'])

                # 7. Labels
                self._inpost_attach_labels(picking, tracking_numbers, company)
                if self.return_label_on_delivery:
                    try:
                        self.get_return_label(picking)
                    except UserError as error:
                        # The shipment is already created at InPost: a return error must not block the delivery order
                        picking.message_post(body=plaintext2html(_(
                            "The InPost return label was not created.\n%(error)s", error=error)))
                result.append({'exact_price': self.fixed_price, 'tracking_number': ",".join(tracking_numbers)})
            return result

    def inpost_get_return_label(self, pickings, tracking_number=None, origin_date=None):
        """ Create the InPost return(s) from the customer to the warehouse and attach the return labels. Called by the
            button Print Return Label of a return, and at the delivery when Generate Return Label is enabled """
        for picking in pickings:
            company = picking.company_id.sudo()
            if picking.is_return_picking and picking.carrier_tracking_ref:
                # The return already exists at InPost: only download its label again
                self._inpost_attach_labels(picking, picking._inpost_get_tracking_numbers(), company, is_return=True)
                continue

            # 1. The customer sends the parcel, the warehouse receives it
            route = self._inpost_get_route(picking)
            organization_id = (company.inpost_organization_id or '').strip()
            customer, warehouse = route['receiver'], route['sender']
            origin = {'countryCode': customer.country_id.code or ''}
            if origin['countryCode'] == 'GB':
                northern_ireland = (customer.zip or '').strip().upper().startswith('BT')
                origin['subdivisionCode'] = 'GB-NIR' if northern_ireland else 'GB-GBN'

            # 2. Every package becomes its own return: InPost accepts one parcel per return
            tracking_numbers = []
            for package in self._get_packages_from_picking(picking, self.inpost_default_package_type_id):
                weight = round(self._inpost_convert_weight_to_kg(package.weight), 2)
                parcel = {'weight': {'amount': '%g' % weight, 'unit': 'KG'}}
                height, width, length = [int(package.dimension.get(key) or 0) for key in
                                         ('height', 'width', 'length')]
                if height and width and length:
                    # InPost refuses millimetres and decimals here: whole centimetres, rounded up
                    parcel['dimensions'] = {
                        'length': str(math.ceil(length / 10)), 'width': str(math.ceil(width / 10)),
                        'height': str(math.ceil(height / 10)), 'unit': 'CM'}
                try:
                    response = self._inpost_send_request(
                        'POST', '/returns/v1/organizations/%s/shipments' % organization_id, company, data={
                            'sender': self._inpost_prepare_party(customer),
                            'recipient': self._inpost_prepare_party(warehouse),
                            'origin': origin,
                            'destination': self._inpost_prepare_address(warehouse),
                            'references': {
                                'orderNumber': (picking.sale_id.name or picking.origin or picking.name)[:100]},
                            'enableDropOffCode': False,  # False: InPost creates a label to print
                            'parcels': [parcel],
                        })
                    number = (response.get('parcels') or [{}])[0].get('trackingNumber')
                    if not number:
                        raise UserError(_("InPost did not return a tracking number: %s", json.dumps(response)))
                except UserError as error:
                    if not tracking_numbers:
                        raise
                    # Keep the returns already created, else their numbers would be lost
                    picking.message_post(body=plaintext2html(_(
                        "Only %(done)s InPost return(s) were created.\n%(error)s",
                        done=len(tracking_numbers), error=error)))
                    break
                tracking_numbers.append(number)

            # 3. Tracking number and labels. A delivery order keeps the tracking number of its own shipment
            if picking.is_return_picking:
                picking.carrier_tracking_ref = ",".join(tracking_numbers)
            picking.message_post(body=_("InPost return created: %s", ", ".join(tracking_numbers)))
            self._inpost_attach_labels(picking, tracking_numbers, company, is_return=True)

    def inpost_get_tracking_link(self, picking):
        tracking_url = ((picking.company_id or self.company_id).sudo().inpost_tracking_url or '').strip()
        if not tracking_url:
            return False
        numbers = picking._inpost_get_tracking_numbers()
        if len(numbers) > 1:
            return json.dumps([[number, tracking_url + number] for number in numbers])
        return tracking_url + (numbers[0] if numbers else '')

    def inpost_cancel_shipment(self, pickings):
        raise UserError(_("The InPost Global API cannot cancel shipments. Cancel it in the InPost Merchant Portal."))

    # ------------------------------------------------------------------
    # Request
    # ------------------------------------------------------------------

    def _inpost_send_request(self, method, path, company, data=None, params=None, headers=None):
        """ Send a request with the token stored on the company and return the answer of InPost """
        company = company.sudo()
        expiry = company.inpost_access_token_expiry
        if not company.inpost_access_token or not expiry or expiry <= fields.Datetime.now():
            company._inpost_generate_token()
        url = (company.inpost_api_url or '').strip().rstrip('/') + path
        request_headers = {
            'Authorization': 'Bearer %s' % (company.inpost_access_token or ''),
            'Accept': 'application/json',
            'Accept-Language': 'en-GB',
        }
        request_headers.update(headers or {})
        self.log_xml("%s %s\n%s" % (method, url, json.dumps(data or params or {})), 'inpost_request')
        try:
            result = company._inpost_request(method, url, json=data, params=params, headers=request_headers)
        except UserError as error:
            self.log_xml("%s %s\n%s" % (method, url, error), 'inpost_response')
            raise
        if not path.endswith('/label'):
            self.log_xml("%s %s\n%s" % (method, url, json.dumps(result)), 'inpost_response')
        return result

    # ------------------------------------------------------------------
    # Data of the shipment
    # ------------------------------------------------------------------

    def _inpost_get_route(self, picking):
        """ Countries, point, currencies and customs rule of the delivery order """
        sender = picking.picking_type_id.warehouse_id.partner_id or picking.company_id.partner_id
        # The address of a pickup point is a child of the real customer: use the customer
        receiver = picking.partner_id
        while receiver.is_pickup_location and receiver.parent_id:
            receiver = receiver.parent_id
        origin = sender.country_id.code or ''
        destination, zip_code, point = receiver.country_id.code or '', receiver.zip, ''
        order = picking.sale_id.sudo()
        location = order.pickup_location_data if order.carrier_id.delivery_type == 'inpost' else False
        if self.inpost_service in ('door_to_locker', 'locker_to_locker') and location and location.get('id'):
            # The Location API returns IT_ITMIL23621, the Shipping API expects the country IT and the point ITMIL23621
            country, separator, code = location['id'].partition('_')
            destination, point = (country, code) if separator else (destination, country)
            zip_code = location.get('zip_code') or zip_code
        from_northern_ireland = origin == 'GB' and (sender.zip or '').strip().upper().startswith('BT')
        to_northern_ireland = destination == 'GB' and (zip_code or '').strip().upper().startswith('BT')

        # Customs rules of InPost: 1 = Northern Ireland, 2 = Channel Islands, 3 = all other customs borders
        eu_countries = self.env.ref('base.europe').country_ids.mapped('code')
        customs_type = '3'
        if origin in ('GB', 'IM') and destination in ('GB', 'IM'):
            customs_type = '1' if to_northern_ireland and not from_northern_ireland else False
        elif origin in ('GB', 'IM') and destination in ('GG', 'JE'):
            customs_type = '2'
        elif (not origin or not destination or origin == destination
              or (origin in eu_countries and destination in eu_countries)):
            customs_type = False
        return {
            'sender': sender,
            'receiver': receiver,
            'origin': origin,
            'destination': destination,
            'point': point,
            'from_northern_ireland': from_northern_ireland,
            'customs_type': customs_type,
            # Cash on delivery and insurance: PLN inside Poland, else EUR. Customs: currency of the origin country
            'currency': 'PLN' if origin == destination == 'PL' else 'EUR',
            'customs_currency': 'GBP' if origin in INPOST_UK_COUNTRIES else 'PLN' if origin == 'PL' else 'EUR',
        }

    def _inpost_prepare_party(self, partner):
        """ Name, email and phone of the sender or the receiver """
        # A phone number without country code is completed by InPost with the country of the shipment
        country = partner.country_id
        phone = re.sub(r'[^\d+]', '', partner.phone or '')
        if phone.startswith('00'):
            phone = '+' + phone[2:]
        elif len(phone) == 9 and country.code in ('PL', False):
            phone = '+48' + phone
        elif country.phone_code and phone.startswith(str(country.phone_code)) and len(phone) > 10:
            phone = '+' + phone

        names = (partner.name or '').split()
        values = {}
        company_name = partner.name if partner.is_company else partner.commercial_company_name
        if company_name:
            values['companyName'] = company_name[:INPOST_MAX_LENGTH]
        values.update({
            'firstName': " ".join(names[:-1] or names)[:INPOST_MAX_LENGTH],
            'lastName': " ".join(names[-1:])[:INPOST_MAX_LENGTH],
            'email': partner.email or '',
            'phone': phone,
        })
        return values

    def _inpost_prepare_address(self, partner):
        """ InPost needs the house number apart from the street: 'Viale Cassala 30' -> Viale Cassala, 30 """
        street = re.sub(r'^(ul|al)\.\s*', '', (partner.street or '').strip(), flags=re.IGNORECASE)
        street2 = (partner.street2 or '').strip()
        number = (re.search(r'\s(\d{1,5}\s?[a-zA-Z]?(?:\s?[-/]\s?(?:\d{1,5}\s?[a-zA-Z]?|[a-zA-Z]))?)\s*$', street)
                  or re.search(r'^(\d{1,5}\s?[a-zA-Z]?)\s', street))
        values = {'countryCode': partner.country_id.code or ''}
        if number:
            values['street'] = (street[:number.start(1)] + street[number.end(1):]).strip(" ,")[:INPOST_MAX_LENGTH]
            values['houseNumber'] = number.group(1).replace(" ", "")
            if street2:
                values['flatNumber'] = street2[:INPOST_MAX_LENGTH]
        else:
            values['street'] = street[:INPOST_MAX_LENGTH]
            if street2:
                values['houseNumber'] = street2[:INPOST_MAX_LENGTH]
        values['city'] = (partner.city or '')[:INPOST_MAX_LENGTH]
        zip_code = (partner.zip or '').strip()
        digits = re.sub(r'\D', '', zip_code)
        if partner.country_id.code == 'PL' and len(digits) == 5:
            zip_code = "%s-%s" % (digits[:2], digits[2:])  # Polish post codes are sent as 30-727
        values['postalCode'] = zip_code
        return values

    def _inpost_convert_weight_to_kg(self, weight):
        weight_uom = self.env['product.template']._get_weight_uom_id_from_ir_config_parameter()
        return weight_uom._compute_quantity(weight, self.env.ref('uom.product_uom_kgm'), round=False)

    # ------------------------------------------------------------------
    # Amounts of the delivery order: cash on delivery, insurance and declared value
    # ------------------------------------------------------------------

    def _inpost_get_move_lines(self, picking, package=False):
        """ Shipped products of the delivery order, or of one package ('Bulk Content' = products without package) """
        lines = picking.move_line_ids.filtered(lambda line: line.quantity > 0 and line.product_id.type == 'consu')
        if package:
            lines = lines.filtered(lambda line: (line.result_package_id.name or 'Bulk Content') == package.name)
        return lines

    def _inpost_convert_amount(self, amount, currency, to_currency, company):
        """ Convert to a currency of InPost. Without a rate Odoo would convert 1:1 and send a wrong amount """
        if currency == to_currency:
            return to_currency.round(amount)
        for used_currency in currency | to_currency:
            if not used_currency.active or (used_currency != company.currency_id and not used_currency.rate_ids):
                raise UserError(_("InPost needs the amount in %(to)s. Activate the currency %(currency)s and set its "
                                  "rate in Accounting > Configuration > Currencies.",
                                  to=to_currency.name, currency=used_currency.name))
        return currency._convert(amount, to_currency, company, fields.Date.context_today(self))

    def _inpost_get_goods_value(self, move_lines, to_currency, tax_included=True):
        """ Sales value of the shipped quantities only, so that every backorder gets its own value """
        total = 0.0
        for line in move_lines:
            product = line.product_id
            sale_line = line.move_id.sale_line_id.sudo()
            price = sale_line.price_total if tax_included else sale_line.price_subtotal
            if not sale_line:
                value = product.lst_price * line.quantity_product_uom
            elif sale_line.product_id == product:
                ordered = sale_line.product_uom_id._compute_quantity(sale_line.product_uom_qty, product.uom_id)
                value = price * line.quantity_product_uom / ordered if ordered else 0.0
            else:
                # Kit: its price is shared equally between the components
                moves = sale_line.move_ids.filtered(
                    lambda move: move.state != 'cancel' and move.location_dest_usage == 'customer')
                demand = sum(moves.filtered(lambda move: move.product_id == product).mapped('product_qty'))
                value = price * line.quantity_product_uom / demand / len(moves.product_id) if demand else 0.0
            currency = sale_line.currency_id or product.currency_id
            if currency != to_currency:
                value = self._inpost_convert_amount(value, currency, to_currency, line.company_id)
            total += value
        return to_currency.round(total)

    def _inpost_set_picking_amounts(self, picking):
        """ Fill the empty amounts of the delivery order: an amount entered manually is kept """
        move_lines = self._inpost_get_move_lines(picking)
        order = picking.sale_id.sudo()
        if self.inpost_cash_on_delivery and not picking.inpost_cod_amount and order:
            amount = self._inpost_get_goods_value(move_lines, order.currency_id)
            other_deliveries = order.picking_ids.filtered(
                lambda p: p != picking and p.state != 'cancel' and p.inpost_cod_amount)
            if not other_deliveries:
                # Delivery costs and other charges of the order are collected with the first delivery
                amount += order.amount_total - sum(order.order_line.filtered('move_ids').mapped('price_total'))
            picking.inpost_cod_amount = self._inpost_convert_amount(
                amount, order.currency_id, picking.inpost_currency_id, picking.company_id)
        if self.inpost_insurance and not picking.inpost_insurance_amount:
            picking.inpost_insurance_amount = self._inpost_get_goods_value(move_lines, picking.inpost_currency_id)
        if (self.inpost_cash_on_delivery and picking.inpost_cod_amount <= 0) \
                or (self.inpost_insurance and picking.inpost_insurance_amount <= 0):
            raise UserError(_("Cash on delivery and insurance need an amount. Enter it on the 'InPost' tab of "
                              "%(picking)s, or disable them on the delivery method %(carrier)s.",
                              picking=picking.name, carrier=self.name))

    def _inpost_prepare_customs(self, picking, packages, parcels, shipment_count):
        """ Return the customs data of the shipment and add the products to its parcels. Nothing is sent when no
            customs border is crossed """
        if not picking.inpost_customs_type:
            return {}
        company = picking.company_id
        currency = picking.inpost_customs_currency_id
        eori_number = (company.inpost_eori_number or '').replace(' ', '')

        # Declared value and commercial invoice: filled when empty
        move_lines = self._inpost_get_move_lines(picking)
        goods_value = self._inpost_get_goods_value(move_lines, currency, tax_included=False)
        invoice = picking.sale_id.sudo().invoice_ids.filtered(
            lambda move: move.state == 'posted' and move.move_type == 'out_invoice').sorted('id')[-1:]
        if not picking.inpost_declared_value:
            picking.inpost_declared_value = goods_value
        if not picking.inpost_invoice_number:
            picking.inpost_invoice_number = invoice.name or picking.name
        if not picking.inpost_invoice_date:
            picking.inpost_invoice_date = invoice.invoice_date or fields.Date.context_today(self)

        for package, parcel in zip(packages, parcels):
            contents = []
            package_lines = self._inpost_get_move_lines(picking, package)
            for product in package_lines.product_id:
                hs_code = re.sub(r'\D', '', product.hs_code or '')
                lines = package_lines.filtered(lambda line: line.product_id == product)
                shipped = sum(lines.mapped('quantity_product_uom'))
                quantity = max(1, round(shipped))  # InPost accepts whole quantities only
                if goods_value:
                    # A manual declared value is spread over the products
                    value = (self._inpost_get_goods_value(lines, currency, tax_included=False)
                             * picking.inpost_declared_value / goods_value)
                else:
                    value = (picking.inpost_declared_value * shipped
                             / sum(move_lines.mapped('quantity_product_uom')))
                item = {'hsCode': hs_code} if hs_code else {}
                item['description'] = product.name[:INPOST_MAX_LENGTH]
                if product.country_of_origin:
                    item['productOriginCountryCode'] = product.country_of_origin.code
                item['quantity'] = quantity
                if product.weight:
                    weight = self._inpost_convert_weight_to_kg(product.weight * shipped) / quantity
                    item['unitWeight'] = {'amount': max(1, round(weight * 1000)), 'unit': 'G'}
                item['unitValue'] = {'amount': round(value / quantity, 2), 'currency': currency.name}
                contents.append(item)
            parcel['customsClearance'] = {
                'value': round(sum(item['quantity'] * item['unitValue']['amount'] for item in contents), 2),
                'currency': currency.name,
                'contentsDescription': ", ".join(item['description'] for item in contents)[:INPOST_MAX_LENGTH],
                'contents': contents,
            }

        shipping_cost = self._inpost_convert_amount(self.fixed_price, self.product_id.currency_id, currency, company)
        customs = {'incoterm': 'DDU'}  # the only incoterm of InPost
        if eori_number:
            customs['eoriNumber'] = eori_number
        customs.update({
            'invoice': {'number': picking.inpost_invoice_number,
                        'issueDate': fields.Date.to_string(picking.inpost_invoice_date)},
            'exportReason': self.inpost_export_reason,
            'shippingCost': {'amount': round(shipping_cost / shipment_count, 2), 'currency': currency.name},
        })
        return customs

    # ------------------------------------------------------------------
    # Labels
    # ------------------------------------------------------------------

    def _inpost_attach_labels(self, picking, tracking_numbers, company, is_return=False):
        """ Attach the labels to the delivery order; a missing label must not block the shipment """
        label_format = self.inpost_label_format or 'application/pdf+json;format=A6'
        path, prefix = '/shipping/v2/organizations/%s/shipments/%s/label', self._get_delivery_label_prefix()
        if is_return:
            # PDF A4 is the only label format of the Returns API
            label_format = 'application/pdf;format=A4'
            path, prefix = '/returns/v1/organizations/%s/shipments/%s/label', self.get_return_label_prefix()
        extension = 'zpl' if 'zpl' in label_format else 'epl' if 'epl' in label_format else 'pdf'
        labels = []
        for number in tracking_numbers:
            try:
                result = self._inpost_send_request(
                    'GET', path % ((company.inpost_organization_id or '').strip(), number),
                    company, headers={'Accept': label_format})
                label = result.get('label')
                content = base64.b64decode((label.get('content') if isinstance(label, dict) else label) or '')
                if not content:
                    raise UserError(_("InPost returned no label."))
                labels.append(("%s-%s.%s" % (prefix, number, extension), content))
            except (UserError, ValueError) as error:
                if is_return and not picking.is_return_picking:
                    # 'Get InPost Label' of a delivery order downloads its shipping label only
                    message = _("The InPost return label of %(number)s could not be downloaded.\n%(error)s",
                                number=number, error=error)
                else:
                    message = _("The InPost label of %(number)s could not be downloaded. Use 'Get InPost Label' to "
                                "try again.\n%(error)s", number=number, error=error)
                picking.message_post(body=plaintext2html(message))
        if labels:
            picking.message_post(body=_("InPost return label(s) attached.") if is_return
            else _("InPost shipping label(s) attached."), attachments=labels)

    # ------------------------------------------------------------------
    # InPost points (parcel lockers and shops)
    # ------------------------------------------------------------------

    def _inpost_get_close_locations(self, partner_address, **kwargs):
        """ The nearest InPost points (at most 50) within 50 km of the post code of the partner. Called by
            Odoo at the website checkout and by the button Search InPost Points of the sales order """
        company = self.company_id or self.env.company
        zip_code = self._inpost_prepare_address(partner_address)['postalCode']
        if not zip_code:
            raise UserError(_("Enter the ZIP code of the delivery address to search InPost points."))
        result = self._inpost_send_request('GET', '/location/v1/points/search-by-location', company, params={
            'relativePostCode': zip_code,
            'address.country': partner_address.country_id.code or None,
            'type': self.inpost_pickup_type or 'APM,PUDO',  # APM = parcel lockers, PUDO = parcel points
            'capabilities': 'PARCEL_COLLECT',
            'maxDistance': 50000,
            'limit': 50,  # InPost returns 25 points without it and accepts 500 at most
        })
        points = [point for point in result.get('items') or [] if isinstance(point, dict) and point.get('id')]

        locations = []
        for point in points:
            description = point.get('description') or ''
            address = point.get('address') or {}
            coordinates = point.get('coordinates') or {}
            # Opening hours in the format of the point popup of Odoo: {'0': ['08:00 - 20:00'], ...}, 0 = Monday
            customer_hours = (point.get('operatingHours') or {}).get('customer') or {}
            hours = {}
            if point.get('location247'):
                hours = {str(day): ['00:00 - 24:00'] for day in range(7)}
            elif any(customer_hours.values()):
                hours = {str(index): ["%s - %s" % ((period.get('start') or '')[:5], (period.get('end') or '')[:5])
                                      for period in customer_hours.get(day) or []]
                         for index, day in enumerate(INPOST_WEEK_DAYS)}
            locations.append({
                'id': point['id'],
                'name': point.get('displayName') or point['id'],
                'street': " ".join(filter(None, [address.get('street'), address.get('buildingNumber')])),
                'city': address.get('city') or '',
                'zip_code': address.get('postalCode') or '',
                'country_code': point['id'][:2],
                'latitude': str(coordinates.get('latitude') or ''),
                'longitude': str(coordinates.get('longitude') or ''),
                'opening_hours': hours,
                'additional_data': {
                    'location_description': (description.get('content') or '' if isinstance(description, dict)
                                             else description),
                    'distance': round((point.get('distance') or 0) / 1000.0, 2),
                    'opening_hours': '24/7' if point.get('location247') else ", ".join(
                        "%s %s" % (day.capitalize(), " / ".join(hours[str(index)]))
                        for index, day in enumerate(INPOST_WEEK_DAYS) if hours.get(str(index))),
                },
            })
        return locations
