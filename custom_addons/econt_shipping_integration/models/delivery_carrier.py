import logging
from html import unescape

import requests
from markupsafe import Markup

from odoo import _, fields, models
from odoo.exceptions import ValidationError

_logger = logging.getLogger("Econt")

# HTTP timeout (seconds) of the Econt calls
ECONT_TIMEOUT = 30
# Service that translates the Bulgarian messages of Econt to English
ECONT_TRANSLATION_URL = "https://api.mymemory.translated.net/get"


class DeliveryCarrier(models.Model):
    _inherit = "delivery.carrier"

    delivery_type = fields.Selection(selection_add=[("econt", "Econt Express")], ondelete={'econt': 'set default'})
    econt_package_type_id = fields.Many2one(
        'stock.package.type', string="Package Type", domain="[('package_carrier_type', '=', 'econt')]",
        help="Default package type: its size (in cm) is sent to Econt for the rate and for the products that are "
             "not in a package, and for the packages that have no package type.")
    econt_shipment_type = fields.Selection(
        [("pack", "Courier - Parcel"), ("document", "Courier - Documents"),
         ("pp", "Post - Post Parcel"),
         ("pallet", "Cargo - Pallet"), ("cargo", "Cargo - Cargo Express"),
         ("documentpallet", "Cargo - Pallet + Documents")],
        string="Econt Service", default="pack",
        help="Econt service used for the shipment (shipmentType).\n"
             "Parcel: up to 50 kg.\n"
             "Documents: up to 0.5 kg.\n"
             "Post Parcel: up to 20 kg and 60 x 60 x 60 cm, from office to office.\n"
             "Pallet: up to 80 x 120 x 180 cm.\n"
             "Cargo Express: pallet over 80 x 120 x 180 cm, up to 200 x 200 x 180 cm and 500 kg.\n"
             "Pallet + Documents: pallet with documents, Econt also creates a return shipment.\n"
             "The Cargo services are not delivered to automatic post stations.")
    econt_sender_type = fields.Selection(
        [("address", "Warehouse Address"), ("office", "Econt Office")],
        string="Send From", default="address",
        help="Warehouse Address: Econt collects the parcels at the address of the warehouse (door).\n"
             "Econt Office: you drop the parcels at an Econt office.")
    econt_sender_office_code = fields.Char(
        string="Sender Office Code",
        help="Code of the Econt office where you drop the parcels (senderOfficeCode), for example 8800.")

    econt_payment_side = fields.Selection(
        [("sender", "Sender"), ("receiver", "Recipient"), ("other", "Third Party")],
        string="Shipping Paid By", default="sender",
        help="Who pays Econt for the transport.\n"
             "Sender: you pay, the cost is used as shipping price on the sales order.\n"
             "Recipient: the customer pays Econt on delivery, so the shipping price on the sales order is 0.\n"
             "Third Party: another Econt client pays 100% of the transport cost.")
    econt_payment_method = fields.Selection(
        [("cash", "Cash"), ("credit", "Credit")], string="Payment Method", default="cash",
        help="Cash: paid in cash.\nCredit: charged to the Econt contract of the payer, who needs a credit contract "
             "with Econt.")
    econt_third_party_client_number = fields.Char(
        string="Third Party Client Number",
        help="Econt client number of the third party that pays the transport (paymentOtherClientNumber).")
    econt_negotiated_rate = fields.Boolean(
        string="Negotiated Rate", default=True,
        help="Enabled: the shipping price is the price of your Econt contract, with your discount.\n"
             "Disabled: the shipping price is the normal Econt price, without your discount.\n"
             "Both are the same when Econt returns no discount for your account.")

    econt_pickup_request = fields.Boolean(
        string="Pickup Request",
        help="Requests a courier together with the shipment, to collect the parcels at the warehouse address. Econt "
             "returns a Courier Request ID. Leave it disabled if you already have a regular Econt pickup.")
    econt_pickup_time_from = fields.Float(
        string="Pickup From", default=10.0, help="Start of the time window in which the courier can collect.")
    econt_pickup_time_to = fields.Float(
        string="Pickup To", default=17.0, help="End of the time window in which the courier can collect.")
    econt_validate_address = fields.Boolean(
        string="Validate Address",
        help="Checks the sender and the recipient address with Econt before the shipment is created, and adds a "
             "'Validate Address' button on the delivery order.")
    econt_sms_notification = fields.Boolean(
        string="Customer Alert (SMS)", help="Econt informs the recipient by SMS (smsNotification).")
    econt_email_on_delivery = fields.Boolean(
        string="E-mail On Delivery",
        help="Econt sends an e-mail to the e-mail address of the warehouse when the shipment is delivered "
             "(emailOnDelivery).")
    econt_saturday_delivery = fields.Boolean(
        string="Saturday Delivery",
        help="Allows the delivery on the next possible day, including Saturday (holidayDeliveryDay = halfday).\n"
             "Econt requires the priority time service for it: 'Deliver Before' is sent as 13:00 when it is empty.")
    econt_priority_time_from = fields.Float(
        string="Deliver After", help="Earliest delivery time (priorityTimeFrom). Leave 00:00 for no limit.")
    econt_priority_time_to = fields.Float(
        string="Deliver Before", help="Latest delivery time (priorityTimeTo). Leave 00:00 for no limit.")
    econt_receipt_type = fields.Selection(
        [("deliveryReceipt", "Delivery Receipt (signed on paper)"), ("digitalReceipt", "Digital Receipt"),
         ("goodsReceipt", "Delivery and Goods Receipt")],
        string="Signature Confirmation",
        help="Proof of delivery returned to you by Econt.\n"
             "Delivery Receipt: paper receipt signed by the recipient (DC).\n"
             "Digital Receipt: electronic delivery receipt (EDC).\n"
             "Delivery and Goods Receipt: confirmation that the goods were received (DC-CP).")
    econt_delivery_to_floor = fields.Boolean(
        string="Delivery To Floor", help="The courier delivers to the floor of the recipient (deliveryToFloor).")
    econt_keep_upright = fields.Boolean(
        string="Keep Upright", help="The parcels must be kept upright during the transport (keepUpright).")

    econt_use_locations = fields.Boolean(
        string="Use Pickup Point locations",
        help="Delivery to an Econt office or automatic post station: customers choose it on a map at website "
             "checkout, and you choose it on the sales order (tab 'Econt Pickup Locations').")
    econt_pickup_type = fields.Selection(
        [("all", "Offices and Automatic Post Stations"), ("office", "Offices only"),
         ("aps", "Automatic Post Stations only")],
        string="Pickup Point Type", default="all",
        help="Offices: Econt offices with staff.\nAutomatic Post Stations: Econt parcel lockers (isAPS).")

    econt_cod = fields.Boolean(
        string="Econt Cash on Delivery",
        help="Econt collects the 'COD Amount' of the delivery order from the recipient. Sent in EUR.")
    econt_cod_template = fields.Char(
        string="COD Payment Template",
        help="Optional. Name of the template of your Econt account that tells Econt how to pay you the collected "
             "amounts (cdPayOptionsTemplate).")
    econt_declared_value = fields.Boolean(
        string="Declared Value (Insurance)",
        help="Sends the 'Declared Value' of the delivery order to insure the shipment (declaredValueAmount). Sent "
             "in EUR. Econt can charge this service on top of the transport cost.")

    def econt_call_api(self, service, request_data):
        """
            Send a JSON request to Econt
            param : service: service and method, e.g. Shipments/LabelService.createLabel.json
            return: (True, response) or (False, error message of Econt)
        """
        self.ensure_one()
        company = self.company_id.sudo()
        api_url = "%s/%s" % ((company.econt_api_url or '').strip().rstrip('/'), service)
        _logger.info("Econt request %s:::: %s", api_url, request_data)
        try:
            response = requests.post(
                url=api_url, json=request_data, timeout=ECONT_TIMEOUT,
                headers={'Accept': 'application/json', 'Accept-Language': 'en'},  # messages in English
                auth=((company.econt_username or '').encode(), (company.econt_password or '').encode()))
        except requests.exceptions.Timeout:
            return False, _("Econt did not answer in time. If you were creating a shipment, check in your e-Econt "
                            "account that it does not exist before you send it again.")
        except requests.exceptions.RequestException as error:
            _logger.info("Econt connection error: %s", error)
            return False, _("Could not connect to Econt at %s. Check the Econt API URL in Settings > Companies > "
                            "Econt Configuration and the internet connection of the server.", api_url)
        _logger.info("Econt response %s:::: %s", response.status_code, response.text[:3000])
        try:
            response_data = response.json()
        except ValueError:
            response_data = None
        is_error = isinstance(response_data, dict) and response_data.get('type') and 'message' in response_data
        if response.status_code in [200, 201] and isinstance(response_data, (dict, list)) and not is_error:
            return True, response_data
        error_message = self.econt_get_error_message(response_data)
        if error_message:
            return False, _("Econt error: %s", error_message)
        if response.status_code in [401, 403]:
            return False, _("Econt refused the login (HTTP %s). Check the Econt username and password in Settings > "
                            "Companies > Econt Configuration.", response.status_code)
        return False, _("Econt answered HTTP %(status)s at %(url)s.", status=response.status_code, url=api_url)

    def econt_get_error_message(self, error):
        """ The details of an Econt error are often only in its inner errors: collect all the messages """
        if not isinstance(error, dict):
            return ""
        messages = []
        for message in str(error.get('message') or '').splitlines():
            # translate the Bulgarian message to English; the original is kept if the translation fails
            try:
                if not message.isascii() and len(message) <= 240:
                    translation = requests.get(
                        ECONT_TRANSLATION_URL, params={'q': message, 'langpair': 'bg|en'}, timeout=5).json()
                    if str(translation.get('responseStatus')) == '200':
                        message = unescape(translation['responseData']['translatedText'])
            except (requests.exceptions.RequestException, ValueError, KeyError, TypeError) as error_translation:
                _logger.info("Econt translation error: %s", error_translation)
            messages.append(message.strip())
        messages += [self.econt_get_error_message(inner_error) for inner_error in error.get('innerErrors') or []]
        return "\n".join(dict.fromkeys(filter(None, messages))) or error.get('type') or ""

    def econt_get_address(self, partner):
        """ Address for Econt. Odoo has one street line, so it is sent as 'fullAddress' (street, number, other) """
        zip_code = (partner.zip or '').replace(' ', '')
        address = {
            'city': {
                'country': {'code2': partner.country_id.code or ''},
                'name': partner.city or '',
                'postCode': zip_code,
            },
            'fullAddress': ", ".join(filter(None, [partner.street, partner.street2])),
        }
        if partner.country_id.code == 'GR':
            address['zip'] = zip_code  # recommended by Econt for the recipients in Greece
        return address

    def econt_get_client(self, partner):
        phone = "".join(char for char in partner.phone or '' if char.isdigit() or char == '+')
        return {
            'name': partner.name or partner.parent_id.name or '',
            'phones': [phone] if phone else [],
            'email': partner.email or '',
        }

    def econt_get_parcel(self, weight, package_type):
        """ Weight (kg) and size (cm) of a parcel """
        product_template = self.env['product.template']
        package_type = package_type or self.econt_package_type_id
        size = {'length': package_type.packaging_length, 'width': package_type.width, 'height': package_type.height}
        if package_type.package_carrier_type != 'econt':
            # only the size of the Econt package types is already in cm
            length_uom = product_template._get_length_uom_id_from_ir_config_parameter()
            size = {side: length_uom._compute_quantity(value, self.env.ref('uom.product_uom_cm'), round=False)
                    for side, value in size.items()}
        weight_uom = product_template._get_weight_uom_id_from_ir_config_parameter()
        weight = weight_uom._compute_quantity(weight, self.env.ref('uom.product_uom_kgm'), round=False)
        return {'weight': round(weight, 3), **{side: round(value, 1) for side, value in size.items()}}

    def econt_prepare_label(self, sender, receiver, office_code, parcels, cod_amount, declared_value):
        """
            Shipment data (ShippingLabel), the same for the rate and for the shipment
            param : office_code: Econt office of the recipient, empty for a delivery to the address
            param : cod_amount, declared_value: amounts in EUR
        """
        self.ensure_one()
        sender_client = self.econt_get_client(sender)
        if self.company_id.econt_client_number:
            sender_client['clientNumber'] = self.company_id.econt_client_number
        label = {
            'senderClient': sender_client,
            'receiverClient': self.econt_get_client(receiver),
            'packCount': len(parcels),
            'shipmentType': self.econt_shipment_type,
            'weight': round(sum(parcel['weight'] for parcel in parcels), 3),
            'keepUpright': self.econt_keep_upright,
        }
        # door or office, for the sender and for the recipient
        if self.econt_sender_type == 'office':
            label['senderOfficeCode'] = self.econt_sender_office_code
        else:
            label['senderAddress'] = self.econt_get_address(sender)
        if office_code:
            label['receiverOfficeCode'] = office_code
        else:
            label['receiverAddress'] = self.econt_get_address(receiver)

        # size: only when it is known for all the parcels
        if all(parcel['length'] and parcel['width'] and parcel['height'] for parcel in parcels):
            label['sizeUnder60cm'] = all(
                max(parcel['length'], parcel['width'], parcel['height']) <= 60 for parcel in parcels)
            if len(parcels) > 1:
                label['packs'] = parcels
            else:
                label['shipmentDimensionsL'] = parcels[0]['length']
                label['shipmentDimensionsW'] = parcels[0]['width']
                label['shipmentDimensionsH'] = parcels[0]['height']

        # payment of the transport
        if self.econt_payment_side == 'receiver':
            label['paymentReceiverMethod'] = self.econt_payment_method
        elif self.econt_payment_side == 'other':
            label['paymentOtherClientNumber'] = self.econt_third_party_client_number
            label['paymentOtherAmount'] = 100
            label['paymentOtherAmountIsPercent'] = True
        else:
            label['paymentSenderMethod'] = self.econt_payment_method

        # additional services
        services = {}
        priority_time_to = self.econt_priority_time_to
        if self.econt_saturday_delivery:
            label['holidayDeliveryDay'] = 'halfday'
            priority_time_to = priority_time_to or 13.0
        # Econt refuses the delivery time and the delivery to floor when the parcel is delivered to an office
        if not office_code:
            if self.econt_priority_time_from:
                services['priorityTimeFrom'] = self.econt_get_time(self.econt_priority_time_from)
            if priority_time_to:
                services['priorityTimeTo'] = self.econt_get_time(priority_time_to)
            if self.econt_delivery_to_floor:
                services['deliveryToFloor'] = True
        if self.econt_receipt_type:
            services[self.econt_receipt_type] = True
        if self.econt_sms_notification:
            services['smsNotification'] = True
        if self.econt_email_on_delivery and sender.email:
            label['emailOnDelivery'] = sender.email
        if self.econt_cod and cod_amount:
            services.update({'cdAmount': cod_amount, 'cdType': 'get', 'cdCurrency': 'EUR'})
            if self.econt_cod_template:
                services['cdPayOptionsTemplate'] = self.econt_cod_template
        if self.econt_declared_value and declared_value:
            services.update({'declaredValueAmount': declared_value, 'declaredValueCurrency': 'EUR'})
        if services:
            label['services'] = services
        return label

    def econt_get_time(self, value):
        """ 13.5 -> 13:30 """
        minutes = round(value * 60)
        return "%02d:%02d" % (minutes // 60, minutes % 60)

    def econt_get_eur_amount(self, currency, amount):
        """ Econt amounts (cash on delivery, declared value, customs) are sent in EUR """
        return round(currency._convert(
            amount, self.env.ref('base.EUR'), self.company_id, fields.Date.context_today(self)), 2)

    def econt_get_price(self, label, currency):
        """ Transport price returned by Econt, in the given currency """
        price = label.get('totalPrice') or 0.0
        # totalPrice already includes the discount of the contract: the normal rate is the price before the discount
        if not self.econt_negotiated_rate:
            price += abs(label.get('discountAmount') or 0.0)
        price_currency = self.env['res.currency'].with_context(active_test=False).search(
            [('name', '=', label.get('currency') or 'EUR')], limit=1)
        return price_currency._convert(
            price, currency, self.company_id, fields.Date.context_today(self))

    def econt_get_discount(self, label):
        """ Discount of the Econt contract, as returned by Econt: it is already included in totalPrice """
        discount_amount = abs(label.get('discountAmount') or 0.0)
        discount_percent = abs(label.get('discountPercent') or 0.0)
        if not discount_amount and not discount_percent:
            return False
        return " - ".join(filter(None, [
            discount_percent and "%g%%" % discount_percent,
            discount_amount and "%.2f %s" % (discount_amount, label.get('currency') or 'EUR'),
            label.get('discountDescription')]))

    def econt_rate_shipment(self, order):
        """This Method Is Used For Get Rate"""
        rate = {'success': False, 'price': 0.0, 'error_message': False, 'warning_message': False}
        office_code = False
        if self.econt_use_locations:
            office_code = order.econt_set_pickup_point_id.point_identifier
            if not office_code:
                # no pickup point yet: price of the closest one
                try:
                    office_code = self.env['econt.pickup.point'].get_locations(order, carrier=self)[0]['id']
                except ValidationError as error:
                    rate['error_message'] = str(error)
                    return rate
        receiver = order.partner_shipping_id
        if receiver.is_pickup_location:
            receiver = receiver.parent_id or order.partner_id
        weight = self.env.context.get('order_weight') or order._get_estimated_weight()
        amount = self.econt_get_eur_amount(order.currency_id, order._compute_amount_total_without_delivery())
        label = self.econt_prepare_label(
            order.warehouse_id.partner_id, receiver, office_code,
            [self.econt_get_parcel(weight, self.econt_package_type_id)], amount, amount)
        label['shipmentDescription'] = order.name or ''
        response_status, response_data = self.econt_call_api(
            'Shipments/LabelService.createLabel.json', {'label': label, 'mode': 'calculate'})
        if not response_status:
            rate['error_message'] = response_data
            return rate
        price_data = response_data.get('label') or {}
        if price_data.get('totalPrice') is None:
            rate['error_message'] = _("Econt returned no price for this shipment.")
            return rate
        rate['success'] = True
        price = self.econt_get_price(price_data, order.currency_id)
        messages = []
        if self.econt_payment_side == 'receiver':
            messages.append(_("The customer pays the transport to Econt on delivery: %(price).2f %(currency)s.",
                              price=price, currency=order.currency_id.name))
        else:
            rate['price'] = price
        discount = self.econt_get_discount(price_data)
        # only for your employees: the customers must not see your Econt discount at the website checkout
        if discount and self.env.user._is_internal():
            if self.econt_negotiated_rate:
                messages.append(_("Negotiated rate: the Econt discount (%s) is included in the price.", discount))
            else:
                messages.append(_("Normal rate: your Econt discount (%s) is not included in the price.", discount))
        rate['warning_message'] = " ".join(messages) or False
        return rate

    def econt_send_shipping(self, pickings):
        """This Method Is Used For Send The Data To Shipper"""
        response = []
        for picking in pickings:
            sender = picking.picking_type_id.warehouse_id.partner_id
            # with a pickup point the address of the order is the point: its parent is the customer
            receiver = picking.partner_id
            if receiver.is_pickup_location:
                receiver = receiver.parent_id or picking.sale_id.partner_id
                pickup_point = picking.econt_pickup_point_id if self.econt_use_locations else False
            if self.econt_use_locations and not pickup_point:
                raise ValidationError(_("The shipping method '%s' delivers to an Econt pickup point: select it on the "
                                        "sales order (tab 'Econt Pickup Locations').", self.name))

            # parcels: the packages, then the products without package
            packages = picking.move_line_ids.result_package_id
            parcels = [self.econt_get_parcel(
                package.shipping_weight or package.with_context(picking_id=picking.id).weight,
                package.package_type_id) for package in packages]
            if picking.weight_bulk or not parcels:
                parcels.append(self.econt_get_parcel(picking.weight_bulk, self.econt_package_type_id))

            # amounts left at 0 are filled with the value of the products of this delivery order
            goods_value = sum(picking.move_line_ids.mapped('sale_price'))
            if self.econt_cod and not picking.econt_cod_amount:
                picking.econt_cod_amount = goods_value
            if self.econt_declared_value and not picking.econt_declared_value:
                picking.econt_declared_value = goods_value

            if self.econt_validate_address:
                if self.econt_sender_type == 'address':
                    self.econt_check_address(sender)
                if not pickup_point:
                    self.econt_check_address(receiver)

            currency = picking.econt_currency_id
            label = self.econt_prepare_label(
                sender, receiver, pickup_point and pickup_point.point_identifier, parcels,
                self.econt_get_eur_amount(currency, picking.econt_cod_amount),
                self.econt_get_eur_amount(currency, picking.econt_declared_value))
            # Econt documents no maximum length: keep the description short enough for the label
            label['shipmentDescription'] = ", ".join(picking.move_line_ids.product_id.mapped('name'))[:100]
            label['orderNumber'] = picking.sale_id.name or picking.name

            # customs data for the shipments that enter or leave the European Union
            receiver_country = pickup_point.country_id if pickup_point else receiver.country_id
            eu_countries = self.env.ref('base.europe').country_ids
            if receiver_country != sender.country_id and (sender.country_id | receiver_country) - eu_countries:
                label['customsList'] = [{
                    'cn': move_line.product_id.hs_code or '',
                    'description': move_line.product_id.name,
                    'sum': self.econt_get_eur_amount(currency, move_line.sale_price),
                    'currency': 'EUR',
                } for move_line in picking.move_line_ids]
                label['customsInvoice'] = picking.econt_customs_invoice or ''

            if picking.econt_customs_invoice:
                label['customsInvoice'] = picking.econt_customs_invoice

            request_data = {'label': label, 'mode': 'create'}
            if self.econt_pickup_request and self.econt_sender_type == 'address':
                request_data['requestCourierTimeFrom'] = self.econt_get_time(self.econt_pickup_time_from)
                request_data['requestCourierTimeTo'] = self.econt_get_time(self.econt_pickup_time_to)
            response_status, response_data = self.econt_call_api(
                'Shipments/LabelService.createLabel.json', request_data)
            if not response_status:
                raise ValidationError(response_data)
            shipment = response_data.get('label') or {}
            if not shipment.get('shipmentNumber'):
                raise ValidationError(_("Econt returned no shipment number: %s", response_data))
            shipment_number = str(shipment['shipmentNumber'])
            if response_data.get('courierRequestID'):
                picking.econt_courier_request_id = str(response_data['courierRequestID'])
            picking.econt_expected_delivery_date = self.env['econt.tracking.event'].econt_format_date(
                shipment.get('expectedDeliveryDate'), "%Y-%m-%d")
            picking.econt_discount = self.econt_get_discount(shipment)

            # The shipment exists at Econt from here: nothing below may raise, or its number would be lost
            self.econt_attach_label(picking, shipment_number, shipment.get('pdfURL'))
            warnings = [shipment.get('warnings')] + [response_data.get(key) for key in (
                'payAfterAcceptIgnored', 'delayedDeliveryWarning', 'delayedRequestWarning', 'blockingPaymentURL')]
            warnings = [str(warning) for warning in warnings if warning]
            if warnings:
                picking.message_post(body=_("Econt message: %s", "\n".join(warnings)))

            price = self.econt_get_price(shipment, currency) if self.econt_payment_side != 'receiver' else 0.0
            response.append({'exact_price': price, 'tracking_number': shipment_number})
        return response

    def econt_attach_label(self, picking, shipment_number, label_url):
        """ Download the PDF label of Econt and attach it to the delivery order """
        content = b""
        try:
            if label_url:
                label_response = requests.get(label_url, timeout=ECONT_TIMEOUT)
                if label_response.status_code == 200:
                    content = label_response.content
        except requests.exceptions.RequestException as error:
            _logger.info("Econt label download error: %s", error)
        if content.startswith(b"%PDF"):
            picking.message_post(body=_("Label Generated Successfully"), attachments=[
                ("%s-%s.pdf" % (self._get_delivery_label_prefix(), shipment_number), content)])
        else:
            picking.message_post(body=Markup('%s <a href="%s" target="_blank">%s</a>') % (
                _("The shipment is created, but the label could not be downloaded from Econt. Open it here:"),
                label_url or '', label_url or ''))

    def econt_get_tracking_link(self, picking):
        """This Method Is Used For Track The Shipment"""
        return "https://www.econt.com/services/track-shipment/%s" % (picking.carrier_tracking_ref or '').split(',')[0]

    def econt_cancel_shipment(self, picking):
        """This Method Is Used For Cancel Order or Shipment """
        response_status, response_data = self.econt_call_api(
            'Shipments/LabelService.deleteLabels.json',
            {'shipmentNumbers': (picking.carrier_tracking_ref or '').split(',')})
        if not response_status:
            raise ValidationError(response_data)
        errors = [self.econt_get_error_message(result['error'])
                  for result in response_data.get('results') or [] if result.get('error')]
        if errors:
            raise ValidationError(_("Econt error: %s", "\n".join(errors)))

    def econt_check_address(self, partner):
        """ Address validation (validateAddress): normal = valid, processed = valid after processing, invalid """
        response_status, response_data = self.econt_call_api(
            'Nomenclatures/AddressService.validateAddress.json', {'address': self.econt_get_address(partner)})
        if not response_status:
            raise ValidationError(_("Address '%(name)s': %(error)s", name=partner.display_name, error=response_data))
        # Greece: accept the address when Econt recognises the city, even if the status is invalid
        city = (response_data.get('address') or {}).get('city') or {}
        if partner.country_id.code == 'GR' and city.get('id'):
            return
        if str(response_data.get('validationStatus') or '').lower() not in ('normal', 'processed'):
            raise ValidationError(_("Econt does not recognise the address '%(name)s' (status: %(status)s).",
                                    name=partner.display_name, status=response_data.get('validationStatus')))

    def _econt_get_close_locations(self, partner_address, **kwargs):
        """ Called by Odoo as f'_{delivery_type}_get_close_locations' to feed the pickup-point map. """
        self.ensure_one()
        order = kwargs['order']
        order_partner = order.partner_shipping_id
        if order_partner.is_pickup_location:
            order_partner = order_partner.parent_id or order.partner_id
        if (order_partner.zip or '').replace(' ', '') == (partner_address.zip or '').replace(' ', ''):
            partner_address = order_partner
        return self.env['econt.pickup.point'].get_locations(order, partner_address)
