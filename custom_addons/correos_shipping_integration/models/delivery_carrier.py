import logging
import requests
import json
import re
import base64
from odoo import models, fields, api, _
from odoo.exceptions import ValidationError
from markupsafe import Markup

_logger = logging.getLogger("Correos")

# Additional values of Correos (Annex VI and IX), by product and delivery mode
CORREOS_COD_VALUES = {
    'PADXA|DOUAOF': 'REICPA', 'PADXA|OFUAOF': 'REICPA',
    'PAFXB|DOUAOF': 'REICPA', 'PAFXB|OFUAOF': 'REICPA', 'PAFXB|URUAOF': 'REICPA',
    'PAAXD|DOUAOF': 'REICPO',
    'PAAXK|DOUAOF': 'REINPO',
}
CORREOS_COD_LIMITS = {'REICPA': 2499.99, 'REICPO': 2499.99, 'REINPO': 2499.0}
CORREOS_DECLARED_VALUES = {
    'PADXA|DOUAOF': 'VADEPA', 'PADXA|OFUAOF': 'VADEPA', 'PADXA|CIUAOF': 'VADEPA',
    'PAFXB|DOUAOF': 'VADEPA', 'PAFXB|OFUAOF': 'VADEPA', 'PAFXB|CIUAOF': 'VADEPA', 'PAFXB|URUAOF': 'VADEPA',
    'PAAXK|DOUAOF': 'VDINPO',
    'LOHXM|PCUAOF': 'VADELO',
    'LOJXO|PCUAOF': 'VADELO', 'LOJXO|DSUAOF': 'VADELO', 'LOJXO|DCUAOF': 'VADELO', 'LOJXO|CAUAOF': 'VADELO',
}
CORREOS_DECLARED_VALUE_LIMITS = {'VADEPA': 6000.0, 'VADELO': 6000.0}  # VDINPO depends on the country
CORREOS_INSURANCE_PRODUCTS = ('PAAXH|DOUAOF', 'PAAXI|DOUAOF')
CORREOS_SIGNATURE_PRODUCTS = ('PADXA|DOUAOF', 'PADXA|OFUAOF', 'PAFXB|DOUAOF', 'PAFXB|OFUAOF', 'PAFXB|URUAOF')
CORREOS_WEEK_DAYS = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')


class DeliveryCarrier(models.Model):
    _inherit = 'delivery.carrier'

    delivery_type = fields.Selection(selection_add=[("correos_provider", "Correos")],
                                     ondelete={'correos_provider': 'set default'})
    correos_provider_package_id = fields.Many2one('stock.package.type', string="Package Info", help="Default Package")
    correos_label_type = fields.Selection(
        [('2', 'PDF'), ('3', 'ZPL'), ('1', 'XML')], string="Label Type",
        help="PDF: for office and label printers.\n"
             "ZPL: for Zebra label printers.\n"
             "XML: only the data of the label, to design your own label. It cannot be printed directly.\n"
             "The customs documents CN22 and CN23 are always PDF.")
    correos_label_print_mode = fields.Selection(
        [('2', 'Label Printer'), ('1', 'A4 Sheet')], string="Label Size", default='2',
        help="Label Printer: one label per page.\n"
             "A4 Sheet: labels for an office printer. Only for PDF labels.")

    corres_product_code_delivery_mode = fields.Selection([
        ('PADXA|DOUAOF', 'PADXA - DOUAOF (Paq Premium Home Delivery)'),
        ('PADXA|OFUAOF', 'PADXA - OFUAOF (Paq Premium Office Delivery)'),
        ('PADXA|CIUAOF', 'PADXA - CIUAOF (Paq Premium Citypaq)'),
        ('PAFXB|DOUAOF', 'PAFXB - DOUAOF (Paq Standard Home Delivery)'),
        ('PAFXB|OFUAOF', 'PAFXB - OFUAOF (Paq Standard Office Delivery)'),
        ('PAFXB|CIUAOF', 'PAFXB - CIUAOF (Paq Standard Citypaq)'),
        ('PAFXB|URUAOF', 'PAFXB - URUAOF (Paq Standard Large Volume - Ikea)'),
        ('PAAXH|DOUAOF', 'PAAXH - DOUAOF (Paq Premium International)'),
        ('PAAXI|DOUAOF', 'PAAXI - DOUAOF (Paq Standard International)'),
        ('PAGXJ|BUUAOF', 'PAGXJ - BUUAOF (Paq Light International)'),
        ('PAAXK|DOUAOF', 'PAAXK - DOUAOF (International Economic Package)'),
        ('PAGXC|BUUAOF', 'PAGXC - BUUAOF (Paq Light)'),
        ('LOHXM|PCUAOF', 'LOHXM - PCUAOF (Pallet)'),
        ('LOJXO|PCUAOF', 'LOJXO - PCUAOF (Correos XL)'),
        ('LOJXO|DSUAOF', 'LOJXO - DSUAOF (Correos XL)'),
        ('LOJXO|DCUAOF', 'LOJXO - DCUAOF (Correos XL)'),
        ('LOJXO|CAUAOF', 'LOJXO - CAUAOF (Correos XL)'),
        ('PAAXD|DOUAOF', 'PAAXD - DOUAOF (Paq Azul)'),
    ], string="Correos Service",
        help="Product and delivery mode of Correos. Your contract must include it.\n"
             "Office Delivery and Citypaq need a pickup point: it is chosen at the website checkout or on the sales "
             "order (tab 'Correos Points').")

    correos_customs_content_type = fields.Selection([
        ('1', 'Documents'),
        ('2', 'Goods'),
        ('3', 'Gift'),
        ('4', 'Commercial samples'),
        ('5', 'Returned Merchandise'),
        ('6', 'Other'),
        ('7', 'Dangerous Goods'),
    ], string="Customs Content Type", default='2')
    instructions_do_not_deliver = fields.Selection([('D', 'Return to Sender'), ('A', 'Treat as Abandoned')],
                                                   string="If Not Delivered",
                                                   help="Return instructions in case of not being able to deliver for international packages.")
    extra_volumetric = fields.Selection([('N', 'No'), ('Y', 'Yes')], copy=False, string="Extra Volumetric", default="N",
                                        help="Correos XL only. Choose Yes if the goods exceed the normal volume.")
    household_appliances_type = fields.Selection([('W', 'White'), ('B', 'Brown')], copy=False,
                                                 string="Household Appliance Range", default="W",
                                                 help="Correos XL only. White: large appliances such as fridges. Brown: electronics such as televisions.")

    correos_provider_use_locations = fields.Boolean(
        string="Use Pickup Point locations", compute='_compute_correos_provider_use_locations', store=True,
        readonly=False,
        help="Lets the customer choose a Correos point on a map at the website checkout, and lets you choose it on "
             "the sales order (tab 'Correos Points').\n"
             "Only for Paq Premium and Paq Standard inside Spain. The Correos Service changes automatically to Office "
             "Delivery or Citypaq.")
    correos_pickup_type = fields.Selection([
        ('OFUAOF', 'Correos Office'),
        ('CIUAOF', 'Citypaq'),
    ], string="Pickup Point Type", compute='_compute_correos_provider_use_locations', store=True, readonly=False,
        help="Correos Office: the customer collects the parcel at the post office. Needs an email or a mobile number "
             "of the customer.\n"
             "Citypaq: the customer collects the parcel at a parcel locker. Needs a mobile number of the customer and "
             "the size of the package.")
    correos_point_limit = fields.Integer(
        string="Number of Points", default=50,
        help="How many Correos points are shown after a search, the closest ZIP codes first. Enter 0 to show all "
             "points of the province.")
    correos_dangerous_goods = fields.Boolean(
        string="Correos Dangerous Goods",
        help="Declares the packages with dangerous goods to Correos. Mark the products in their Correos tab "
             "('Correos Dangerous Goods'). Ask Correos first if your products can be shipped.")
    correos_cash_on_delivery = fields.Boolean(
        string="Correos Cash on Delivery",
        help="Correos collects the amount of the delivery order from the customer. Not possible for Citypaq, "
             "pallets, Correos XL and most international services. Your Correos contract must include it.")
    correos_cod_bulk_payment = fields.Boolean(
        string="Bulk Payment",
        help="Enabled: Correos groups the collected amounts in one bank transfer.\n"
             "Disabled: one transfer for each shipment.")
    correos_cod_office_code = fields.Char(
        string="COD Office Code", size=7,
        help="Only for International Economic Package: 7 digit code of the Correos office that receives the collected "
             "amount, for example 2800016.")
    correos_declared_value = fields.Boolean(
        string="Correos Declared Value",
        help="Declares the value of the goods to Correos, at most 6000 EUR per shipment (for International Economic "
             "Package the limit depends on the country). Your Correos contract must include it.")
    correos_insurance = fields.Boolean(
        string="Correos Insurance",
        help="Insures the goods. Only for Paq Premium International and Paq Standard International. The limit depends "
             "on the country. Your Correos contract must include it.")
    correos_signature_confirmation = fields.Selection([
        ('PEE5TO', 'Electronic Proof of Delivery - 5 years'),
        ('PEE10TO', 'Electronic Proof of Delivery - 10 years'),
        ('PEE15TO', 'Electronic Proof of Delivery - 15 years'),
    ], string="Signature Confirmation",
        help="Correos keeps an electronic proof of the delivery for the chosen number of years. Leave empty if you do "
             "not need it. Only for Paq Premium and Paq Standard, not for Citypaq. Your Correos contract must include "
             "it.")

    correos_enabled_options = fields.Char(compute='_compute_correos_enabled_options')

    @api.depends('delivery_type', 'correos_cash_on_delivery', 'correos_declared_value',
                 'correos_insurance', 'correos_dangerous_goods')
    def _compute_correos_enabled_options(self):
        for carrier in self:
            options = {'cod': carrier.correos_cash_on_delivery,
                       'declared': carrier.correos_declared_value,
                       'insurance': carrier.correos_insurance,
                       'dangerous': carrier.correos_dangerous_goods}
            carrier.correos_enabled_options = ",".join(
                name for name, enabled in options.items()
                if enabled and carrier.delivery_type == 'correos_provider')

    @api.depends('corres_product_code_delivery_mode')
    def _compute_correos_provider_use_locations(self):
        for carrier in self:
            delivery_mode = (carrier.corres_product_code_delivery_mode or '').split('|')[-1]
            carrier.correos_provider_use_locations = delivery_mode in ('OFUAOF', 'CIUAOF')
            carrier.correos_pickup_type = (delivery_mode if carrier.correos_provider_use_locations
                                           else carrier.correos_pickup_type or 'OFUAOF')

    @api.onchange('correos_provider_use_locations', 'correos_pickup_type')
    def _onchange_correos_provider_use_locations(self):
        """ The pickup point options and the Correos Service always say the same """
        product, separator, delivery_mode = (self.corres_product_code_delivery_mode or '').partition('|')
        if self.correos_provider_use_locations:
            if product not in ('PADXA', 'PAFXB'):
                self.correos_provider_use_locations = False
                return {'warning': {
                    'title': _("Pickup Points"),
                    'message': _("Correos delivers to pickup points only with Paq Premium and Paq Standard. Select one "
                                 "of them as Correos Service first."),
                }}
            self.corres_product_code_delivery_mode = '%s|%s' % (product, self.correos_pickup_type or 'OFUAOF')
        elif delivery_mode in ('OFUAOF', 'CIUAOF'):
            self.corres_product_code_delivery_mode = '%s|DOUAOF' % product

    def check_address_details(self, address_id, required_fields):
        """
            check the address of Shipper and Recipient
            param : address_id: res.partner, required_fields: ['zip', 'city', 'country_id', 'street']
            return: missing address message
        """
        res = [field for field in required_fields if not address_id[field]]
        if res:
            return "Missing Values For Address :\n %s" % ", ".join(res).replace("_id", "")

    def correos_provider_rate_shipment(self, order):
        """
           This method is used for get rate of shipment
           param : order : sale.order
           return: 'success': False : 'error message' : True
           return: 'success': True : 'error_message': False
        """
        # Shipper and Recipient Address
        shipper_address_id = order.warehouse_id.partner_id
        recipient_address_id = order.partner_shipping_id

        shipper_address_error = self.check_address_details(shipper_address_id, ['zip', 'city', 'country_id', 'street'])
        recipient_address_error = self.check_address_details(recipient_address_id,
                                                             ['zip', 'city', 'country_id', 'street'])
        product_weight = (order.order_line.filtered(
            lambda x: not x.is_delivery and x.product_id.type == 'consu' and x.product_id.weight <= 0))
        product_name = ", ".join(product_weight.mapped('product_id').mapped('name'))

        if shipper_address_error or recipient_address_error or product_name:
            return {'success': False, 'price': 0.0,
                    'error_message': "%s %s  %s " % (
                        "Shipper Address : %s \n" % (shipper_address_error) if shipper_address_error else "",
                        "Recipient Address : %s \n" % (recipient_address_error) if recipient_address_error else "",
                        "product weight is not available : %s" % (product_name) if product_name else ""
                    ),
                    'warning_message': False}

        return {'success': True, 'price': 0.0,
                'error_message': False, 'warning_message': False}

    def correos_provider_retrive_single_package_info(self, height=False, width=False, length=False, weight=False,
                                                     package_name=False):
        package_info = {
            "packageId": package_name,
            "packageWeightGrams": str(int(self.convert_weight_correos(weight))),
            "packageHeight": str(int(height)),
            "packageWidth": str(int(width)),
            "packageLength": str(int(length)),
            "clientReference": package_name,
            "clientReference2": package_name,
            "packageContents": {
                "shipmentType": self.correos_customs_content_type,
                "instructionsDoNotDeliver": self.instructions_do_not_deliver,
            }
        }
        if self.corres_product_code_delivery_mode in ['LOJXO|PCUAOF', 'LOJXO|DSUAOF', 'LOJXO|DCUAOF', 'LOJXO|CAUAOF']:
            package_info.update({"extraVolumetric": self.extra_volumetric,
                                 "householdAppliancesType": self.household_appliances_type})
        return package_info

    def correos_provider_packages(self, picking):
        package_list = []
        weight_bulk = picking.weight_bulk
        package_ids = picking.move_line_ids.mapped('result_package_id')
        shipped_lines = picking.move_line_ids.filtered(lambda x: x.quantity > 0 and x.product_id.type == 'consu')
        for package_id in package_ids:
            height = package_id.package_type_id and package_id.package_type_id.height or 0
            width = package_id.package_type_id and package_id.package_type_id.width or 0
            length = package_id.package_type_id and package_id.package_type_id.packaging_length or 0
            weight = package_id.shipping_weight
            package_name = package_id.name
            package_info = self.correos_provider_retrive_single_package_info(height, width, length, weight,
                                                                             package_name)
            move_lines = shipped_lines.filtered(lambda x: x.result_package_id == package_id)
            self._correos_update_package_contents(picking, move_lines, package_info)
            package_list.append(package_info)
        if weight_bulk:
            height = self.correos_provider_package_id and self.correos_provider_package_id.height or 0
            width = self.correos_provider_package_id and self.correos_provider_package_id.width or 0
            length = self.correos_provider_package_id and self.correos_provider_package_id.packaging_length or 0
            weight = weight_bulk
            package_name = picking.name
            package_info = self.correos_provider_retrive_single_package_info(height, width, length, weight,
                                                                             package_name)
            move_lines = shipped_lines.filtered(lambda x: not x.result_package_id)
            self._correos_update_package_contents(picking, move_lines, package_info)
            package_list.append(package_info)
        return package_list

    def correos_provider_create_shipment(self, request_type, api_url, request_data, header, params=None):
        _logger.info("Shipment Request API URL:::: %s" % api_url)
        _logger.info("Shipment Request Data:::: %s" % request_data)
        try:
            response_data = requests.request(method=request_type, url=api_url, headers=header, data=request_data,
                                             params=params, timeout=60)
        except requests.exceptions.RequestException as error:
            _logger.warning("Correos connection error on %s: %s", api_url, error)
            return False, _("Odoo could not connect to Correos. Check the internet connection and the API URL on the "
                            "company (tab 'Correos Configuration'): %s", api_url)
        try:
            response_json = response_data.json()
        except ValueError:
            response_json = None
        if response_data.status_code in [200, 201] and response_json is not None:
            _logger.info("Correos answered %s on %s", response_data.status_code, api_url)
            return True, response_json
        _logger.info("Correos answered %s on %s: %s", response_data.status_code, api_url, response_data.text)
        if isinstance(response_json, dict):
            # Preregister and labels: moreInformation.description, tracking: body
            message = ((response_json.get('moreInformation') or {}).get('description') or response_json.get('body')
                       or response_json.get('message') or response_json.get('error'))
            if message:
                return False, str(message)
        return False, response_data.text or "HTTP %s %s" % (response_data.status_code, response_data.reason)

    def convert_weight_correos(self, shipping_weight):
        grams_for_kg = 1000  # 1 Kg to Grams
        pound_for_gram = 453.592

        uom_id = self.env['product.template']._get_weight_uom_id_from_ir_config_parameter()
        if uom_id.name == 'kg':
            return round(shipping_weight * grams_for_kg, 3)
        elif uom_id.name in ['lb', 'lbs']:
            return round(shipping_weight * pound_for_gram, 3)
        else:
            return shipping_weight

    def manage_correos_address(self, address_id, receiver=False):
        phone = self.strip_country_code_dynamic(address_id.phone or '', address_id.country_id)
        # Correos refuses a Spanish landline as SMS number
        landline = address_id.country_id.code == 'ES' and phone[:1] not in ('6', '7')
        return {
            "name": (address_id.name or address_id.parent_id.name or '')[:150 if receiver else 50],
            "lastName1": "",
            "lastName2": "",
            "doiType": "",
            "doiNumber": "",
            "company": (address_id.parent_id and address_id.parent_id.name or '')[:150 if receiver else 50],
            "contactPerson": (address_id.name or '')[:40] if address_id.parent_id else '',
            "addressType": "",
            "address": (address_id.street or '')[:100],
            "number": "",
            "portal": "",
            "block": "",
            "staircase": "",
            "floor": "",
            "door": "",
            "addressComplement": (address_id.street2 or '')[:100],
            "locality": (address_id.city or '')[:100],
            "province": "",
            "cp": address_id.zip if not receiver or address_id.country_id.code in ['ES', 'AD', 'PT'] else '',
            "zip": address_id.zip or '',
            "country": address_id.country_id._correos_get_country_code(),
            "contactPhone": phone,
            "email": address_id.email or '',
            "smsNumber": '' if landline else phone,
            "language": "eng",
            "chosenOffice": "",
            "homepaqCode": ""
        }

    def strip_country_code_dynamic(self, phone_number, country):
        """
        Remove '+' and country calling code from the phone number based on partner.country_id.phone_code
        :param phone_number: str, like '+34 916 66 55 40'
        :param country: res.country record (partner.country_id)
        :return: cleaned local number, e.g., '916665540'
        """
        # Remove all non-digit characters
        digits = re.sub(r'\D', '', phone_number or '')

        if country and country.phone_code:
            cc = str(country.phone_code)
            # Remove leading country code (if matches and number is longer than normal)
            if digits.startswith(cc) and len(digits) > len(cc) + 6:  # assume min 6 digits after country code
                return digits[len(cc):]
        return digits

    def generate_correos_shipment_label(self, shipment_code, picking):
        # CN22 and CN23 exist only as PDF: with ZPL or XML labels they are requested apart
        customs_apart = picking.correos_customs_required and self.correos_label_type != '2'
        request_data = {
            "application": "P3",
            "documentationType": 1 if customs_apart or self.correos_label_type == '1' else 0,
            "print": {
                "preregisterInd": 1,
                "labelOrderType": 4,
                "labelFormat": int(self.correos_label_type),
                "labelPrintMode": int(self.correos_label_print_mode or 2) if self.correos_label_type == '2' else 2,
                "labelPrintInitialPosition": 1,
                "clientLogo": "",
                "shipments": picking.correos_package_code.split(',')

            }
        }
        header = self._correos_get_header(self.company_id)
        api_url = f"{self.company_id._correos_get_api_url()}/support/labels/api/v1/labels/print"

        try:
            response_status, response_data = self.correos_provider_create_shipment(
                request_type="POST",
                api_url=api_url,
                request_data=json.dumps(request_data),
                header=header
            )

            if response_status:
                label_type = self.correos_label_type
                label_content = None
                label_name = None

                if label_type == '2' and response_data.get('pdf'):  # PDF
                    try:
                        label_content = base64.b64decode(response_data['pdf'])
                    except Exception as decode_error:
                        raise ValidationError(f"Failed to decode PDF label: {decode_error}")
                    label_name = f"correos_label_{shipment_code}.pdf"

                elif label_type == '3' and response_data.get('zpl'):  # ZPL
                    try:
                        zpl_decoded = base64.b64decode(response_data['zpl']).decode('utf-8').strip()
                        if not zpl_decoded.startswith('^XA'):
                            zpl_decoded = '^XA\n' + zpl_decoded
                        if not zpl_decoded.endswith('^XZ'):
                            zpl_decoded += '\n^XZ'
                        label_content = zpl_decoded.encode('utf-8')  # Encode to bytes
                    except Exception as decode_error:
                        raise ValidationError(f"Failed to decode ZPL label: {decode_error}")
                    label_name = f"correos_label_{shipment_code}.zpl"

                elif label_type == '1' and response_data.get('xml'):  # XML
                    label_content = response_data['xml'].strip()
                    if label_content.startswith('<'):
                        label_content = label_content.encode('utf-8')
                    else:
                        try:
                            label_content = base64.b64decode(label_content)
                        except Exception as decode_error:
                            raise ValidationError(f"Failed to decode XML label: {decode_error}")
                    label_name = f"correos_label_{shipment_code}.xml"

                if label_content and label_name:
                    attachment_id = self.env['ir.attachment'].create({
                        'name': label_name,
                        'res_model': 'stock.picking',
                        'res_id': picking.id,
                        'type': 'binary',
                        'datas': base64.b64encode(label_content),  # Ensure this is base64-encoded
                        'mimetype': 'application/pdf' if label_type == '2' else 'text/plain',
                    })
                    body_msg = Markup(
                        f"Tracking number : {shipment_code} <br/>Correos Label generated successfully and attached: <b>{label_name}</b>.")
                    picking.message_post(
                        body=body_msg, attachment_ids=[attachment_id.id])
                    if customs_apart:
                        request_data['documentationType'] = 2
                        request_data['print']['labelFormat'] = 2
                        response_status, response_data = self.correos_provider_create_shipment(
                            "POST", api_url, json.dumps(request_data), header)
                        if not response_status or not response_data.get('pdf'):
                            raise ValidationError(_(
                                "The label was created, but not the customs document CN22/CN23: %s",
                                response_data.get('error') or '' if response_status else response_data))
                        picking.message_post(
                            body=_("Correos customs document CN22/CN23 attached."),
                            attachments=[
                                (f"correos_customs_{shipment_code}.pdf", base64.b64decode(response_data['pdf']))])
                else:
                    _logger.info("Correos label answer: %s",
                                 {key: str(value)[:500] for key, value in response_data.items()})
                    raise ValidationError(response_data.get('error') or "Label data not found in Correos response.")
            else:
                raise ValidationError(f"Correos API error: {response_data}")
        except Exception as e:
            raise ValidationError(f"Correos label generation failed: {e}")

    def correos_provider_send_shipping(self, picking):
        shipper_address_id = picking.picking_type_id and picking.picking_type_id.warehouse_id and picking.picking_type_id.warehouse_id.partner_id
        recipient_address_id = self._correos_get_recipient(picking)
        company_id = self.company_id
        shipper_address_error = self.check_address_details(shipper_address_id, ['zip', 'city', 'country_id', 'street'])
        recipient_address_error = self.check_address_details(recipient_address_id,
                                                             ['zip', 'city', 'country_id', 'street'])
        if shipper_address_error or recipient_address_error or not picking.shipping_weight:
            raise ValidationError("%s %s  %s " % (
                "Shipper Address : %s \n" % (shipper_address_error) if shipper_address_error else "",
                "Recipient Address : %s \n" % (recipient_address_error) if recipient_address_error else "",
                "Shipping weight is missing!" if not picking.shipping_weight else ""
            ))

        packages = self.correos_provider_packages(picking)
        addressee = self.manage_correos_address(recipient_address_id, True)
        sender = self.manage_correos_address(shipper_address_id, False)
        self._correos_update_addresses(picking, addressee, sender, packages)
        additional_values = self._correos_get_additional_values(picking)
        try:
            header = self._correos_get_header(company_id)
            api_url = f"{company_id._correos_get_api_url()}/admissions/preregister/api/v1/delivery"
            package_ids = picking.move_line_ids.mapped('result_package_id')
            parcels = (len(package_ids) + (1 if picking.weight_bulk else 0))
            selected_product_code_delivery_mode = self.corres_product_code_delivery_mode.split('|')
            product_code = selected_product_code_delivery_mode[0]
            delivery_mode = selected_product_code_delivery_mode[1]
            request_data = {
                "errorCodeLanguage": "eng",
                "shipments": [
                    {
                        "packagesNumber": str(parcels),
                        "product": product_code,
                        "admissionMethod": 1,
                        "deliveryMethod": delivery_mode,
                        "manifestCode": "",
                        "totalWeight": str(int(self.convert_weight_correos(picking.shipping_weight))),
                        "contractNumber": company_id.correos_contract_number,
                        "clientNumber": company_id.correos_client_number,
                        "labellerCode": company_id.correos_labeller_code,
                        "shipmentReference1": picking.name or '',
                        "shipmentReference2": picking.origin or '',
                        "packages": packages,
                        "addressee": addressee,
                        "sender": sender
                    }
                ]
            }
            if additional_values:
                request_data["shipments"][0]["additionalValues"] = additional_values
            request_type = "POST"
            response_status, response_data = self.correos_provider_create_shipment(request_type, api_url,
                                                                                   json.dumps(request_data),
                                                                                   header)
            if response_status:
                shipments = response_data.get('shipments', [])
                if shipments and isinstance(shipments, list):
                    errors = shipments[0].get('error', [])
                    if errors:
                        # Handle structured error list
                        if isinstance(errors, list):
                            error_messages = [err.get('description') for err in errors if 'description' in err]
                            raise ValidationError('\n'.join(error_messages))
                        else:
                            raise ValidationError(str(errors))  # just in case it's not a list
                    shipment = shipments[0]
                    package_codes = [pkg.get('packageCode') for pkg in shipment.get('packages', []) if
                                     pkg.get('packageCode')]
                    picking.correos_package_code = ','.join(package_codes)
                    picking.carrier_tracking_ref = shipment.get('shipmentCode') or ','.join(package_codes)
                    try:
                        self.generate_correos_shipment_label(shipment.get('shipmentCode') or ','.join(package_codes),
                                                             picking)
                    except ValidationError as error:
                        # The shipment exists at Correos: keep its codes and let the user request the label again
                        picking.message_post(body=_("%s Use the button 'Get Correos Label' (tab Correos) to try "
                                                    "again.", error))
                shipping_data = {'exact_price': 0.0, 'tracking_number': ''}
                shipping_data = [shipping_data]
                return shipping_data
            else:
                raise ValidationError(response_data)
        except Exception as e:
            raise ValidationError(e)

    def correos_provider_cancel_shipment(self, picking):
        try:
            company_id = self.company_id or picking.company_id
            api_url = f'{company_id._correos_get_api_url()}/admissions/preregister/api/v1/delivery/annulment'
            headers = self._correos_get_header(company_id)
            code_field, codes = "packageCode", picking._correos_get_package_codes()
            if (self.corres_product_code_delivery_mode or '').startswith('LOJXO'):
                # Correos XL can only be cancelled by expedition
                api_url += '/expedition'
                code_field, codes = "shipment", [picking.carrier_tracking_ref]
            errors = []
            for package_code in codes:
                payload = {
                    "errorCodeLanguage": "eng",
                    code_field: package_code
                }

                request_type = "POST"
                response_status, response_data = self.correos_provider_create_shipment(
                    request_type, api_url, json.dumps(payload), headers
                )

                if response_status:
                    # 7003, 7004: the shipment is already cancelled at Correos
                    package_errors = [error for error in response_data.get('errors') or []
                                      if str(error.get('errorCode')) not in ('7003', '7004')]
                    if not package_errors:
                        _logger.info("Package %s cancelled successfully", package_code)
                        picking.message_post(body=f"Package {package_code} cancelled successfully.")
                    else:
                        errors += ["%s: %s" % (package_code, error.get('description')) for error in package_errors]
                else:
                    errors.append("%s: %s" % (package_code, response_data))
            if errors:
                raise ValidationError('\n'.join(errors))
            picking.correos_package_code = False
        except Exception as e:
            _logger.error("Error during Correos shipment cancellation: %s", str(e))
            raise ValidationError(_("Correos shipment cancellation failed:\n%s") % str(e))

    def correos_provider_get_tracking_link(self, picking):
        return "https://www.correos.es/es/en/tools/tracker/items/details?tracking-number={}".format(
            picking.carrier_tracking_ref)

    # ------------------------------------------------------------------
    # Correos: request data shared by all calls
    # ------------------------------------------------------------------

    def _correos_get_header(self, company):
        """ Header with the credentials and a valid token """
        company = company.sudo()
        if (not company.correos_authorisation_token or not company.correos_token_expiry
                or company.correos_token_expiry <= fields.Datetime.now()):
            company.generate_correos_authorisation_token()
        return {
            'client_id': (company.correos_preregister_client_id or '').strip(),
            'client_secret': (company.correos_preregister_client_secret or '').strip(),
            'Content-Type': 'application/json',
            'Authorization': f'Bearer {company.correos_authorisation_token}',
        }

    def _correos_get_recipient(self, picking):
        """ The address of a pickup point is a child of the real customer: Correos needs the customer """
        partner = picking.partner_id
        while partner.is_pickup_location and partner.parent_id:
            partner = partner.parent_id
        return partner

    def _correos_update_addresses(self, picking, addressee, sender, packages):
        """ Add the pickup point and the identity documents to the addresses """
        recipient = self._correos_get_recipient(picking)
        if self.correos_provider_use_locations:
            location = picking.sale_id.sudo().pickup_location_data
            if not location or not location.get('id'):
                raise ValidationError(_(
                    "Select a Correos point for %s before you send it: open the sales order, tab 'Correos Points'.",
                    picking.name))
            if self.corres_product_code_delivery_mode.endswith('|OFUAOF'):
                addressee['chosenOffice'] = location['id']
                if not addressee['email'] and not addressee['smsNumber']:
                    raise ValidationError(_(
                        "Correos informs the customer when the parcel is at the office. Enter an email or a mobile "
                        "number on the contact %s.", recipient.display_name))
            else:
                addressee['homepaqCode'] = location['id']
                if not addressee['smsNumber']:
                    raise ValidationError(_(
                        "Citypaq needs a mobile number of the customer (9 digits, starting with 6 or 7). Enter it on "
                        "the contact %s.", recipient.display_name))
                addressee['contactPhone'] = addressee['smsNumber']
                for package in packages:
                    if '0' in (package['packageHeight'], package['packageWidth'], package['packageLength']):
                        raise ValidationError(_(
                            "Citypaq needs the size of the package %s. Enter height, width and length in mm on its "
                            "package type (at most 590 x 490 x 390 mm).", package['packageId']))
        if picking.correos_customs_required:
            warehouse_partner = picking.picking_type_id.warehouse_id.partner_id
            # Document types of Correos: 0 = European ID, 1 = DNI/NIF, 3 = NIE, 10 = CIF
            for partner, address in ((warehouse_partner, sender), (recipient, addressee)):
                number = re.sub(r'[^A-Z0-9]', '', (partner.vat or partner.commercial_partner_id.vat or '').upper())
                document_type = '0'
                if number.startswith('ES') or partner.country_id.code == 'ES':
                    number = number.removeprefix('ES')
                    document_type = '3' if number[:1] in ('X', 'Y', 'Z') else '1' if number[:1].isdigit() else '10'
                if number:
                    address.update({'doiType': document_type, 'doiNumber': number[:15]})
            if not sender['doiNumber']:
                raise ValidationError(_(
                    "Correos needs the Tax ID of the sender for the customs. Enter it on the contact %s (address of "
                    "the warehouse).", warehouse_partner.display_name))

    def _correos_update_package_contents(self, picking, move_lines, package_info):
        """ Add the dangerous goods mark and the customs items to a package """
        contents = package_info['packageContents']
        dangerous_products = move_lines.product_id.filtered('correos_dangerous_goods')
        if dangerous_products and not self.correos_dangerous_goods:
            raise ValidationError(_(
                "%(products)s: marked as dangerous goods. Enable 'Correos Dangerous Goods' on the shipping method "
                "%(carrier)s to declare them to Correos.",
                products=", ".join(dangerous_products.mapped('display_name')), carrier=self.name))
        if dangerous_products or self.correos_customs_content_type == '7':
            contents['indDangerousGoods'] = 'Y'
        if not picking.correos_customs_required:
            return
        invoice = picking.sale_id.sudo().invoice_ids.filtered(
            lambda move: move.state == 'posted' and move.move_type == 'out_invoice').sorted('id')[-1:]
        contents['invoiceNumber'] = (invoice.name or picking.name)[-15:]
        if self.correos_customs_content_type == '1':
            return  # documents have no customs items
        euro = self.env.ref('base.EUR')
        warehouse_country = picking.picking_type_id.warehouse_id.partner_id.country_id
        contents['customsData'] = []
        for product in move_lines.product_id:
            lines = move_lines.filtered(lambda line: line.product_id == product)
            quantity = sum(lines.mapped('quantity_product_uom'))
            tariff_number = re.sub(r'\D', '', product.hs_code or '')
            if len(tariff_number) not in (6, 8, 10):
                raise ValidationError(_(
                    "Correos needs the HS Code of %s for the customs: 6, 8 or 10 digits. Enter it on the product, tab "
                    "Inventory.", product.display_name))
            weight = int(self.convert_weight_correos(product.weight * quantity))
            if weight <= 0:
                raise ValidationError(_(
                    "Correos needs the weight of %s for the customs. Enter it on the product, tab Inventory.",
                    product.display_name))
            contents['customsData'].append({
                "quantity": str(max(1, round(quantity))),
                "description": (product.name or '')[:100],
                "netWeight": str(weight),
                "netValue": "%.2f" % self._correos_get_goods_value(lines, euro, tax_included=False),
                "tariffNumber": tariff_number,
                "countryOrigin": (product.country_of_origin or warehouse_country)._correos_get_country_code(),
            })

    # ------------------------------------------------------------------
    # Correos: cash on delivery, declared value, insurance and signature
    # ------------------------------------------------------------------

    def _correos_get_goods_value(self, move_lines, to_currency, tax_included=True):
        """ Sales value of the shipped quantities only, so that every backorder gets its own value. Without a currency
            rate Odoo would convert 1:1 and send a wrong amount to Correos """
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
                for used_currency in currency | to_currency:
                    if not used_currency.active or (used_currency != line.company_id.currency_id
                                                    and not used_currency.rate_ids):
                        raise ValidationError(_(
                            "Correos needs the amounts in EUR. Activate the currency %s and set its rate in "
                            "Accounting > Configuration > Currencies.", used_currency.name))
                value = currency._convert(value, to_currency, line.company_id, fields.Date.context_today(self))
            total += value
        return to_currency.round(total)

    def _correos_check_amount(self, picking, amount, field_name, limit=0.0):
        """ Return the amount in cents, as Correos expects it """
        label = picking._fields[field_name].get_description(self.env)['string']
        if amount <= 0:
            raise ValidationError(_("%(field)s has no amount. Enter it on the tab Correos of %(picking)s.",
                                    field=label, picking=picking.name))
        if limit and amount > limit:
            raise ValidationError(_(
                "%(field)s of %(picking)s is %(amount).2f EUR, but Correos accepts at most %(limit).2f EUR. Change it "
                "on the tab Correos of the delivery order, or split the delivery.",
                field=label, picking=picking.name, amount=amount, limit=limit))
        return str(round(amount * 100))

    def _correos_get_additional_values(self, picking):
        """ Services enabled on the shipping method, in the format of Correos """
        service = self.corres_product_code_delivery_mode
        not_supported = _("%(option)s is not possible with the Correos Service of the shipping method %(carrier)s. "
                          "Disable it or choose another service.")
        # Fill the empty amounts of the delivery order: an amount entered manually is kept
        euro = self.env.ref('base.EUR')
        move_lines = picking.move_line_ids.filtered(lambda x: x.quantity > 0 and x.product_id.type == 'consu')
        order = picking.sale_id.sudo()
        if self.correos_cash_on_delivery and not picking.correos_cod_amount and order:
            amount = self._correos_get_goods_value(move_lines, euro)
            if not order.picking_ids.filtered(
                    lambda p: p != picking and p.state != 'cancel' and p.correos_cod_amount):
                # Delivery costs and other charges of the order are collected with the first delivery
                charges = order.amount_total - sum(order.order_line.filtered('move_ids').mapped('price_total'))
                amount += order.currency_id._convert(charges, euro, picking.company_id,
                                                     fields.Date.context_today(self))
            picking.correos_cod_amount = amount
        if self.correos_declared_value and not picking.correos_declared_amount:
            picking.correos_declared_amount = self._correos_get_goods_value(move_lines, euro)
        if self.correos_insurance and not picking.correos_insurance_amount:
            picking.correos_insurance_amount = self._correos_get_goods_value(move_lines, euro)

        values = []
        if self.correos_cash_on_delivery:
            code = CORREOS_COD_VALUES.get(service)
            if not code:
                raise ValidationError(not_supported % {'option': _("Cash on Delivery"), 'carrier': self.name})
            amount = self._correos_check_amount(picking, picking.correos_cod_amount, 'correos_cod_amount',
                                                CORREOS_COD_LIMITS[code])
            value_fields = [{"fieldId": "1", "value": amount}]
            if code == 'REINPO':
                if not re.fullmatch(r'\d{7}', self.correos_cod_office_code or ''):
                    raise ValidationError(
                        _("Enter the COD Office Code (7 digits) on the shipping method %s.", self.name))
                value_fields.append({"fieldId": "17", "value": self.correos_cod_office_code})
            else:
                iban = re.sub(r'\s', '', self.company_id.sudo().correos_cod_iban or '').upper()
                if not iban:
                    raise ValidationError(_("Enter the Cash on Delivery IBAN on the company %s, tab 'Correos "
                                            "Configuration'.", self.company_id.name))
                value_fields += [{"fieldId": "3", "value": iban},
                                 {"fieldId": "4", "value": "Y" if self.correos_cod_bulk_payment else "N"}]
            values.append({"additionalValueId": code, "fields": value_fields})
        if self.correos_declared_value:
            code = CORREOS_DECLARED_VALUES.get(service)
            if not code:
                raise ValidationError(not_supported % {'option': _("Declared Value"), 'carrier': self.name})
            amount = self._correos_check_amount(picking, picking.correos_declared_amount, 'correos_declared_amount',
                                                CORREOS_DECLARED_VALUE_LIMITS.get(code, 0.0))
            values.append({"additionalValueId": code, "fields": [{"fieldId": "1", "value": amount}]})
        if self.correos_insurance:
            if service not in CORREOS_INSURANCE_PRODUCTS:
                raise ValidationError(not_supported % {'option': _("Insurance"), 'carrier': self.name})
            amount = self._correos_check_amount(picking, picking.correos_insurance_amount, 'correos_insurance_amount')
            values.append({"additionalValueId": "SEINPA", "fields": [{"fieldId": "1", "value": amount}]})
        if self.correos_signature_confirmation:
            if service not in CORREOS_SIGNATURE_PRODUCTS:
                raise ValidationError(not_supported % {'option': _("Signature Confirmation"), 'carrier': self.name})
            values.append({"additionalValueId": self.correos_signature_confirmation, "fields": []})
        return values

    # ------------------------------------------------------------------
    # Correos: pickup points (offices and Citypaq)
    # ------------------------------------------------------------------

    def _correos_provider_get_close_locations(self, partner_address, all_points=False, **kwargs):
        """ The points of the province with the closest post code. Odoo calls this method by its name at the website
            checkout; its map cannot show a point without coordinates. The sales order asks for all points """
        zip_code = re.sub(r'\D', '', partner_address.zip or '')
        if len(zip_code) != 5 or partner_address.country_id.code not in ('ES', False):
            raise ValidationError(_("Correos points exist only in Spain. Enter a Spanish ZIP code with 5 digits in the "
                                    "delivery address."))
        company = self.company_id or self.env.company
        api_url = company._correos_get_api_url()
        citypaq = self.corres_product_code_delivery_mode.endswith('|CIUAOF')
        if citypaq:
            api_url += '/logistics/terminals/api/v1/homepaqs'
            params = {'terminalStates': 'ACTIVO', 'postalCodeBeg': zip_code[:2]}
        else:
            api_url += '/admissions/admmae/api/v1/operativeUnit'
            params = {'provinceCode': zip_code[:2], 'size': 1000}
        response_status, response_data = self.correos_provider_create_shipment(
            "GET", api_url, None, self._correos_get_header(company), params=params)
        if not response_status:
            raise ValidationError(_("Correos points: %s", response_data))
        if isinstance(response_data, dict):
            response_data = response_data.get('content') or ([response_data] if response_data.get('unitCode') else [])

        locations = []
        for point in response_data:
            if citypaq:
                # The other terminals belong to private buildings
                if point.get('terminalType') != 'PUBLICO':
                    continue
                code, name = point.get('terminalId'), point.get('alias')
                street = " ".join(
                    filter(None, [point.get('roadType'), point.get('addressName'), point.get('addressNumber')]))
                city = point.get('municipality')
                latitude, longitude = point.get('latitudeWGS84'), point.get('longitudeWGS84')
                hours = [point.get('%sSchedule' % day) for day in CORREOS_WEEK_DAYS]
                if point.get('openingTimes') is True:
                    hours = ['00:00 - 24:00'] * 7
            else:
                code, name = point.get('unitCode'), point.get('unitName')
                street = point.get('normalizedAddress') or " ".join(
                    filter(None, [point.get('address'), point.get('numberAddress')]))
                city = point.get('municipalityName')
                latitude, longitude = point.get('coorLatWGS84'), point.get('coorLonWGS84')
                # Correos writes 'mondaySchedules', but 'tuesdaySchedule'
                hours = [point.get('%sSchedule' % day) or point.get('%sSchedules' % day) for day in CORREOS_WEEK_DAYS]
            if not code or not (all_points or latitude and longitude):
                continue
            locations.append({
                'id': str(code),
                'name': name or str(code),
                'street': street or '',
                'city': city or '',
                'zip_code': str(point.get('postalCode') or ''),
                'country_code': 'ES',
                'latitude': str(latitude or '').replace(',', '.'),
                'longitude': str(longitude or '').replace(',', '.'),
                'opening_hours': {str(day): [str(value)] if value else [] for day, value in enumerate(hours)},
                'additional_data': {
                    'opening_hours': ", ".join("%s %s" % (day.capitalize(), value)
                                               for day, value in zip(CORREOS_WEEK_DAYS, hours) if value),
                },
            })
        locations.sort(key=lambda point: abs(int(re.sub(r'\D', '', point['zip_code']) or 0) - int(zip_code)))
        limit = self.correos_point_limit
        return locations[:limit] if limit > 0 else locations
