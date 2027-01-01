import base64
import json

from odoo import _, api, models, fields
from odoo.exceptions import ValidationError


class StockPicking(models.Model):
    _inherit = 'stock.picking'


    correos_package_code = fields.Char(string="Correos Package Code",copy=False,
                                       help="Codes of the packages at Correos, filled when the shipment is sent.")
    correos_shipment_status = fields.Text(string="Correos Shipment Status", copy=False, readonly=True,
                                          help="Last status received with the button Update Correos Status.")
    correos_currency_id = fields.Many2one('res.currency', string="Correos Currency",
                                          compute='_compute_correos_currency_id',
                                          help="Correos accepts amounts in EUR only.")
    correos_enabled_options = fields.Char(related='carrier_id.correos_enabled_options')
    correos_customs_required = fields.Boolean(
        string="Correos Customs Required", compute='_compute_correos_customs_required',
        help="Set when the delivery leaves the European Union, or goes between the Peninsula / Balearic Islands, the "
             "Canary Islands, Ceuta and Melilla. Every product then needs a weight and an HS Code.")
    correos_cod_amount = fields.Monetary(
        string="Correos Cash on Delivery", currency_field='correos_currency_id', copy=False,
        help="Amount in EUR that Correos collects for THIS delivery order, taxes included, at most 2499.99 (2499.00 "
             "for International Economic Package). Leave 0: it is filled when the shipment is sent, from the shipped "
             "quantities. Delivery costs and other charges of the sales order are added to the first delivery only. "
             "An amount entered manually is kept.")
    correos_declared_amount = fields.Monetary(
        string="Correos Declared Value", currency_field='correos_currency_id', copy=False,
        help="Value in EUR of the goods of THIS delivery order, at most 6000. Leave 0: it is filled when the shipment "
             "is sent, from the shipped quantities, taxes included. A value entered manually is kept.")
    correos_insurance_amount = fields.Monetary(
        string="Correos Insurance", currency_field='correos_currency_id', copy=False,
        help="Insured value in EUR of THIS delivery order. The maximum depends on the country. Leave 0: it is filled "
             "when the shipment is sent, from the shipped quantities, taxes included. A value entered manually is "
             "kept.")

    def _compute_correos_currency_id(self):
        self.correos_currency_id = self.env.ref('base.EUR')

    @api.depends('carrier_id', 'partner_id', 'picking_type_id')
    def _compute_correos_customs_required(self):
        eu_countries = self.env.ref('base.europe').country_ids.mapped('code')
        islands = {'35': 'canary', '38': 'canary', '51': 'ceuta', '52': 'melilla'}
        for picking in self:
            picking.correos_customs_required = False
            if picking.carrier_id.delivery_type != 'correos_provider':
                continue
            zones = [islands.get((partner.zip or '').strip()[:2], 'ES') if partner.country_id.code == 'ES'
                     else partner.country_id.code
                     for partner in (picking.picking_type_id.warehouse_id.partner_id,
                                     picking.carrier_id._correos_get_recipient(picking))]
            picking.correos_customs_required = (all(zones) and zones[0] != zones[1]
                                                and not all(zone in eu_countries for zone in zones))

    def _correos_get_package_codes(self):
        self.ensure_one()
        return [code.strip() for code in (self.correos_package_code or '').split(',') if code.strip()]

    def action_correos_update_status(self):
        """ Save the last event of every package """
        language = 'ES' if (self.env.lang or '').startswith('es') else 'EN'
        for picking in self:
            carrier = picking.carrier_id
            company = carrier.company_id or picking.company_id
            header = carrier._correos_get_header(company)
            statuses = []
            for code in picking._correos_get_package_codes():
                response_status, response_data = carrier.correos_provider_create_shipment(
                    "GET", f"{company._correos_get_api_url()}/support/trackpub/api/v2/search/{code}", None, header,
                    params={'languageCode': language})
                if not response_status:
                    raise ValidationError(_("Correos tracking of %(code)s: %(error)s", code=code, error=response_data))
                if isinstance(response_data, list):
                    response_data = response_data[0] if response_data else {}
                if response_data.get('events'):
                    # Dates are sent as 25/03/2022 and 12:09:16
                    event = max(response_data['events'], key=lambda e: (
                        (e.get('eventDate') or '').split('/')[::-1], e.get('eventHours') or ''))
                    status = " - ".join(filter(None, [
                        "%s %s" % (event.get('eventDate') or '', event.get('eventHours') or ''),
                        event.get('summaryText') or event.get('eventDes'), event.get('unit')]))
                else:
                    status = (", ".join(error.get('desError') or '' for error in response_data.get('error') or [])
                              or _("No tracking information yet."))
                statuses.append("%s: %s" % (code, status))
            picking.correos_shipment_status = "\n".join(statuses)
        return True

    def action_correos_get_label(self):
        for picking in self:
            if not picking.correos_package_code:
                raise ValidationError(_("%s has no Correos Package Code. Send the shipment first.", picking.name))
            picking.carrier_id.generate_correos_shipment_label(picking.carrier_tracking_ref, picking)
        return True

    def action_correos_get_proof_of_delivery(self):
        """ Attach the signature (JPG) and, if it was contracted, the electronic proof of delivery (PDF) """
        for picking in self:
            carrier = picking.carrier_id
            company = carrier.company_id or picking.company_id
            header = carrier._correos_get_header(company)
            documents = [('pod', 'jpg')] + ([('pee', 'pdf')] if carrier.correos_signature_confirmation else [])
            attachments, errors = [], []
            for code in picking._correos_get_package_codes():
                for document, extension in documents:
                    response_status, response_data = carrier.correos_provider_create_shipment(
                        "GET", f"{company._correos_get_api_url()}/digital-services/expclidocs/api/v1/{document}/{code}",
                        None, header, params={'format': extension})
                    if not response_status:
                        errors.append("%s (%s): %s" % (code, document.upper(), response_data))
                        continue
                    for number, file in enumerate(response_data.get('documents') or [response_data], start=1):
                        if file.get('content'):
                            attachments.append(("correos_%s_%s_%s.%s" % (document, code, number, extension),
                                                base64.b64decode(file['content'])))
            if not attachments:
                raise ValidationError(_(
                    "Correos has no proof of delivery yet, or your account has no access to it. The parcel must be "
                    "delivered, and the Token Scopes on the company must contain ECD.\n%s", "\n".join(errors)))
            picking.message_post(body=_("Correos proof of delivery attached."), attachments=attachments)
        return True

    def action_correos_print_customs_document(self):
        """ Buttons Print DCAF (5) and Print DDP (6): the type comes from the context of the button """
        document_type = self.env.context.get('correos_document_type', 5)
        name = 'DDP' if document_type == 6 else 'DCAF'
        for picking in self:
            carrier = picking.carrier_id
            company = carrier.company_id or picking.company_id
            recipient = carrier._correos_get_recipient(picking)
            if not company.correos_signatory_name or not company.correos_signatory_dni:
                raise ValidationError(_("Enter the Signatory Name and the Signatory DNI/NIE on the company %s, tab "
                                        "'Correos Configuration'.", company.name))
            if recipient.country_id.code == 'ES':
                destination_code, destination_name = recipient.zip, recipient.state_id.name
                if not destination_name:
                    raise ValidationError(_("Enter the state (province) on the contact %s: Correos prints it on the "
                                            "document.", recipient.display_name))
            else:
                destination_code = recipient.country_id._correos_get_country_code()
                destination_name = recipient.country_id.name
            request_data = {
                "application": "P3",
                "documentationType": document_type,
                "documentData": {
                    "shipmentsNumber": str(len(picking._correos_get_package_codes()) or 1),
                    "destinationCode": destination_code or '',
                    "destinationName": destination_name,
                    "signatoryName": company.correos_signatory_name,
                    "addresseeName": recipient.name or recipient.parent_id.name or '',
                    "signatoryDNI": company.correos_signatory_dni,
                    "clientNumber": company.correos_client_number or '',
                    "signaturePlace": picking.picking_type_id.warehouse_id.partner_id.city or '',
                    "contractNumber": company.correos_contract_number or '',
                }
            }
            response_status, response_data = carrier.correos_provider_create_shipment(
                "POST", f"{company._correos_get_api_url()}/support/labels/api/v1/documents/print",
                json.dumps(request_data), carrier._correos_get_header(company))
            if not response_status or not response_data.get('pdf'):
                raise ValidationError(_("Correos did not create the document %(name)s: %(error)s", name=name, error=(
                    response_data.get('error') or _("empty answer") if response_status else response_data)))
            picking.message_post(
                body=_("Correos document %s attached.", name),
                attachments=[("correos_%s_%s.pdf" % (name.lower(), picking.carrier_tracking_ref),
                              base64.b64decode(response_data['pdf']))])
        return True
