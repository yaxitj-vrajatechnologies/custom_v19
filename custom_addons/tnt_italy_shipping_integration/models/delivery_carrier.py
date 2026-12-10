import re
import math
import html
import logging
import binascii
import requests
import xml.etree.ElementTree as etree
from odoo import models, fields, api, _
from odoo.addons.tnt_italy_shipping_integration.models.tnt_italy_response import Response

from odoo.exceptions import ValidationError

_logger = logging.getLogger("TNT Italy")


class DeliveryCarrier(models.Model):
    _inherit = "delivery.carrier"

    delivery_type = fields.Selection(selection_add=[("tnt_it", "TNT Italy")], ondelete={'tnt_it': 'set default'})
    package_id = fields.Many2one('stock.package.type', string="package", help="please select package type")
    package_type = fields.Selection([('C', 'Package'),
                                     ('S', 'Documents'),
                                     ('B', 'Small fashion package'),
                                     ('D', 'Large fashion package')])
    terms_of_payment = fields.Selection([('S', 'Sender'),
                                         ('R', 'Receiver')])

    item_type = fields.Selection([('C', 'Package'),
                                  ('S', 'Documents'),
                                  ('B', 'Small fashion package'),
                                  ('D', 'Large fashion package')])
    product_code = fields.Selection([('48N', '48N-Economy Express'),
                                     ('412', '412-12:00 Economy Express'),
                                     ('15D', '15D-Express'),
                                     ('15N', '15N-Express'),
                                     ('09D', '09D-9:00 Express'),
                                     ('09N', '09N-9:00 Express'),
                                     ('10D', '10D-10:00 Express'),
                                     ('10N', '10N-10:00 Express'),
                                     ('12D', '12D-12:00 Express'),
                                     ('12N', '12N-12:00 Express'),
                                     ('D', 'D-10:00 Express'),
                                     ('T', 'T-12:00 Express'),
                                     ('A', 'A-Express (Air SCS)'),
                                     ('N', 'N-Express/Economy Express (Road SCS)'),
                                     ])
    tnt_it_cod_commission = fields.Selection([('S', 'Sender'),
                                              ('R', 'Receiver')], string="COD Commission Paid By", default='S',
                                             help="Who pays the TNT commission for Cash On Delivery: Sender or "
                                                  "Receiver (TNT field codcommission). Used only when Cash On "
                                                  "Delivery is ticked on the delivery order.")
    tnt_it_insurance_commission = fields.Selection([('S', 'Sender'),
                                                    ('R', 'Receiver')], string="Insurance Commission Paid By",
                                                   default='S',
                                                   help="Who pays the TNT insurance premium: Sender or Receiver "
                                                        "(TNT field insurancecommission). Used only when Insurance "
                                                        "is ticked on the delivery order.")

    def tnt_it_rate_shipment(self, order):
        "This Method Is Used For Get Rate"
        return self.tnt_it_price_check(order)

    def convert_weight(self, weight):
        grams_for_kg = 1000  # 1 Kg to Grams
        grams_for_pound = 453.592  # 1 pounds to Grams
        uom_id = self.env['product.template']._get_weight_uom_id_from_ir_config_parameter()
        if uom_id.name == 'kg':
            return (weight * grams_for_kg)
        elif uom_id.name in ["lb", "lbs"]:
            return (weight * grams_for_pound)
        else:
            return weight

    @api.model
    def tnt_it_send_shipping(self, pickings):
        """This Method Is Used For Send The Data To Shipper"""

        response = []
        for picking in pickings:
            self.tnt_it_check_picking_before_send(picking)
            receiver_id = picking.partner_id
            package_ids = picking.move_line_ids.mapped('result_package_id')
            sender_id = picking.picking_type_id.warehouse_id.partner_id

            if not sender_id.zip or not sender_id.city or not sender_id.country_id:
                raise ValidationError(_("TNT Italy: the sender address is incomplete. Set ZIP, City and Country on "
                                        "the warehouse address (Inventory > Configuration > Warehouses > %s).",
                                        picking.picking_type_id.warehouse_id.name))

            # check Receiver Address
            if not receiver_id.zip or not receiver_id.city or not receiver_id.country_id:
                raise ValidationError(_("TNT Italy: the recipient address is incomplete. Set ZIP, City and Country "
                                        "on the contact %s.", receiver_id.display_name))
            self.tnt_it_check_carrier_configuration()

            is_international = self.tnt_it_is_international(sender_id, receiver_id)
            shipment_node = etree.Element("shipment")
            shipment_node.attrib['xmlns:xsi'] = 'http://www.w3.org/2001/XMLSchema-instance'
            shipment_node.attrib['xsi:noNamespaceSchemaLocation'] = 'c:routinglabel.xsd'
            software_root = etree.SubElement(shipment_node, 'software')
            etree.SubElement(software_root,
                             'application').text = "MYRTLI" if is_international else "MYRTL"
            etree.SubElement(software_root, 'version').text = "1.0"
            root_security = etree.SubElement(shipment_node, 'security')
            etree.SubElement(root_security, 'customer').text = self.company_id.tnt_customer or ''
            etree.SubElement(root_security, 'user').text = self.company_id.tnt_user or ''
            etree.SubElement(root_security, 'password').text = self.company_id.tnt_password or ''
            etree.SubElement(root_security, 'langid').text = self.company_id.tnt_lang_id or 'IT'
            consignment_root = etree.SubElement(shipment_node, 'consignment')
            consignment_root.attrib['action'] = 'I'  # insert
            consignment_root.attrib['cashondelivery'] = 'N'
            consignment_root.attrib['codcommission'] = 'S'
            consignment_root.attrib['hazardous'] = 'N'
            consignment_root.attrib['highvalue'] = 'N'
            consignment_root.attrib['insurance'] = 'N'
            consignment_root.attrib['insurancecommission'] = 'S'
            consignment_root.attrib['international'] = "Y" if is_international else "N"
            # Appendix A: 0 = delivery to the address (the letter "O" is not a valid value)
            consignment_root.attrib['operationaloption'] = '0'
            consignment_root.attrib['specialgoods'] = 'N'
            etree.SubElement(consignment_root, 'laroseDepot').text = ''
            etree.SubElement(consignment_root, 'labelType').text = 'P'
            etree.SubElement(consignment_root,
                             'senderAccId').text = self.company_id.tnt_sender_acc_id or ''
            etree.SubElement(consignment_root, 'consignmentno').text = ''
            etree.SubElement(consignment_root, 'PrintInstrDocs').text = 'Y'
            etree.SubElement(consignment_root, 'consignmenttype').text = 'T'
            etree.SubElement(consignment_root, 'actualweight').text = str(int(self.convert_weight(picking.shipping_weight))).zfill(8)
            etree.SubElement(consignment_root, 'actualvolume').text = self.tnt_it_get_volume(picking, is_international)
            # filled in tnt_it_add_consignment_services
            etree.SubElement(consignment_root, 'totalpackages').text = ''
            etree.SubElement(consignment_root, 'packagetype').text = '%s' % self.package_type
            etree.SubElement(consignment_root, 'division').text = 'G' if is_international else 'D'
            etree.SubElement(consignment_root, 'product').text = '%s' % self.product_code
            etree.SubElement(consignment_root, 'packingdesc').text = ''
            # Customer Reference: the sale order (or delivery order) number, so the shipment can be found at TNT
            etree.SubElement(consignment_root, 'reference').text = (picking.origin or picking.name)[
                :24 if is_international else 10]
            etree.SubElement(consignment_root, 'collectiondate').text = '%s' % picking.scheduled_date.strftime("%d%m%Y")
            etree.SubElement(consignment_root, 'termsofpayment').text = '%s' % self.terms_of_payment
            etree.SubElement(consignment_root, 'systemcode').text = 'RL'
            etree.SubElement(consignment_root, 'systemversion').text = "1.0"
            etree.SubElement(consignment_root, 'codfvalue').text = '0'
            etree.SubElement(consignment_root, 'codfcurrency').text = ''
            addresses_root = etree.SubElement(consignment_root, 'addresses')
            address_node = etree.SubElement(addresses_root, 'address')
            etree.SubElement(address_node, 'addressType').text = 'S'
            addrline1, addrline2 = sender_id.street or '', sender_id.street2 or ''
            if not is_international and addrline2:
                # addrline2 is for international only: keep the second line by adding it to the first
                addrline1, addrline2 = ", ".join(text for text in [addrline1, addrline2] if text), ''
            # TNT wants digits only, split into phone1 (prefix) and phone2 (number)
            phone1, phone2 = self.tnt_it_split_phone(sender_id.phone)
            etree.SubElement(address_node, 'addrline1').text = addrline1[:35]
            etree.SubElement(address_node, 'addrline2').text = addrline2[:35]
            etree.SubElement(address_node, 'postcode').text = (sender_id.zip or '')[:9]
            etree.SubElement(address_node, 'phone1').text = phone1
            etree.SubElement(address_node, 'phone2').text = phone2
            etree.SubElement(address_node, 'name').text = (sender_id.name or '')[:50]
            etree.SubElement(address_node, 'country').text = sender_id.country_id.code or ''
            etree.SubElement(address_node, 'town').text = (sender_id.city or '')[:30]
            etree.SubElement(address_node, 'email').text = (sender_id.email or '')[:50]
            etree.SubElement(address_node, 'contactname').text = (sender_id.name or '')[:22]
            etree.SubElement(address_node, 'province').text = (sender_id.state_id.code or '')[:5]
            address_node_2 = etree.SubElement(addresses_root, 'address')
            etree.SubElement(address_node_2, 'addressType').text = 'R'
            addrline1, addrline2 = receiver_id.street or '', receiver_id.street2 or ''
            if not is_international and addrline2:
                # addrline2 is for international only: keep the second line by adding it to the first
                addrline1, addrline2 = ", ".join(text for text in [addrline1, addrline2] if text), ''
            # TNT wants digits only, split into phone1 (prefix) and phone2 (number)
            phone1, phone2 = self.tnt_it_split_phone(receiver_id.phone)
            etree.SubElement(address_node_2, 'addrline1').text = addrline1[:35]
            etree.SubElement(address_node_2, 'addrline2').text = addrline2[:35]
            etree.SubElement(address_node_2, 'postcode').text = (receiver_id.zip or '')[:9]
            etree.SubElement(address_node_2, 'phone1').text = phone1
            etree.SubElement(address_node_2, 'phone2').text = phone2
            etree.SubElement(address_node_2, 'name').text = (receiver_id.name or '')[:50]
            etree.SubElement(address_node_2, 'country').text = receiver_id.country_id.code or ''
            etree.SubElement(address_node_2, 'town').text = (receiver_id.city or '')[:30]
            etree.SubElement(address_node_2, 'email').text = (receiver_id.email or '')[:50]
            etree.SubElement(address_node_2, 'contactname').text = (receiver_id.name or '')[:22]
            etree.SubElement(address_node_2, 'province').text = (receiver_id.state_id.code or '')[:5]

            number_of_packages = len(package_ids) if package_ids else 0
            number_of_packages = number_of_packages + 1 if picking.weight_bulk else number_of_packages
            for package in package_ids:
                dim_root = etree.SubElement(consignment_root, 'dimensions')
                dim_root.attrib['itemaction'] = 'I'
                etree.SubElement(dim_root, 'itemsequenceno').text = ''
                etree.SubElement(dim_root, 'itemtype').text = '%s' % self.item_type
                etree.SubElement(dim_root, 'itemreference').text = ('%s' % package.name)[:24]
                etree.SubElement(dim_root, 'weight').text = str(int(self.convert_weight(package.shipping_weight))).zfill(8)
                etree.SubElement(dim_root, 'quantity').text = "1"
            if picking.weight_bulk:
                dim_root = etree.SubElement(consignment_root, 'dimensions')
                dim_root.attrib['itemaction'] = 'I'
                etree.SubElement(dim_root, 'itemsequenceno').text = ''
                etree.SubElement(dim_root, 'itemtype').text = '%s' % self.item_type
                etree.SubElement(dim_root,
                                 'itemreference').text = (self.package_id.name or '')[:24]
                etree.SubElement(dim_root, 'weight').text = str(int(self.convert_weight(picking.weight_bulk))).zfill(8)
                etree.SubElement(dim_root, 'quantity').text = "1"
            self.tnt_it_add_consignment_services(picking, consignment_root, number_of_packages)

            shipment = etree.tostring(shipment_node, encoding='unicode')
            body_data = html.escape(shipment)

            try:
                request_data = """ <Envelope xmlns="http://schemas.xmlsoap.org/soap/envelope/">
                    <Body>
                        <getPDFLabel xmlns="http://services.resi.tnt.com">
                            <inputXml xmlns="http://services.resi.tnt.com">&lt;?xml version=&quot;1.0&quot; encoding=&quot;UTF-8&quot;?&gt;
                                {}
                            </inputXml>
                        </getPDFLabel>
                    </Body>
                </Envelope>""".format(body_data)

                _logger.info("Shipping Request Data:::: %s" % request_data.replace(
                    html.escape('<password>%s</password>' % html.escape(self.company_id.tnt_password or '', quote=False)),
                    html.escape('<password>****</password>')))
                headers = {'Content-Type': 'application/xml'}
                url = self.company_id and self.company_id.tnt_api_url

                response_data = requests.request(method="POST", url=url, headers=headers,
                                                 data=request_data, timeout=60)
                _logger.info("Shipping Response Data:::: %s" % response_data.content)
                if response_data.status_code in [200, 201]:
                    api = Response(response_data.content)
                    response_data = api.dict()
                    _logger.info(response_data)
                    common_response = response_data.get('Envelope') and response_data.get('Envelope').get(
                        'Body') and response_data.get('Envelope').get('Body').get('getPDFLabelResponse') and \
                                      response_data.get('Envelope').get('Body').get('getPDFLabelResponse').get(
                                          'getPDFLabelReturn') or False
                    check_error = common_response and common_response.get('documentCorrect')
                    if not check_error or check_error in ('0', 'false'):
                        raise ValidationError(self.tnt_it_get_label_error(common_response, response_data))
                    outputstring = bytes(common_response.get('outputString'), 'utf-8')
                    response_for_tracking = Response(outputstring)
                    tracking_res_json = response_for_tracking.dict()
                    _logger.info(response_for_tracking)
                    tracking_number = tracking_res_json.get('Label').get('Complete').get('ConsignmentNo')
                    label_data = common_response.get('binaryDocument')
                    binary_data = binascii.a2b_base64(
                        str(label_data))  # This Function is Used For Convert Base64 Label data in PDF format
                    logmessage = ("Label Generated Successfully")
                    picking.message_post(body=logmessage, attachments=[("%s.pdf" % (picking.name), binary_data)])

                    shipping_data = {'exact_price': self.tnt_it_get_picking_price(picking), 'tracking_number': tracking_number}
                    response += [shipping_data]
                else:
                    raise ValidationError(response_data.content)
            except Exception as e:
                raise ValidationError(e)
        return response

    def tnt_it_check_carrier_configuration(self):
        """Check the TNT Configuration tab of the delivery method before calling the API"""
        if not self.company_id:
            raise ValidationError(_("TNT Italy: set the Company on delivery method %s (TNT Configuration tab). The "
                                    "TNT login is read from that company.", self.name))
        missing = [label for field_name, label in [('package_type', _("Package Type")),
                                                   ('terms_of_payment', _("Terms Of Payment")),
                                                   ('item_type', _("Item Type")),
                                                   ('product_code', _("Product Code"))] if not self[field_name]]
        if missing:
            raise ValidationError(_("TNT Italy: set %(fields)s on the delivery method %(carrier)s (TNT Configuration tab).",
                                    fields=", ".join(missing), carrier=self.name))

    def tnt_it_get_label_error(self, common_response, response_data):
        """Return the TNT error message of a refused label (outputString), or the raw answer if TNT sent none"""
        output_string = common_response and common_response.get('outputString')
        if output_string:
            try:
                messages = [node.text.strip() for node in etree.fromstring(output_string.encode('utf-8')).iter()
                            if node.tag in ('Message', 'IMessage') and node.text and node.text.strip()]
                if messages:
                    return _("TNT Italy refused the shipment: %s", " / ".join(messages))
            except etree.ParseError:
                pass
            return _("TNT Italy refused the shipment: %s", output_string[:500])
        return _("TNT Italy refused the shipment: %s", str(response_data)[:500])

    def tnt_it_check_picking_before_send(self, picking):
        """Stop before calling TNT when the delivery order already has a consignment or a phone is missing"""
        if picking.carrier_tracking_ref:
            raise ValidationError(_("TNT Italy: delivery order %(picking)s already has TNT consignment %(ref)s. To "
                                    "create a new consignment, first clear the Tracking Reference.",
                                    picking=picking.name, ref=picking.carrier_tracking_ref))
        sender_id = picking.picking_type_id.warehouse_id.partner_id
        if not sender_id.phone:
            raise ValidationError(_("TNT Italy: TNT requires the sender phone. Set a phone on the warehouse "
                                    "address %s.", sender_id.display_name))
        if not picking.partner_id.phone:
            raise ValidationError(_("TNT Italy: TNT requires the recipient phone. Set a phone on the contact %s.",
                                    picking.partner_id.display_name))

    def tnt_it_get_picking_price(self, picking):
        """TNT price of this delivery order (its own weight), in the sale order currency, or 0.0 when the price
        check is not enabled or TNT gives no price. Never blocks the label."""
        try:
            result = self.tnt_it_price_check(picking.sale_id, weight=picking.shipping_weight)
        except Exception as e:
            # the TNT consignment already exists at this point: a price problem must not undo the delivery order
            _logger.warning("TNT Italy: no shipping cost for %s: %s", picking.name, e)
            return 0.0
        return result['price'] if result.get('success') else 0.0

    def tnt_it_add_package_sizes(self, picking, consignment_root):
        """Add <volume>, <length>, <height>, <width> to each <dimensions> item (manual page 14):
        volume NNNNddd (m³, 3 decimals, max 7 digits), length/height/width NNNddd (cm, 3 decimals, max 6 digits).
        Items are in the same order as created: one per package, then the products not in a package."""
        package_types = [package.package_type_id for package in picking.move_line_ids.result_package_id]
        if picking.weight_bulk:
            package_types.append(self.package_id)
        length_uom = self.env['product.template']._get_length_uom_id_from_ir_config_parameter()
        cm_uom = self.env.ref('uom.product_uom_cm')
        for dimensions_node, package_type in zip(consignment_root.iter('dimensions'), package_types):
            sizes_cm = [length_uom._compute_quantity(value, cm_uom, round=False) for value in
                        (package_type.packaging_length, package_type.height, package_type.width)]
            if not package_type or not all(sizes_cm):
                continue
            if max(sizes_cm) > 999.999:
                raise ValidationError(_("TNT Italy: package type %s is longer than 999 cm on one side. Check its "
                                        "Length, Width and Height.", package_type.name))
            volume_m3 = sizes_cm[0] * sizes_cm[1] * sizes_cm[2] / 1000000
            volume_text = str(int(round(volume_m3 * 1000))).zfill(7)
            if len(volume_text) > 7:
                raise ValidationError(_("TNT Italy: package type %s is bigger than 9999.999 m³. Check its Length, "
                                        "Width and Height.", package_type.name))
            # schema order: itemsequenceno, itemtype, itemreference, volume, weight, length, height, width, quantity
            reference_node = dimensions_node.find('itemreference')
            volume_node = etree.Element('volume')
            volume_node.text = volume_text
            dimensions_node.insert(list(dimensions_node).index(reference_node) + 1, volume_node)
            weight_node = dimensions_node.find('weight')
            position = list(dimensions_node).index(weight_node)
            for offset, (tag, size_cm) in enumerate(zip(('length', 'height', 'width'), sizes_cm), start=1):
                size_node = etree.Element(tag)
                size_node.text = str(int(round(size_cm * 1000))).zfill(6)
                dimensions_node.insert(position + offset, size_node)

    def tnt_it_format_amount(self, amount, field_label, picking):
        """Return the amount in the TNT format EEEEEEEEEEEcc (13 digits, last 2 are decimals, no separator)"""
        value = str(int(round(amount * 100))).zfill(13)
        if len(value) > 13:
            raise ValidationError(_("TNT Italy: %(field)s on delivery order %(picking)s is too high. "
                                    "The maximum is 99,999,999,999.99 EUR.", field=field_label, picking=picking.name))
        return value

    def tnt_it_is_international(self, sender_id, receiver_id):
        """TNT Italy rule: shipments to San Marino and Vatican City are handled as domestic"""
        if sender_id.country_id == receiver_id.country_id:
            return False
        return not {sender_id.country_id.code, receiver_id.country_id.code} <= {'IT', 'SM', 'VA'}

    def tnt_it_check_product_route(self, is_international):
        """TNT product table (manual page 40): division D products are domestic, division G are international"""
        domestic_products = ['D', 'T', 'N', 'A']
        if is_international and self.product_code in domestic_products:
            return _("TNT Italy: Product Code %(code)s is a domestic product (Italy, San Marino, Vatican City). For "
                     "international shipments choose an international product (48N, 412, 15D, 15N, 09D, 09N, 10D, "
                     "10N, 12D, 12N) on delivery method %(carrier)s.", code=self.product_code, carrier=self.name)
        if not is_international and self.product_code not in domestic_products:
            return _("TNT Italy: Product Code %(code)s is an international product. For domestic shipments (Italy, "
                     "San Marino, Vatican City) choose D, T, N or A on delivery method %(carrier)s.",
                     code=self.product_code, carrier=self.name)
        # international: 15D, 09D, 10D, 12D are document (DOC) services, the others are non-document (NONDOC)
        document_products = ['15D', '09D', '10D', '12D']
        if is_international and self.product_code in document_products and self.package_type != 'S':
            return _("TNT Italy: Product Code %(code)s is a documents service. Set Package Type to Documents on "
                     "delivery method %(carrier)s, or choose a parcel service (48N, 412, 15N, 09N, 10N, 12N).",
                     code=self.product_code, carrier=self.name)
        if is_international and self.product_code not in document_products and self.package_type == 'S':
            return _("TNT Italy: Product Code %(code)s is a parcel service and cannot carry the Documents package "
                     "type. Choose a documents service (15D, 09D, 10D, 12D) on delivery method %(carrier)s.",
                     code=self.product_code, carrier=self.name)
        return False

    def tnt_it_insert_after(self, consignment_root, after_tag, tag, text):
        """Insert a new element right after an existing one, to keep the TNT schema order"""
        new_node = etree.Element(tag)
        new_node.text = text
        after_node = consignment_root.find(after_tag)
        consignment_root.insert(list(consignment_root).index(after_node) + 1, new_node)
        return new_node

    def tnt_it_get_volume(self, picking, is_international):
        """Return actualvolume in the TNT format MMMMmmm (cubic metres with 3 decimals, max 7 digits)"""
        length_uom = self.env['product.template']._get_length_uom_id_from_ir_config_parameter()
        to_meter = length_uom._compute_quantity(1.0, self.env.ref('uom.product_uom_meter'), round=False)
        # volume in thousandths of a cubic metre (the TNT unit)
        raw_volume = self.get_total_volume(picking) * (to_meter ** 3) * 1000
        # a real but very small volume must not become 0: send the TNT minimum (0.001 m³)
        volume_units = max(int(round(raw_volume)), 1) if raw_volume > 0 else 0
        volume = str(volume_units).zfill(7)
        if is_international and not int(volume):
            raise ValidationError(_("TNT Italy: the volume is mandatory for international shipments. Set Length, "
                                    "Width and Height on the package types used in delivery order %s (and on the "
                                    "Parcel of delivery method %s for products not in a package).",
                                    picking.name, self.name))
        if len(volume) > 7:
            raise ValidationError(_("TNT Italy: the total volume of delivery order %s is too high "
                                    "(maximum 9999.999 m³). Check the package type dimensions.", picking.name))
        return volume

    def tnt_it_split_phone(self, phone):
        """TNT wants digits only: phone1 = prefix (max 7 digits), phone2 = number (max 9 digits)"""
        phone = (phone or '').strip()
        # drop an extension such as "ext 99", "x 99", "# 99" or "int. 99" (not part of the number)
        phone = re.sub(r'(?i)\s*(ext\.?|extension|x|#|int\.?|interno)\s*\d+\s*$', '', phone)
        digits = ''.join(char for char in phone if char.isdigit())
        if phone.startswith('+39'):
            digits = digits[2:]
        elif digits.startswith('0039'):
            digits = digits[4:]
        elif digits.startswith('00'):
            digits = digits[2:]
        if len(digits) <= 9:
            return '', digits
        if len(digits) <= 14:
            # same split as the TNT manual example: 011 / 2226111
            return digits[:-7], digits[-7:]
        return digits[:-9][-7:], digits[-9:]

    def tnt_it_add_consignment_services(self, picking, consignment_root, number_of_packages):
        """Add Cash On Delivery, Insurance, Declared Value and Goods Description to the consignment and fix the
        values that the TNT schema requires. Amounts come from the delivery order, so backorders are not
        charged twice."""
        sender_id = picking.picking_type_id.warehouse_id.partner_id
        is_international = self.tnt_it_is_international(sender_id, picking.partner_id)
        route_error = self.tnt_it_check_product_route(is_international)
        if route_error:
            raise ValidationError(route_error)
        self.tnt_it_add_package_sizes(picking, consignment_root)
        if not int(consignment_root.find('actualweight').text or 0):
            raise ValidationError(_("TNT Italy: the weight of delivery order %s is 0. Set a weight on the products "
                                    "or packages.", picking.name))
        if picking.move_line_ids.result_package_id:
            # totalpackages must match the number of <dimensions> items sent (one per package)
            consignment_root.find('totalpackages').text = str(number_of_packages)
        else:
            # no packages: one <dimensions> item repeated No Of Packages times (TNT "quantity" rule)
            no_of_packages = (picking.no_of_packages or '').strip()
            if not no_of_packages.isdigit() or not 0 < int(no_of_packages) <= 99:
                raise ValidationError(_("TNT Italy: No Of Packages on delivery order %s must be a whole number from "
                                        "1 to 99.", picking.name))
            consignment_root.find('totalpackages').text = no_of_packages
            dimensions_node = consignment_root.find('dimensions')
            if dimensions_node is not None:
                dimensions_node.find('quantity').text = no_of_packages
                dimensions_node.find('weight').text = str(int(
                    self.convert_weight(picking.weight_bulk) / int(no_of_packages))).zfill(8)
        # TNT rule: collectiondate must be today or later (error 2231 otherwise)
        today = fields.Date.context_today(self)
        if picking.scheduled_date.date() < today:
            consignment_root.find('collectiondate').text = today.strftime("%d%m%Y")

        options = []
        if picking.tnt_it_insurance:
            if not picking.tnt_it_insurance_value:
                picking.tnt_it_insurance_value = picking.tnt_it_get_order_value()
            if picking.tnt_it_insurance_value <= 0:
                raise ValidationError(_("TNT Italy: enter the TNT Insured Value on delivery order %s, "
                                        "or untick TNT Insurance.", picking.name))
            consignment_root.attrib['insurance'] = 'Y'
            consignment_root.attrib['insurancecommission'] = self.tnt_it_insurance_commission or 'S'
            # schema order: <product>, <vehicle> (not used), <insurancevalue>, <insurancecurrency>
            self.tnt_it_insert_after(consignment_root, 'product', 'insurancevalue', self.tnt_it_format_amount(
                picking.tnt_it_insurance_value, _("TNT Insured Value"), picking))
            self.tnt_it_insert_after(consignment_root, 'insurancevalue', 'insurancecurrency', picking.company_id.currency_id.name)
            if is_international:
                options.append('IN')

        if is_international:
            if picking.tnt_it_declared_value <= 0:
                raise ValidationError(_("TNT Italy: enter the TNT Declared Value on delivery order %s. "
                                        "It is required for international shipments.", picking.name))
            # schema order: <collectiondate>, <collectiontime> (not used), <invoicevalue>, <invoicecurrency>
            self.tnt_it_insert_after(consignment_root, 'collectiondate', 'invoicevalue', self.tnt_it_format_amount(
                picking.tnt_it_declared_value, _("TNT Declared Value"), picking))
            self.tnt_it_insert_after(consignment_root, 'invoicevalue', 'invoicecurrency', picking.company_id.currency_id.name)

        if options:
            # schema order: <specialinstructions>, <options>, <termsofpayment>
            options_node = etree.Element('options')
            for option in options:
                etree.SubElement(options_node, 'option').text = option
            termsofpayment_node = consignment_root.find('termsofpayment')
            consignment_root.insert(list(consignment_root).index(termsofpayment_node), options_node)

        if picking.tnt_it_cash_on_delivery:
            if is_international:
                raise ValidationError(_("TNT Italy: Cash On Delivery is only available for domestic shipments "
                                        "(Italy, San Marino, Vatican City). Untick TNT Cash On Delivery on delivery "
                                        "order %s.", picking.name))

            if picking.tnt_it_cod_amount <= 0:
                raise ValidationError(_("TNT Italy: enter the TNT COD Amount on delivery order %s, "
                                        "or untick TNT Cash On Delivery.", picking.name))
            consignment_root.attrib['cashondelivery'] = 'Y'
            consignment_root.attrib['codcommission'] = self.tnt_it_cod_commission or 'S'
            consignment_root.find('codfvalue').text = self.tnt_it_format_amount(
                picking.tnt_it_cod_amount, _("TNT COD Amount"), picking)
            consignment_root.find('codfcurrency').text = picking.company_id.currency_id.name

        if is_international:
            goods_description = picking.tnt_it_goods_description or ', '.join(
                picking.move_ids.product_id.mapped('name'))
            # schema order: <codfvalue>, <codfcurrency>, <goodsdesc>
            self.tnt_it_insert_after(consignment_root, 'codfcurrency', 'goodsdesc', goods_description[:30])

    def tnt_it_xml_services_request(self, xml_root, company):
        """POST an XML document to the TNT XMLServices endpoint (HTTPS, POST, variable xmlin)"""
        url = company.tnt_xml_services_url
        if not url:
            raise ValidationError(_("TNT Italy: set TNT XML Services URL on the company %s (TNT Italy "
                                    "Configuration tab).", company.name))
        request_xml = '<?xml version="1.0" encoding="UTF-8"?>' + etree.tostring(xml_root, encoding='unicode')
        _logger.info("TNT XML Services Request:::: %s", request_xml.replace(
            '<Password>%s</Password>' % html.escape(company.tnt_password or '', quote=False), '<Password>****</Password>').replace(
            '<password>%s</password>' % html.escape(company.tnt_password or '', quote=False), '<password>****</password>'))
        try:
            response_data = requests.post(url, data={'xmlin': request_xml}, timeout=60)
        except requests.RequestException as e:
            raise ValidationError(_("TNT Italy: could not reach TNT: %s", e))
        _logger.info("TNT XML Services Response:::: %s", response_data.content)
        if response_data.status_code not in [200, 201]:
            raise ValidationError(_("TNT Italy: the TNT XML service answered with HTTP %(code)s: %(text)s",
                                    code=response_data.status_code, text=response_data.text[:500]))
        return response_data

    def tnt_it_get_cm(self, value):
        """Convert a package dimension from the length unit of the database to whole centimetres"""
        length_uom = self.env['product.template']._get_length_uom_id_from_ir_config_parameter()
        return int(math.ceil(length_uom._compute_quantity(value, self.env.ref('uom.product_uom_cm'), round=False)))

    def tnt_it_price_check(self, order, weight=None):
        """Get the TNT price of the selected Product Code with the PriceChecker service (ApplicationFunction
        priceCheck). Prices are the prices of your TNT account (AccountNo), so negotiated rates are returned."""
        company = self.company_id or order.company_id
        receiver_id = order.partner_shipping_id
        sender_id = order.warehouse_id.partner_id
        if not sender_id.country_id:
            error = _("TNT Italy: set the Country on the address of warehouse %s to get a TNT price.",
                      order.warehouse_id.name)
        elif not receiver_id.street or not receiver_id.city or not receiver_id.zip or not receiver_id.country_id:
            error = _("TNT Italy: set Street, City, ZIP and Country on the delivery address %s to get a TNT price.",
                      receiver_id.display_name)
        elif not (company.tnt_sender_acc_id or '').isdigit() or len(company.tnt_sender_acc_id) > 11:
            error = _("TNT Italy: TNT senderAccId on company %s must be numeric (max 11 digits) to get a TNT price.",
                      company.name)
        elif not self.product_code:
            error = _("TNT Italy: set the Product Code on delivery method %s (TNT Configuration tab).", self.name)
        else:
            error = self.tnt_it_check_product_route(self.tnt_it_is_international(sender_id, receiver_id))
        if error:
            return {'success': False, 'price': 0.0, 'error_message': error, 'warning_message': False}
        if not self.package_id or not (self.package_id.packaging_length and self.package_id.width
                                     and self.package_id.height):
            error = _("TNT Italy: set a Parcel with Length, Width and Height on delivery method %s (TNT Configuration "
                      "tab). TNT needs the package size to calculate the price.", self.name)
        if error:
            return {'success': False, 'price': 0.0, 'error_message': error, 'warning_message': False}

        dimensions = [self.tnt_it_get_cm(self.package_id.packaging_length), self.tnt_it_get_cm(self.package_id.height),
                      self.tnt_it_get_cm(self.package_id.width)]
        if max(dimensions) > 99:
            return {'success': False, 'price': 0.0, 'warning_message': False,
                    'error_message': _("TNT Italy: the TNT price check accepts package sizes up to 99 cm. Use a "
                                       "smaller Parcel on delivery method %s.", self.name)}
        order_weight = weight if weight is not None else (self.env.context.get('order_weight')
                                                          or order._get_estimated_weight())
        weight_kg = max(int(math.ceil(self.convert_weight(order_weight) / 1000)), 1)
        if weight_kg > 9999:
            return {'success': False, 'price': 0.0, 'warning_message': False,
                    'error_message': _("TNT Italy: the order weight is too high for a TNT price check (max 9999 kg).")}

        # XML in the order of the TNT PriceChecker schema
        document_node = etree.Element('Document')
        etree.SubElement(document_node, 'Application').text = 'MYSHP'
        etree.SubElement(document_node, 'Version').text = '3.0'
        login_node = etree.SubElement(document_node, 'Login')
        etree.SubElement(login_node, 'Customer').text = company.tnt_customer or ''
        etree.SubElement(login_node, 'User').text = company.tnt_user or ''
        etree.SubElement(login_node, 'Password').text = company.tnt_password or ''
        etree.SubElement(login_node, 'LangID').text = company.tnt_lang_id or 'IT'
        etree.SubElement(document_node, 'ApplicationFunction').text = 'priceCheck'
        details_node = etree.SubElement(document_node, 'Details')
        etree.SubElement(details_node, 'AccountNo').text = company.tnt_sender_acc_id
        items_node = etree.SubElement(etree.SubElement(details_node, 'Package'), 'Items')
        etree.SubElement(items_node, 'ItemSeqNo').text = '1'
        # Type: 0 = Parcel, 1 = Envelope (documents)
        etree.SubElement(items_node, 'Type').text = '1' if self.package_type == 'S' else '0'
        etree.SubElement(items_node, 'INumber').text = '1'
        etree.SubElement(items_node, 'IWeight').text = str(weight_kg)
        etree.SubElement(items_node, 'Length').text = str(dimensions[0])
        etree.SubElement(items_node, 'Height').text = str(dimensions[1])
        etree.SubElement(items_node, 'Width').text = str(dimensions[2])
        common_node = etree.SubElement(details_node, 'Common')
        etree.SubElement(common_node, 'ContactName').text = (receiver_id.name or '')[:50]
        etree.SubElement(common_node, 'Service').text = self.product_code
        etree.SubElement(common_node, 'SenderReference').text = (order.name or '')[:15]
        etree.SubElement(common_node, 'Payment').text = '1' if self.terms_of_payment == 'R' else '0'
        etree.SubElement(details_node, 'CheckPriceEnabled').text = 'Y'
        shipment_node = etree.SubElement(document_node, 'Shipment')
        etree.SubElement(shipment_node, 'Date').text = fields.Date.context_today(self).strftime("%d.%m.%Y")
        address_node = etree.SubElement(etree.SubElement(shipment_node, 'Receiver'), 'Address')
        etree.SubElement(address_node, 'Address').text = (receiver_id.street or '')[:30]
        etree.SubElement(address_node, 'CompanyName').text = (receiver_id.commercial_company_name
                                                              or receiver_id.name or '')[:50]
        etree.SubElement(address_node, 'Town').text = (receiver_id.city or '')[:30]
        etree.SubElement(address_node, 'ProvinceState').text = (receiver_id.state_id.code or '')[:30]
        etree.SubElement(address_node, 'Postcode').text = (receiver_id.zip or '')[:9]
        etree.SubElement(address_node, 'CountryID').text = receiver_id.country_id.code
        eu_countries = self.env.ref('base.europe').country_ids
        etree.SubElement(document_node, 'ExtraCee').text = 'N' if receiver_id.country_id in eu_countries else 'Y'

        try:
            response_data = self.tnt_it_xml_services_request(document_node, company)
            response_root = etree.fromstring(response_data.content)
        except Exception as e:
            error_text = str(e.args[0]) if e.args else str(e)
            if not error_text.startswith("TNT Italy"):
                error_text = _("TNT Italy: %s", error_text)
            return {'success': False, 'price': 0.0, 'error_message': error_text, 'warning_message': False}
        services = {}
        complete_node = response_root.find('Complete')
        if complete_node is not None:
            service_node = complete_node.find('Service')
            pricing_price = (complete_node.findtext('Pricing/Price') or '').strip()
            if service_node is not None and pricing_price:
                services[(service_node.get('cod') or '').strip()] = pricing_price
        # answer with alternatives (manual example, page 37): <ServicesList><Service><Code>D</Code><Price>16,80</Price>
        for service_node in response_root.iter('Service'):
            if service_node.find('Code') is not None and service_node.find('Price') is not None:
                services[(service_node.findtext('Code') or '').strip()] = (service_node.findtext('Price') or '').strip()
        if self.product_code not in services:
            if len(services) == 1 and response_root.find('Complete') is not None:
                (other_code, other_price), = services.items()
                return {'success': False, 'price': 0.0, 'warning_message': False,
                        'error_message': _("TNT Italy: TNT does not offer Product Code %(code)s for this shipment and "
                                           "replaced it with %(other)s (price %(price)s EUR). Choose Product Code "
                                           "%(other)s on delivery method %(carrier)s if it suits you.",
                                           code=self.product_code, other=other_code, price=other_price,
                                           carrier=self.name)}
            tnt_messages = [node.text.strip() for node in response_root.iter('IMessage') if node.text]
            tnt_messages += [node.findtext('Message').strip() for node in response_root.iter('RuntimeError')
                             if node.findtext('Message')]
            message = _("TNT Italy: TNT returned no price for Product Code %(code)s. TNT message: %(tnt_message)s. "
                        "Prices returned: %(prices)s", code=self.product_code,
                        tnt_message=" / ".join(tnt_messages) or response_data.text,
                        prices=", ".join("%s = %s" % (code, price) for code, price in services.items()) or _("none"))
            return {'success': False, 'price': 0.0, 'error_message': message, 'warning_message': False}
        # TNT price format: 16,80 (EUR)
        price_text = services[self.product_code]
        if ',' in price_text:
            price_text = price_text.replace('.', '').replace(',', '.')
        try:
            price = float(price_text)
        except ValueError:
            return {'success': False, 'price': 0.0, 'warning_message': False, 'error_message': _("TNT Italy: TNT returned a price that cannot be read: %s", price_text)}
        tnt_currency = company.currency_id
        if order.currency_id != tnt_currency:
            price = tnt_currency._convert(price, order.currency_id, order.company_id, fields.Date.context_today(self))
        return {'success': True, 'price': price, 'error_message': False,}

    def tnt_it_check_address(self, picking):
        """Validate the town/postcode/province of the recipient with the TNT CheckAddress service (action V)"""
        sender_id = picking.picking_type_id.warehouse_id.partner_id
        receiver_id = picking.partner_id
        if not receiver_id.zip or not receiver_id.city or not receiver_id.country_id:
            raise ValidationError(_("TNT Italy: set ZIP, City and Country on the contact %s before checking the "
                                    "address.", receiver_id.display_name))
        company = self.company_id or picking.company_id
        # XML in the order of the TNT CheckAddress schema
        shipment_node = etree.Element('shipment')
        software_node = etree.SubElement(shipment_node, 'software')
        etree.SubElement(software_node, 'application').text = (
            "MYRTLI" if self.tnt_it_is_international(sender_id, receiver_id) else "MYRTL")
        etree.SubElement(software_node, 'version').text = '1.0'
        security_node = etree.SubElement(shipment_node, 'security')
        etree.SubElement(security_node, 'customer').text = company.tnt_customer or ''
        etree.SubElement(security_node, 'user').text = company.tnt_user or ''
        etree.SubElement(security_node, 'password').text = company.tnt_password or ''
        etree.SubElement(security_node, 'langid').text = company.tnt_lang_id or 'IT'
        consignment_node = etree.SubElement(shipment_node, 'consignment')
        consignment_node.attrib['action'] = 'V'
        address_node = etree.SubElement(etree.SubElement(consignment_node, 'addresses'), 'address')
        etree.SubElement(address_node, 'addressType').text = 'R'
        etree.SubElement(address_node, 'postcode').text = receiver_id.zip[:9]
        etree.SubElement(address_node, 'country').text = receiver_id.country_id.code
        etree.SubElement(address_node, 'town').text = receiver_id.city[:30]
        etree.SubElement(address_node, 'province').text = (receiver_id.state_id.code or '')[:5]
        response_data = self.tnt_it_xml_services_request(shipment_node, company)
        response_root = etree.fromstring(response_data.content)
        if response_root.find('Complete') is not None:
            return True, _("Address of %s validated successfully by TNT.", receiver_id.display_name)
        error_node = response_root.find('Incomplete')
        if error_node is None:
            error_node = response_root.find('RuntimeError')
        error = error_node.findtext('Message') if error_node is not None else response_data.text
        message = _("TNT could not validate the address of %(contact)s: %(error)s",
                    contact=receiver_id.display_name, error=(error or '').strip())
        if response_root.find('.//TownDetails') is not None:
            message = _(
                "TNT rejected the address for %(contact)s. Check the city, ZIP and province.",
                contact=receiver_id.display_name,
            )
        return False, message

    def get_total_volume(self, pickings):
        """return this method return volume of package"""
        total_volume = 0.0
        package_ids = pickings.move_line_ids.mapped('result_package_id')
        for package_id in package_ids:
            total_volume += (
                    package_id.package_type_id.packaging_length *
                    package_id.package_type_id.width *
                    package_id.package_type_id.height)
        if pickings.weight_bulk:
            total_volume += (
                    self.package_id.packaging_length * self.package_id.width * self.package_id.height)
        return total_volume

    def tnt_it_cancel_shipment(self, picking):
        raise ValidationError("You Can Not Cancel Order!")

    def tnt_it_get_tracking_link(self, pickings):
        if self.company_id and self.company_id.tnt_tracking_url:
            return self.company_id.tnt_tracking_url
        else:
            return "https://www.tnt.it/tracking/Tracking.do"