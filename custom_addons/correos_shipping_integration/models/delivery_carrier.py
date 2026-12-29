import logging
import requests
import json
import re
import base64
from odoo import models, fields, api,_
from odoo.exceptions import ValidationError
from markupsafe import Markup

_logger = logging.getLogger("Correos")


class DeliveryCarrier(models.Model):
    _inherit = 'delivery.carrier'

    delivery_type = fields.Selection(selection_add=[("correos_provider", "Correos")],
                                     ondelete={'correos_provider': 'set default'})
    correos_provider_package_id = fields.Many2one('stock.package.type', string="Package Info", help="Default Package")
    correos_label_type = fields.Selection([('2', 'PDF'), ('3', 'ZPL')], string="Label Type")

    corres_product_code_delivery_mode = fields.Selection([
        ('PADXA|DOUAOF', 'PADXA - DOUAOF (Paq Premium Home Delivery)'),
        # ('PADXA|OFUAOF', 'PADXA - OFUAOF (Paq Premium Office Delivery)'),
        # ('PADXA|CIUAOF', 'PADXA - CIUAOF (Paq Premium Citypaq)'),
        ('PAFXB|DOUAOF', 'PAFXB - DOUAOF (Paq Standard Home Delivery)'),
        # ('PAFXB|OFUAOF', 'PAFXB - OFUAOF (Paq Standard Office Delivery)'),
        # ('PAFXB|CIUAOF', 'PAFXB - CIUAOF (Paq Standard Citypaq)'),
        ('PAFXB|URUAOF', 'PAFXB - URUAOF (Paq Standard Large Volume - Ikea)'),
        # ('PAFXB|ORUAOF', 'PAFXB - ORUAOF (Paq Standard Reference Office Delivery)'),
        ('PAAXH|DOUAOF', 'PAAXH - DOUAOF (Paq Premium International)'),
        ('PAAXI|DOUAOF', 'PAAXI - DOUAOF (Paq Standard International)'),
        ('PAGXJ|BUUAOF', 'PAGXJ - BUUAOF (Paq Light International)'),
        ('PAAXK|DOUAOF', 'PAAXK - DOUAOF (International Economic Package)'),
        ('PAGXC|BUUAOF', 'PAGXC - BUUAOF (Paq Light)'),
        # ('PAAZE|DOURUA', 'PAAZE - DOURUA (Paq Return)'),
        # ('PAAZW|DOURUA', 'PAAZW - DOURUA (Paq Return International)'),
        ('LOHXM|PCUAOF', 'LOHXM - PCUAOF (Pallet)'),
        ('LOJXO|PCUAOF', 'LOJXO - PCUAOF (Correos XL)'),
        ('LOJXO|DSUAOF', 'LOJXO - DSUAOF (Correos XL)'),
        ('LOJXO|DCUAOF', 'LOJXO - DCUAOF (Correos XL)'),
        ('LOJXO|CAUAOF', 'LOJXO - CAUAOF (Correos XL)'),
        # ('LOJXP|DOURUA', 'LOJXP - DOURUA (Correos XL Return)'),
        # ('PAAZF|DOUAOF', 'PAAZF - DOUAOF (Paq Today)'),#need to check deeply
        # ('PAAZF|OFUAOF', 'PAAZF - OFUAOF (Paq Today Office)'),
        # ('PAAZF|CIUAOF', 'PAAZF - CIUAOF (Paq Today Citypaq)'),
        ('PAAXD|DOUAOF', 'PAAXD - DOUAOF (Paq Azul)'),
        # ('FRAXQ|DOUAOF', 'FRAXQ - DOUAOF (Paq Frío)'), #some tempreture regarding service
        # ('FRAXS|DOUAOF', 'FRAXS - DOUAOF (Paq Farma)'),#some tempreture regarding service
        # ('LOHXN|DOURUA', 'LOHXN - DOURUA (Return Pallet Service)'),
        # ('POAXAC|NTAPEU', 'POAXAC - NTAPEU (Certified Letter EU)'),
        # ('POAXAC|ACUESP', 'POAXAC - ACUESP (Certified Letter Spain)'),
        # ('POAXAC|EXPORT', 'POAXAC - EXPORT (Certified Letter Export)'),
        # ('POAXAD|EXPORT', 'POAXAD - EXPORT (Ordinary Letter)'),
        # ('LQBUTOOF|BUUAOF', 'LQBUTOOF - BUUAOF (Intl Light Distribution - KiloItem)')
    ])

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
                                                   string="Treat as Abandoned",
                                                   help="Return instructions in case of not being able to deliver for international packages.")
    extra_volumetric = fields.Selection([('N','No'),('Y','Yes')],copy=False,string="Extra Volumetric",default="N",help="Indicates if it exceeds in volume")
    household_appliances_type = fields.Selection([('W','White'),('B','Brown')],copy=False,string="Range of househ",default="W",help="Range of household appliances.")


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
        total_weight = sum([(line.product_id.weight * line.product_uom_qty) for line in order.order_line]) or 0.0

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
        for package_id in package_ids:
            height = package_id.package_type_id and package_id.package_type_id.height or 0
            width = package_id.package_type_id and package_id.package_type_id.width or 0
            length = package_id.package_type_id and package_id.package_type_id.packaging_length or 0
            weight = package_id.shipping_weight
            package_name = package_id.name
            package_info = self.correos_provider_retrive_single_package_info(height, width, length, weight,
                                                                             package_name)
            europe_country_list = set(self.env.ref('base.europe').country_ids.mapped('code'))
            if picking.partner_id.country_id.code not in europe_country_list:
                customsData = []
                for stock_quant_package in package_id.quant_ids:
                    product_id = stock_quant_package.product_id
                    # move_line_id = self.env['stock.move.line'].search([('product_id', '=', product_id.id)])
                    find_sale_line_id = picking.sale_id.order_line.filtered(
                        lambda x: x.product_id.id == product_id.id)
                    customsData.append({
                        "quantity": str(stock_quant_package.quantity),
                        "description": str(product_id.name or ''),
                        "netWeight": str(product_id.weight or 0.0),
                        "netValue": str(find_sale_line_id.price_unit if find_sale_line_id else product_id.lst_price),
                        "tariffNumber": str(product_id.hs_code or ''),
                        "countryOrigin": str(product_id.country_of_origin and product_id.country_of_origin.code_alpha3 or picking.picking_type_id.warehouse_id.partner_id.country_id.code_alpha3 or "")
                    })
                package_info.get('packageContents').update({"customsData": customsData})
            package_list.append(package_info)
        if weight_bulk:
            customsData = []
            height = self.correos_provider_package_id and self.correos_provider_package_id.height or 0
            width = self.correos_provider_package_id and self.correos_provider_package_id.width or 0
            length = self.correos_provider_package_id and self.correos_provider_package_id.packaging_length or 0
            weight = weight_bulk
            package_name = picking.name
            package_info = self.correos_provider_retrive_single_package_info(height, width, length, weight,
                                                                             package_name)
            europe_country_list = set(self.env.ref('base.europe').country_ids.mapped('code'))
            if picking.partner_id.country_id.code not in europe_country_list:
                for move_line in picking.move_line_ids:
                    if move_line.product_id and not move_line.result_package_id:
                        product_id = move_line.product_id
                        # move_line_id = self.env['stock.move.line'].search([('product_id', '=', product_id.id)])
                        find_sale_line_id = picking.sale_id.order_line.filtered(
                            lambda x: x.product_id.id == product_id.id)
                        customsData.append({
                                "quantity": str(move_line.quantity),
                                "description": str(product_id.name) or '',
                                "netWeight": str(product_id.weight) or '0.0',
                                "netValue": str(find_sale_line_id.price_unit if find_sale_line_id else product_id.lst_price),
                                "tariffNumber": str(product_id.hs_code or ''),
                                "countryOrigin": str(product_id.country_of_origin and product_id.country_of_origin.code_alpha3 or picking.picking_type_id.warehouse_id.partner_id.country_id.code_alpha3 or "")
                            })
                package_info.get('packageContents').update({"customsData": customsData})
            package_list.append(package_info)
        return package_list

    def correos_provider_create_shipment(self, request_type, api_url, request_data, header):
        _logger.info("Shipment Request API URL:::: %s" % api_url)
        _logger.info("Shipment Request Data:::: %s" % request_data)
        response_data = requests.request(method=request_type, url=api_url, headers=header, data=request_data,
                                         verify=False)
        if response_data.status_code in [200, 201]:
            response_data = response_data.json()
            _logger.info(">>> Response Data {}".format(response_data))
            return True, response_data
        else:
            return False, response_data.text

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
        return {
            "name": address_id.name or '',
            "lastName1": "",
            "lastName2": "",
            "doiType": "",
            "doiNumber": "",
            "company": address_id.parent_id and address_id.parent_id.name or '',
            "contactPerson": "",
            "addressType": "",
            "address": address_id.street or '',
            "number": ''.join(filter(str.isdigit, str(address_id.street2))) or '',
            "portal": "",
            "block": "",
            "staircase": "",
            "floor": "",
            "door": "",
            "addressComplement": "",
            "locality": address_id.city or '',
            "province": "",
            "cp": address_id.zip if not receiver or address_id.country_id.code_alpha3 in ['ESP', 'AND', 'PRT'] else '',
            "zip": address_id.zip,
            "country": address_id.country_id.code_alpha3,
            "contactPhone": self.strip_country_code_dynamic(address_id.phone or '', address_id.country_id),
            "email": address_id.email or '',
            "smsNumber": self.strip_country_code_dynamic(address_id.phone or '', address_id.country_id),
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
        request_data = {
            "application": "P3",
            "documentationType": 0,
            "print": {
                "preregisterInd": 1,
                "labelOrderType": 4,
                "labelFormat": int(self.correos_label_type),
                "labelPrintMode": 2,
                "labelPrintInitialPosition": 1,
                "clientLogo": "",
                "shipments": picking.correos_package_code.split(',')

            }
        }
        header = {
            'client_id': self.company_id.correos_preregister_client_id,
            'client_secret': self.company_id.correos_preregister_client_secret,
            'Content-Type': 'application/json',
            'Authorization': f'Bearer {self.company_id.correos_authorisation_token}',
        }
        api_url = f"{self.company_id.correos_api_url}/support/labels/api/v1/labels/print"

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

                if label_content and label_name:
                    attachment_id = self.env['ir.attachment'].create({
                        'name': label_name,
                        'res_model': 'stock.picking',
                        'res_id': picking.id,
                        'type': 'binary',
                        'datas': base64.b64encode(label_content),  # ✅ Ensure this is base64-encoded
                        'mimetype': 'application/pdf' if label_type == '2' else 'text/plain',
                    })
                    body_msg = Markup(
                        f"Tracking number : {shipment_code} <br/>Correos Label generated successfully and attached: <b>{label_name}</b>.")
                    picking.message_post(
                        body=body_msg, attachment_ids=[attachment_id.id])
                else:
                    raise ValidationError("Label data not found in Correos response.")
            else:
                raise ValidationError(f"Correos API error: {response_data}")
        except Exception as e:
            raise ValidationError(f"Correos label generation failed: {e}")

    def correos_provider_send_shipping(self, picking):
        shipper_address_id = picking.picking_type_id and picking.picking_type_id.warehouse_id and picking.picking_type_id.warehouse_id.partner_id
        recipient_address_id = picking.partner_id
        company_id = self.company_id
        tracking_number = ""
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
        try:
            header = {
                'client_id': company_id.correos_preregister_client_id,
                'client_secret': company_id.correos_preregister_client_secret,
                'Content-Type': 'application/json',
                'Authorization': f'Bearer {company_id.correos_authorisation_token}',
            }
            api_url = f"{company_id.correos_api_url}/admissions/preregister/api/v1/delivery"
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
                        "addressee": self.manage_correos_address(recipient_address_id, True),
                        "sender": self.manage_correos_address(shipper_address_id, False)
                    }
                ]
            }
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
                    label_data = self.generate_correos_shipment_label(shipment.get('shipmentCode') or ','.join(package_codes), picking)
                shipping_data = {'exact_price': 0.0, 'tracking_number': tracking_number}
                shipping_data = [shipping_data]
                return shipping_data
            else:
                raise ValidationError(response_data)
        except Exception as e:
            raise ValidationError(e)

    def correos_provider_cancel_shipment(self, picking):
        try:
            api_url = f'{picking.company_id.correos_api_url}/admissions/preregister/api/v1/delivery/annulment'
            headers = {
                'client_id': picking.company_id.correos_preregister_client_id,
                'client_secret': picking.company_id.correos_preregister_client_secret,
                'Content-Type': 'application/json',
                'Authorization': f'Bearer {picking.company_id.correos_authorisation_token}',
            }
            for package_code in picking.correos_package_code.split(','):
                package_code = package_code.strip()
                if not package_code:
                    continue
                payload = {
                    "errorCodeLanguage": "eng",
                    "packageCode": package_code
                }

                request_type = "POST"
                response_status, response_data = self.correos_provider_create_shipment(
                    request_type, api_url, json.dumps(payload), headers
                )

                if response_status:
                    if not response_data.get('errors'):
                        _logger.info("Package %s cancelled successfully", package_code)
                        picking.message_post(body=f"Package {package_code} cancelled successfully.")
                    else:
                        picking.message_post(body=json.dumps(response_data))
                else:
                    picking.message_post(body=json.dumps(response_data))
        except Exception as e:
            _logger.error("Error during Correos shipment cancellation: %s", str(e))
            raise ValidationError(_("Correos shipment cancellation failed:\n%s") % str(e))

    def correos_provider_get_tracking_link(self, picking):
        return "https://www.correos.es/es/en/tools/tracker/items/details?tracking-number={}".format(
            picking.carrier_tracking_ref)
