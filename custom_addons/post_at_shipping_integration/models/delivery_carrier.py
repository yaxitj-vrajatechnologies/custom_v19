import binascii
import requests
import logging
from markupsafe import Markup
from odoo import models, fields, api, _
from odoo.addons.post_at_shipping_integration.models.post_at_response import Response
from odoo.exceptions import ValidationError, UserError
import xml.etree.ElementTree as etree

_logger = logging.getLogger("PostAT")


class DeliveryCarrier(models.Model):
    _inherit = "delivery.carrier"

    delivery_type = fields.Selection(selection_add=[("post_at", "Post-AT")], ondelete={'post_at': 'set default'})
    post_at_default_package_id = fields.Many2one("stock.package.type", string="Default Package")

    post_at_product_code = fields.Selection([('28', '28 - Retourpaket'),
                                             ('63', '63- Retourpaket International'),
                                             ('14', '14 - Premium light'),
                                             ('30', '30 - Premium Select'),
                                             ('12', '12 - Kleinpaket'),
                                             ('65', '65 - Next Day'),
                                             ('10', '10 - Paket Österreich'),
                                             ('45', '45 - Paket Premium International'),
                                             ('47', '47 - Combi - freight Österreich'),
                                             ('49', '49 - Combi - freight International'),
                                             ('31', '31 - Paket Premium Österreich B2B'),
                                             ('01', '01 - Post Express Österreich'),
                                             ('46', '46 - Post Express International'),
                                             ('78', '78 - Päckchen M mit Sendungsverfolgung'),
                                             ('70', '70 - Paket Plus Int.Outbound'),
                                             ('69', '69 - Paket Light Int.non boxable Outbound'),
                                             ('66', '66 - Retourpaket International Standard'),
                                             ], default="", string="Post-AT Product Code",
                                            help="Product Code given by Post-At.")

    post_at_paper_layout_id = fields.Selection([('2xA5inA4', '2xA5inA4'),
                                                ('A5', 'A5'),
                                                ('A4', 'A4')], default="2xA5inA4", string="Post-AT Paper Layout",
                                               help="Paper format given by Post-At.")
    post_at_label_format_id = fields.Selection([('100x150', '100x150'),
                                                ('100x200', '100x200')], string="Post-AT Label Format",
                                               default="100x200", help="Label Format given by Post-At.")
    post_at_label_format_type = fields.Selection([('PDF', 'PDF'), ('ZPL2', 'ZPL2')], string="Label Format",
                                                 default="PDF")
    post_at_custom_options = fields.Selection(
        [('1', '1 - Sale of goods'), ('2', '2 - Gift'), ('3', '3 - Documents'), ('4', '4 - Commercial Sample'),
         ('5', '5 - Return of goods'), ('6', '6 - Other ')], default="1", copy=False, string="Customs Option")
    post_at_units = fields.Selection(
        [('BE', 'Bundle'), ('BL', 'Bale, compressed'), ('BN', 'Bale, uncompressed'), ('BO', 'Bottle, cylindric'),
         ('BR', 'Bar'), ('BX', 'Box'), ('DMT', 'Decimetre'), ('FTQ', 'Cubic foot'), ('GRM', 'Gram'),
         ('KGM', 'Kilogram'), ('KTM', 'Kilometre'), ('MTQ', 'Cubic metre'), ('MTR', 'Metre'), ('PCE', 'Piece'),
         ('SA', 'Sack')], default="KGM", copy=False, string="Unit")
    post_at_return_mode = fields.Selection(
        [('1', '1 - Return immediately to sender'), ('2', '2 - Return to sender after … days'),
         ('3', '3 - Treat as abandoned')], string="Return Mode")
    post_at_return_option = fields.Selection([('1', '1 - By Surface'), ('2', '2 - By Air')], string="Return Option")
    post_at_document_id = fields.Selection(
        [('3', '3 - Invoice'), ('4', '4 - Certificate of origin'), ('6', '6 - Export licence'), ('15', '15 - Waybill')],
        string="Document Type", )

    post_at_cod = fields.Boolean(string="Post-AT Cash on Delivery",
                                 help="Post collects the amount from the recipient. The amount is taken from the delivery order.\n"
                                      "Service 006 is sent inside the same country, service 022 for international shipments.\n"
                                      "Limits: EUR 25,000 per shipment, one parcel per delivery order, "
                                      "not possible with a Preferred Pickup Station.")
    post_at_cod_bank_account_id = fields.Many2one("res.partner.bank", string="COD Bank Account",
                                                  domain=lambda self: [('partner_id', 'in', self.env.companies.partner_id.ids)],
                                                  help="Your company bank account where Post transfers the collected amount.\n"
                                                       "It needs an IBAN and a bank with a BIC. IBAN, BIC and account holder together "
                                                       "are limited to 50 characters, a longer account holder name is cut.")
    post_at_insurance = fields.Boolean(string="Additional Insurance",
                                       help="Sends service 063 with the Insured Amount of the delivery order.\n"
                                            "Limit: EUR 10,000.")
    post_at_declared_value = fields.Boolean(string="Declared Value",
                                            help="Sends service 011 with the Declared Amount of the delivery order. "
                                                 "The amount is printed on the label.\nLimit: EUR 10,000.")
    post_at_pickup_service = fields.Selection([('052', '052 - Preferred Post Office'),
                                               ('053', '053 - Preferred Pickup Station'),
                                               ('204', '204 - Direct Delivery (International)')],
                                              string="Pickup Location Service",
                                              help="Delivers to a pickup location. Enter the location code on the delivery order.\n"
                                                   "052 and 053: only inside Austria, the recipient needs an email or phone number.\n"
                                                   "204: only with product 70, the recipient needs an email and a phone number.")
    # The field name is read by Odoo: f'{delivery_type}_use_locations'
    post_at_use_locations = fields.Boolean(string="Use Pickup Point Locations",
                                           help="Let customers choose the Post pickup location in the website checkout, and choose it "
                                                "on the sale order (tab 'Post-AT Pickup Locations').\n"
                                                "Needs the Pickup Location Service 052 or 053.")
    post_at_signature = fields.Boolean(string="Signature Required",
                                       help="Sends service 187, the parcel is handed over only against signature.\n"
                                            "Post offers it for products like 10 and 30, other products can be rejected.")
    post_at_saturday_delivery = fields.Boolean(string="Saturday Delivery",
                                               help="Sends service 027. Only possible with product 01 - Post Express Österreich "
                                                    "and only for postal codes where Post delivers on Saturday.")
    post_at_sender_info = fields.Char(string="Sender Info Contact", size=50,
                                      help="Email address or Austrian mobile number that is sent with service 054 (Absender-Info).\n"
                                           "Leave empty if you do not use this service. Not every product allows it.")

    @api.constrains('delivery_type', 'post_at_product_code', 'post_at_cod', 'post_at_cod_bank_account_id',
                    'post_at_pickup_service', 'post_at_saturday_delivery', 'post_at_use_locations')
    def _check_post_at_services(self):
        for carrier in self.filtered(lambda c: c.delivery_type == 'post_at'):
            bank_account = carrier.post_at_cod_bank_account_id
            if carrier.post_at_cod and not (bank_account.acc_number and bank_account.bank_bic):
                raise ValidationError(_("Cash on Delivery needs a bank account with IBAN and BIC. "
                                        "Select it in 'COD Bank Account' on the shipping method %s.", carrier.name))
            if carrier.post_at_cod and carrier.post_at_pickup_service == '053':
                raise ValidationError(_("Cash on Delivery is not possible with a Preferred Pickup Station. "
                                        "Disable one of them on the shipping method %s.", carrier.name))
            if carrier.post_at_saturday_delivery and carrier.post_at_product_code != '01':
                raise ValidationError(_("Saturday Delivery is only possible with product 01 - Post Express Österreich. "
                                        "Change the 'Post-AT Product Code' on the shipping method %s.", carrier.name))
            if carrier.post_at_use_locations and carrier.post_at_pickup_service not in ('052', '053'):
                raise ValidationError(_("'Use Pickup Point Locations' needs the 'Pickup Location Service' 052 or 053. "
                                        "Select it on the shipping method %s.", carrier.name))
            if carrier.post_at_pickup_service == '204' and carrier.post_at_product_code != '70':
                raise ValidationError(_("Direct Delivery (204) is only possible with product 70 - Paket Plus Int.Outbound. "
                                        "Change the 'Post-AT Product Code' on the shipping method %s.", carrier.name))

    def post_at_rate_shipment(self, orders):
        return {'success': True, 'price': 0.0, 'error_message': False, 'warning_message': False}

    def _post_at_get_close_locations(self, partner_address, **kwargs):
        """Called by Odoo as f'_{delivery_type}_get_close_locations' to fill the pickup location popup."""
        return self.env['post.at.pickup.point'].get_locations(self, partner_address)

    def post_at_get_receiver(self, picking):
        """Odoo replaces the delivery address by the address of the selected pickup location.
        The receiver stays the customer, the pickup location is sent with service 052 or 053."""
        if picking.partner_id.is_pickup_location:
            return picking.partner_id.parent_id
        return picking.partner_id

    def post_at_add_additional_services(self, row_node, picking):
        """Add the additional services of the delivery order to the ImportShipment request.
        An amount of 0 on the delivery order is filled with the value of its delivered products."""
        sale_id = picking.sale_id
        recipient_id = self.post_at_get_receiver(picking)
        currency_id = sale_id.currency_id or picking.company_id.currency_id
        goods_value = sum(picking.move_line_ids.mapped('sale_price'))
        services = []

        # The price of a kit cannot be split over its components, so the amount must be entered by the user
        kit_moves = picking.move_ids.filtered(lambda m: m.sale_line_id and m.sale_line_id.product_id != m.product_id)
        if kit_moves and ((self.post_at_cod and not picking.post_at_cod_amount) or
                          (self.post_at_declared_value and not picking.post_at_declared_amount) or
                          (self.post_at_insurance and not picking.post_at_insured_amount)):
            raise ValidationError(_("The delivery order %s contains a kit, its value cannot be calculated. "
                                    "Enter the amounts in the 'Post-AT Services' section of the delivery order.", picking.name))

        if self.post_at_cod:
            parcel_count = len(picking.move_line_ids.result_package_id) + (1 if picking.weight_bulk else 0)
            if parcel_count > 1:
                raise ValidationError(_("Post collects the Cash on Delivery amount for every parcel. Put all products of %s "
                                        "in one package, or deliver them with separate delivery orders.", picking.name))
            if not picking.post_at_cod_amount:
                cod_amount = goods_value
                # Delivery charge, services and discounts are added only once, to the first delivery order of the sale order
                if not sale_id.picking_ids.filtered(lambda p: p.state == 'done' and p.post_at_cod_amount):
                    cod_amount += sum(sale_id.order_line.filtered(
                        lambda l: l.product_id.type == 'service').mapped('price_total'))
                picking.post_at_cod_amount = cod_amount
            bank_account = self.post_at_cod_bank_account_id
            account_data = "%s|%s|%s" % (bank_account.sanitized_acc_number, bank_account.bank_bic,
                                         bank_account.acc_holder_name or bank_account.partner_id.name)
            warehouse_country = picking.picking_type_id.warehouse_id.partner_id.country_id
            cod_code = '006' if warehouse_country == recipient_id.country_id else '022'
            services.append((cod_code, ["%.2f" % picking.post_at_cod_amount, currency_id.name,
                                        account_data[:50], picking.name[:35]]))

        if self.post_at_declared_value:
            if not picking.post_at_declared_amount:
                picking.post_at_declared_amount = goods_value
            services.append(('011', ["%.2f" % picking.post_at_declared_amount, currency_id.name]))

        if self.post_at_insurance:
            if not picking.post_at_insured_amount:
                # Service 063 has no currency field, so the amount is sent in EUR
                picking.post_at_insured_amount = currency_id._convert(
                    goods_value, self.env.ref('base.EUR'), picking.company_id, fields.Date.context_today(self))
            services.append(('063', ["%.2f" % picking.post_at_insured_amount]))

        if self.post_at_pickup_service:
            pickup_code = (picking.post_at_pickup_code or '').strip()
            if not pickup_code:
                raise ValidationError(_("Enter the 'Pickup Location Code' on the delivery order %s.", picking.name))
            if self.post_at_pickup_service != '204' and not (pickup_code.isdigit() and len(pickup_code) == 17):
                raise ValidationError(_("The 'Pickup Location Code' on the delivery order %s must be the 17-digit Branchkey "
                                        "of the Post list. Do not open that list with Excel, it changes the last digit.",
                                        picking.name))
            if not (recipient_id.email or recipient_id.phone):
                raise ValidationError(_("Delivery to a pickup location needs an email or phone number. "
                                        "Add it on the contact %s.", recipient_id.display_name))
            services.append((self.post_at_pickup_service, [pickup_code]))

        if self.post_at_signature:
            services.append(('187', []))
        if self.post_at_saturday_delivery:
            services.append(('027', []))
        if self.post_at_sender_info:
            services.append(('054', [self.post_at_sender_info]))
        if any(picking.move_line_ids.product_id.mapped('post_at_limited_quantity')):
            services.append(('074', []))

        if services:
            feature_list_node = etree.SubElement(row_node, "post:FeatureList")
            for code, values in services:
                feature_node = etree.SubElement(feature_list_node, "post:AdditionalInformationRow")
                etree.SubElement(feature_node, "post:ThirdPartyID").text = code
                for index, value in enumerate(values, start=1):
                    etree.SubElement(feature_node, "post:Value%s" % index).text = value

    @api.model
    def post_at_send_shipping(self, pickings):
        response = []
        for picking in pickings:
            total_bulk_weight = picking.weight_bulk
            picking_partner_id = self.post_at_get_receiver(picking)
            picking_company_id = picking.picking_type_id.warehouse_id.partner_id

            shipment_request = etree.Element("soapenv:Envelope")
            shipment_request.attrib['xmlns:soapenv'] = 'http://schemas.xmlsoap.org/soap/envelope/'
            shipment_request.attrib['xmlns:post'] = "http://post.ondot.at"

            body_node = etree.SubElement(shipment_request, "soapenv:Body")
            import_shipment_node = etree.SubElement(body_node, "post:ImportShipment")
            row_node = etree.SubElement(import_shipment_node, "post:row")

            business_document_entry_list = etree.SubElement(row_node, "post:BusinessDocumentEntryList")
            etree.SubElement(business_document_entry_list, "post:string").text = "Receipt"

            etree.SubElement(row_node, "post:ClientID").text = str(
                self.company_id and self.company_id.post_at_client_id)
            collolist_node = etree.SubElement(row_node, "post:ColloList")
            for package_id in pickings.move_line_ids.mapped('result_package_id'):
                collolist_row_node = etree.SubElement(collolist_node, "post:ColloRow")
                if picking_company_id.country_id.code != picking_partner_id.country_id.code:
                    colloarticle_list_node = etree.SubElement(collolist_row_node, "post:ColloArticleList")
                    for stock_quant_package in package_id.quant_ids:
                        colloarticle_row_node = etree.SubElement(colloarticle_list_node, "post:ColloArticleRow")
                        product_id = stock_quant_package.product_id
                        # move_line_id = self.env['stock.move.line'].search([('product_id', '=', product_id.id)])
                        find_sale_line_id = pickings.sale_id.order_line.filtered(
                            lambda x: x.product_id == product_id)[:1]
                        if find_sale_line_id and find_sale_line_id.product_qty:
                            single_price_unit = find_sale_line_id.price_subtotal / find_sale_line_id.product_qty
                        else:
                            single_price_unit = product_id.lst_price
                        etree.SubElement(colloarticle_row_node, "post:ArticleName").text = "%s" % (
                                product_id.name or '')
                        etree.SubElement(colloarticle_row_node, "post:ArticleNumber").text = "%s" % (
                                product_id.default_code or '')
                        etree.SubElement(colloarticle_row_node, "post:ConsumerUnitNetWeight").text = "%s" % (
                                product_id.weight or 0.0)
                        etree.SubElement(colloarticle_row_node, "post:CountryOfOriginID").text = "%s" % (
                                product_id.country_of_origin and product_id.country_of_origin.code or "")
                        etree.SubElement(colloarticle_row_node, "post:CurrencyID").text = "%s" % (
                                self.company_id and self.company_id.currency_id and self.company_id.currency_id.name or " ")
                        etree.SubElement(colloarticle_row_node, "post:CustomsOptionID").text = "%s" % (
                            self.post_at_custom_options)
                        etree.SubElement(colloarticle_row_node, "post:HSTariffNumber").text = "%s" % (
                                product_id.hs_code or '')
                        etree.SubElement(colloarticle_row_node, "post:Quantity").text = "%s" % (
                            stock_quant_package.quantity)
                        etree.SubElement(colloarticle_row_node, "post:UnitID").text = "%s" % (
                            self.post_at_units)
                        etree.SubElement(colloarticle_row_node, "post:ValueOfGoodsPerUnit").text = "%s" % (
                            single_price_unit)

                etree.SubElement(collolist_row_node, "post:Height").text = "%s" % (
                    int(package_id.package_type_id and package_id.package_type_id.height or 0))
                etree.SubElement(collolist_row_node, "post:Length").text = "%s" % (
                    int(package_id.package_type_id and package_id.package_type_id.packaging_length or 0))
                etree.SubElement(collolist_row_node, "post:Weight").text = "%s" % (package_id.shipping_weight or 0)
                etree.SubElement(collolist_row_node, "post:Width").text = "%s" % (
                    int(package_id.package_type_id and package_id.package_type_id.width or 0))

            if total_bulk_weight:
                collolist_row_node = etree.SubElement(collolist_node, "post:ColloRow")
                if picking_company_id.country_id.code != picking_partner_id.country_id.code:
                    colloarticle_list_node = etree.SubElement(collolist_row_node, "post:ColloArticleList")
                    for move_line in pickings.move_line_ids:
                        if move_line.product_id and not move_line.result_package_id:
                            colloarticle_row_node = etree.SubElement(colloarticle_list_node, "post:ColloArticleRow")
                            product_id = move_line.product_id
                            find_sale_line_id = pickings.sale_id.order_line.filtered(
                                lambda x: x.product_id == product_id)[:1]
                            if find_sale_line_id and find_sale_line_id.product_qty:
                                single_price_unit = find_sale_line_id.price_subtotal / find_sale_line_id.product_qty
                            else:
                                single_price_unit = product_id.lst_price
                            etree.SubElement(colloarticle_row_node, "post:ArticleName").text = "%s" % (
                                    product_id.name or '')
                            etree.SubElement(colloarticle_row_node, "post:ArticleNumber").text = "%s" % (
                                    product_id.default_code or '')
                            etree.SubElement(colloarticle_row_node, "post:ConsumerUnitNetWeight").text = "%s" % (
                                    product_id.weight or 0.0)
                            etree.SubElement(colloarticle_row_node, "post:CountryOfOriginID").text = "%s" % (
                                    product_id.country_of_origin and product_id.country_of_origin.code or "")
                            etree.SubElement(colloarticle_row_node, "post:CurrencyID").text = "%s" % (
                                    self.company_id and self.company_id.currency_id and self.company_id.currency_id.name or " ")
                            etree.SubElement(colloarticle_row_node, "post:CustomsOptionID").text = "%s" % (
                                self.post_at_custom_options)
                            etree.SubElement(colloarticle_row_node, "post:HSTariffNumber").text = "%s" % (
                                    product_id.hs_code or '')
                            etree.SubElement(colloarticle_row_node, "post:Quantity").text = "%s" % (
                                move_line.quantity)
                            etree.SubElement(colloarticle_row_node, "post:UnitID").text = "%s" % (
                                self.post_at_units)
                            etree.SubElement(colloarticle_row_node, "post:ValueOfGoodsPerUnit").text = "%s" % (
                                single_price_unit)
                etree.SubElement(collolist_row_node, "post:Height").text = "%s" % (
                    int(self.post_at_default_package_id.height or 0))
                etree.SubElement(collolist_row_node, "post:Length").text = "%s" % (
                    int(self.post_at_default_package_id.packaging_length or 0))
                etree.SubElement(collolist_row_node, "post:Weight").text = "%s" % (total_bulk_weight)
                etree.SubElement(collolist_row_node, "post:Width").text = "%s" % (
                    int(self.post_at_default_package_id.width or 0))

            etree.SubElement(row_node, "post:DeliveryServiceThirdPartyID").text = self.post_at_product_code
            self.post_at_add_additional_services(row_node, picking)

            recipient_address = etree.SubElement(row_node, "post:OURecipientAddress")
            etree.SubElement(recipient_address, "post:AddressLine1").text = picking_partner_id.street
            etree.SubElement(recipient_address, "post:AddressLine2").text = picking_partner_id.street2 or ""
            etree.SubElement(recipient_address, "post:City").text = picking_partner_id.city
            etree.SubElement(recipient_address,
                             "post:CountryID").text = picking_partner_id.country_id and picking_partner_id.country_id.code
            etree.SubElement(recipient_address, "post:Email").text = picking_partner_id.email
            etree.SubElement(recipient_address, "post:HouseNumber").text = picking_partner_id.street2
            etree.SubElement(recipient_address, "post:Name1").text = picking_partner_id.name
            etree.SubElement(recipient_address, "post:Name2").text = picking_partner_id.parent_id.name if picking_partner_id.parent_id else ''
            etree.SubElement(recipient_address, "post:PostalCode").text = picking_partner_id.zip
            etree.SubElement(recipient_address, "post:Tel1").text = picking_partner_id.phone

            shipper_address = etree.SubElement(row_node, "post:OUShipperAddress")
            etree.SubElement(shipper_address, "post:AddressLine1").text = picking_company_id.street
            etree.SubElement(shipper_address, "post:AddressLine2").text = picking_company_id.street2 or ""
            etree.SubElement(shipper_address, "post:City").text = picking_company_id.city
            etree.SubElement(shipper_address,
                             "post:CountryID").text = picking_company_id.country_id and picking_company_id.country_id.code
            etree.SubElement(shipper_address, "post:Email").text = picking_company_id.email
            etree.SubElement(shipper_address, "post:HouseNumber").text = picking_company_id.street2
            etree.SubElement(shipper_address, "post:Name1").text = picking_company_id.name
            etree.SubElement(shipper_address, "post:PostalCode").text = picking_company_id.zip

            etree.SubElement(row_node, "post:OrgUnitGuid").text = str(
                self.company_id and self.company_id.post_at_org_unit_guid)
            etree.SubElement(row_node, "post:OrgUnitID").text = str(
                self.company_id and self.company_id.post_at_org_unit_id)
            printernode = etree.SubElement(row_node, "post:PrinterObject")
            if self.post_at_label_format_type == 'ZPL2':
                etree.SubElement(printernode, "post:Encoding").text = 'UTF-8'
            etree.SubElement(printernode, "post:LabelFormatID").text = str(self.post_at_label_format_id)
            etree.SubElement(printernode, "post:LanguageID").text = self.post_at_label_format_type
            if self.post_at_label_format_type == "PDF":
                etree.SubElement(printernode, "post:PaperLayoutID").text = str(self.post_at_paper_layout_id)
            etree.SubElement(row_node, "post:ReturnModeID").text = self.post_at_return_mode
            etree.SubElement(row_node, "post:ReturnOptionID").text = self.post_at_return_option

            shipment_document_entry_list = etree.SubElement(row_node, "post:ShipmentDocumentEntryList")
            shipment_document_entry = etree.SubElement(shipment_document_entry_list, "post:ShipmentDocumentEntry")
            etree.SubElement(shipment_document_entry,
                             "post:DocumentID").text = self.post_at_document_id  # For receipt or CN23 we need to pass it as 3
            etree.SubElement(shipment_document_entry, "post:Quantity").text = "1"

            try:
                headers = {
                    'SOAPAction': 'http://post.ondot.at/IShippingService/ImportShipment',
                    'Content-Type': 'text/xml; charset="utf-8"'}
                url = self.company_id and self.company_id.post_at_api_url
                _logger.info(etree.tostring(shipment_request))
                response_data = requests.request("POST", url, headers=headers, data=etree.tostring(shipment_request))
                if response_data.status_code in [200, 201]:

                    api = Response(response_data)
                    response_data = api.dict()
                    _logger.info(response_data)

                    tracking_no = []
                    if response_data.get('Envelope').get('Body'):
                        tracking_list = (response_data.get('Envelope').get('Body') and
                                         response_data.get('Envelope').get('Body').get('ImportShipmentResponse') and
                                         response_data.get('Envelope').get('Body').get('ImportShipmentResponse').get(
                                             'ImportShipmentResult') and
                                         response_data.get('Envelope').get('Body').get('ImportShipmentResponse').get(
                                             'ImportShipmentResult').get('ColloRow'))
                        if isinstance(tracking_list, dict):
                            tracking_list = [tracking_list]
                        if not tracking_list:
                            error_msg = response_data.get('Envelope') and \
                                        response_data.get('Envelope').get('Body') and \
                                        response_data.get('Envelope').get('Body').get(
                                            'ImportShipmentResponse') and \
                                        response_data.get('Envelope').get('Body').get(
                                            'ImportShipmentResponse').get(
                                            'errorMessage') or "Something Went Wrong Tracking Number Not Found In Response"
                            raise ValidationError(error_msg)
                        for tracking_res in tracking_list:
                            if not tracking_res.get('ColloCodeList'):
                                error_message = response_data.get('Envelope') and \
                                                response_data.get('Envelope').get('Body') and \
                                                response_data.get('Envelope').get('Body').get(
                                                    'ImportShipmentResponse') and \
                                                response_data.get('Envelope').get('Body').get(
                                                    'ImportShipmentResponse').get(
                                                    'errorMessage')
                                raise ValidationError(error_message)
                            collo_code_row = (tracking_res.get('ColloCodeList') and
                                              tracking_res.get('ColloCodeList').get('ColloCodeRow'))
                            if isinstance(collo_code_row, dict):
                                collo_code_row = [collo_code_row]
                            for collo_code in collo_code_row:
                                if collo_code and collo_code.get('Code') and collo_code.get('NumberTypeID') == "213":
                                    tracking_no.append(collo_code.get('Code'))

                        if not tracking_no:
                            raise ValidationError("Import Shipment Error! %s" % (
                                response_data.get('Envelope').get('Body').get('ImportShipmentResponse').get(
                                    'errorMessage')))
                        label_format_type = self.post_at_label_format_type
                        label_data_key = 'pdfData' if label_format_type == "PDF" else 'zplLabelData'
                        label_extension = 'pdf' if label_format_type == "PDF" else 'zpl'
                        label_data = response_data.get('Envelope').get('Body').get('ImportShipmentResponse').get(
                            label_data_key)
                        cn_23_label_data = response_data.get('Envelope').get('Body').get('ImportShipmentResponse').get('shipmentDocuments')
                        if label_format_type == "PDF":
                            label_data = binascii.a2b_base64(str(label_data))
                        # An empty element (xsi:nil="true") is parsed as a dict, a real value as a string.
                        # errorMessage may be returned together with tracking codes (e.g. SN#10076 missing customs data).
                        api_error_message = response_data.get('Envelope').get('Body').get(
                            'ImportShipmentResponse').get('errorMessage')
                        warning_body = ""
                        if isinstance(api_error_message, str) and api_error_message.strip():
                            _logger.warning("Post AT ImportShipment returned a message for %s: %s",
                                            picking.name, api_error_message)
                            warning_body = Markup("<br/><b>Post AT message:</b> %s") % api_error_message
                        message_body = Markup("Shipment created!<br/> <b>Shipment Tracking Number : </b>%s") % (
                            ', '.join(tracking_no)) + warning_body
                        picking.message_post(body=message_body,
                                             attachments=[('Post_AT_Label_%s.%s' % (pickings.name, label_extension),
                                                           label_data)])
                        if isinstance(cn_23_label_data, str) and cn_23_label_data.strip():
                            cn_23_label_data = binascii.a2b_base64(cn_23_label_data)
                            picking.message_post(body=_("CN23 Label created!"),
                                                 attachments=[('Post_AT_CN23_Label_%s.%s' % (pickings.name, label_extension),
                                                               cn_23_label_data)])
                        shipping_data = {
                            'exact_price': 0.0,
                            'tracking_number': ','.join(tracking_no)}
                        response += [shipping_data]
                        return response
                    else:
                        raise ValidationError(response_data)
                else:
                    raise ValidationError(response_data.text)
            except Exception as e:
                raise ValidationError(e)

    def post_at_get_tracking_link(self, pickings):
        return "https://www.post.at/en/sv/track-and-trace-search"

    def post_at_cancel_shipment(self, picking):
        tracking_numbers = picking.carrier_tracking_ref.split(',')
        shipment_request = etree.Element("Envelope")
        shipment_request.attrib['xmlns'] = 'http://schemas.xmlsoap.org/soap/envelope/'
        body_node = etree.SubElement(shipment_request, "Body")
        cancelshipment_node = etree.SubElement(body_node, "CancelShipments")
        cancelshipment_node.attrib['xmlns'] = "http://post.ondot.at"
        shipment_node = etree.SubElement(cancelshipment_node, "shipments")
        shipment_row_node = etree.SubElement(shipment_node, "CancelShipmentRow")
        etree.SubElement(shipment_row_node, "ClientID").text = str(
            self.company_id and self.company_id.post_at_client_id)
        # All parcels of the shipment must be sent together, Post does not allow a partial cancellation
        collo_code_list_node = etree.SubElement(shipment_row_node, "ColloCodeList")
        for tracking_number in tracking_numbers:
            collo_string = etree.SubElement(collo_code_list_node, "string")
            collo_string.attrib['xmlns'] = "http://schemas.microsoft.com/2003/10/Serialization/Arrays"
            collo_string.text = tracking_number
        etree.SubElement(shipment_row_node, "Number").text = tracking_numbers[0]
        etree.SubElement(shipment_row_node, "OrgUnitGuid").text = str(
            self.company_id and self.company_id.post_at_org_unit_guid)
        etree.SubElement(shipment_row_node, "OrgUnitID").text = str(
            self.company_id and self.company_id.post_at_org_unit_id)
        try:
            headers = {
                'SOAPAction': 'http://post.ondot.at/IShippingService/CancelShipments',
                'Content-Type': 'text/xml; charset="utf-8"'}
            url = self.company_id and self.company_id.post_at_api_url
            _logger.info(etree.tostring(shipment_request))
            response_data = requests.request("POST", url, headers=headers, data=etree.tostring(shipment_request))
            _logger.info(">>>> Response {}".format(response_data))
            if response_data.status_code in [200, 201]:
                api = Response(response_data)
                response_data = api.dict()
                _logger.info(response_data)
                cancel_result = response_data.get('Envelope').get('Body').get('CancelShipmentsResponse').get(
                    'CancelShipmentsResult').get('CancelShipmentResult')
                if cancel_result.get('CancelSuccessful') == 'true':
                    _logger.info("Order Cancel Successfully")
                    return True
                else:
                    raise ValidationError(cancel_result.get('ErrorMessage'))
            else:
                raise ValidationError(response_data.text)
        except Exception as e:
            raise ValidationError(e)
