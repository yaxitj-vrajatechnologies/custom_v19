import base64
import logging
import re
from collections import OrderedDict, defaultdict
from datetime import timedelta

from markupsafe import Markup

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError

from .packeta_api import PacketaClient, PacketaError, PACKETA_REST_URL, PACKETA_TRACKING_URL

_logger = logging.getLogger(__name__)

PACKETA_LABEL_FORMATS = [
    ('A6 on A6', 'A6 on A6 (105x148 mm, label printer)'),
    ('A6 on A4', 'A6 on A4 (4 labels per A4 page)'),
    ('A7 on A7', 'A7 on A7 (105x74 mm, label printer)'),
    ('A7 on A4', 'A7 on A4 (8 labels per A4 page)'),
    ('105x35mm on A4', '105x35 mm on A4 (16 labels per A4 page)'),
    ('A8 on A8', 'A8 on A8 (50x74 mm, label printer)'),
]
# Adult content (age check) is only possible at Packeta's own pickup points in these countries.
PACKETA_ADULT_CONTENT_COUNTRIES = ('CZ', 'SK', 'HU', 'RO')
PACKETA_DELIVER_ON_MAX_DAYS = 14


class DeliveryCarrier(models.Model):
    _inherit = 'delivery.carrier'

    delivery_type = fields.Selection(selection_add=[("packeta", "Packeta")],
                                     ondelete={'packeta': 'set default'})

    packeta_delivery_mode = fields.Selection([
        ('pudo', 'Packeta Pickup Point / Z-BOX'),
        ('carrier_pudo', 'External Carrier Pickup Point'),
        ('home', 'Home Delivery'),
    ], string="Packeta Delivery Mode", default='pudo',
        help="Packeta Pickup Point / Z-BOX: the packet goes to a Packeta pickup point or Z-BOX chosen by the "
             "customer.\n"
             "External Carrier Pickup Point: the packet goes to a pickup point of an external carrier "
             "(e.g. a parcel locker network abroad).\n"
             "Home Delivery: the packet is delivered to the customer's address by Packeta Home or an "
             "external carrier.")
    packeta_carrier_ids = fields.Many2many(
        'packeta.carrier', 'packeta_delivery_carrier_rel', 'delivery_carrier_id', 'packeta_carrier_id',
        string="Packeta Carriers",
        help="Carrier used per destination country (one per country). Home Delivery: home delivery carriers. "
             "External Carrier Pickup Point: carriers that have pickup points. The list comes from "
             "Company > Packeta Configuration > Sync Carriers.")
    packeta_sender_id = fields.Char(
        string="Sender Indication (override)",
        help="Overrides the sender indication of the company for this delivery method.")
    packeta_label_type = fields.Selection([('pdf', 'PDF'), ('zpl', 'ZPL (thermal printer)')],
                                          string="Label Type", default='pdf')
    packeta_label_format = fields.Selection(PACKETA_LABEL_FORMATS, string="Label Format", default='A6 on A6',
                                            help="Format of the PDF label. Carrier labels exist only in A6.")
    packeta_label_offset = fields.Integer(
        string="Label Offset", default=0,
        help="Skip this many label positions on the first page (only for the 'on A4' formats).")
    packeta_zpl_dpi = fields.Selection([('203', '203 DPI'), ('300', '300 DPI')], string="ZPL Resolution",
                                       default='203', help="Resolution of the thermal printer.")
    packeta_use_courier_label = fields.Boolean(
        string="Use Carrier Label",
        help="Home delivery / external carrier pickup points: print the external carrier's own label when the "
             "carrier allows it (Packeta recommends it). Falls back to the Packeta label when it is not "
             "available; Packeta then relabels the packet free of charge.")
    packeta_adult_content = fields.Boolean(
        string="Adult Content",
        help="Packeta checks the recipient's ID (18+) on handover. Only possible at Packeta pickup points in "
             "Czech Republic, Slovakia, Hungary and Romania.")
    packeta_fixed_price = fields.Float(
        string="Shipping Price", help="Packeta has no price API, this fixed price is used as the shipping rate. "
                                      "'Free if order amount is above' and margins of the delivery method still apply.")
    packeta_package_id = fields.Many2one('stock.package.type', string="Default Package",
                                         help="Dimensions used for products that are not in a package.")
    packeta_pickup_max_results = fields.Integer(string="Max Pickup Points", default=10,
                                                help="Number of nearest pickup points proposed on the website and "
                                                     "on the delivery order.")
    packeta_carrier_service = fields.Char(
        string="Carrier Services",
        help="Optional services of the external carrier, comma separated, e.g. 'signature' (FR Colissimo, "
             "FR Colis Prive), 'additionalInsurance' (FR Colissimo), 'open' or 'test' (BG Speedy).")
    packeta_customs_ead = fields.Selection([
        ('carrier', 'Carrier (customs clearance by the partner carrier)'),
        ('create', 'Packeta (Packeta creates the export declaration)'),
        ('own', 'Own (own export declaration / EAD)'),
    ], string="Customs Declaration", default='carrier',
        help="Default customs procedure for carriers that require a customs declaration (outside the EU). "
             "Packeta and Own need the invoice; Own also needs the MRN and the EAD document.")
    packeta_return_send_email = fields.Boolean(
        string="Email Return Instructions",
        help="Packeta emails the return instructions (consign password) to the customer when a return is created.")
    packeta_use_locations = fields.Boolean(compute='_compute_packeta_use_locations',
                                           help="The customer selects a pickup point (website / sales order).")

    @api.depends('delivery_type', 'packeta_delivery_mode')
    def _compute_packeta_use_locations(self):
        for carrier in self:
            carrier.packeta_use_locations = carrier.delivery_type == 'packeta' and \
                carrier.packeta_delivery_mode in ('pudo', 'carrier_pudo')

    def _compute_can_generate_return(self):
        super()._compute_can_generate_return()
        for carrier in self.filtered(lambda c: c.delivery_type == 'packeta'):
            carrier.can_generate_return = True

    @api.constrains('delivery_type', 'packeta_delivery_mode', 'packeta_carrier_ids')
    def _check_packeta_carriers(self):
        for carrier in self.filtered(lambda c: c.delivery_type == 'packeta'):
            if carrier.packeta_delivery_mode == 'pudo' and carrier.packeta_carrier_ids:
                raise ValidationError(_("Packeta carriers are not used for 'Packeta Pickup Point / Z-BOX', "
                                        "remove them from '%s'.", carrier.name))
            wrong = carrier.packeta_carrier_ids.filtered(
                lambda c: c.pickup_points != (carrier.packeta_delivery_mode == 'carrier_pudo'))
            if wrong:
                raise ValidationError(_("These Packeta carriers do not match the delivery mode of '%(method)s': "
                                        "%(carriers)s", method=carrier.name,
                                        carriers=", ".join(wrong.mapped('display_name'))))
            countries = carrier.packeta_carrier_ids.mapped('country_id')
            if len(countries) != len(carrier.packeta_carrier_ids):
                raise ValidationError(_("Delivery method '%s' can use only one Packeta carrier per country.",
                                        carrier.name))

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    def _packeta_company(self, company=None):
        self.ensure_one()
        return (company or self.company_id or self.env.company).sudo()

    def _packeta_get_client(self, company=None):
        self.ensure_one()
        company = self._packeta_company(company)
        if not company.use_packeta_shipping_provider:
            raise UserError(_("Packeta is not enabled on company %s (Company > Packeta Configuration).",
                              company.name))
        if not company.packeta_api_password:
            raise UserError(_("The Packeta API password is missing on company %s.", company.name))
        return PacketaClient(company.packeta_api_password, company.packeta_api_url or PACKETA_REST_URL,
                             log_callback=self.log_xml)

    def _packeta_get_sender(self, company=None):
        self.ensure_one()
        return (self.packeta_sender_id or self._packeta_company(company).packeta_sender_label or "").strip()

    def _packeta_get_carrier(self, country):
        """Packeta carrier (addressId) of the destination country (home delivery / carrier pickup point)."""
        self.ensure_one()
        packeta_carrier = self.packeta_carrier_ids.filtered(lambda c: c.country_id == country)[:1]
        if not packeta_carrier:
            raise UserError(_("Delivery method '%(method)s' has no Packeta carrier for %(country)s. "
                              "Add one in 'Packeta Carriers'.",
                              method=self.name, country=country.name or _("(no country)")))
        return packeta_carrier

    def _packeta_destination_carrier(self, picking):
        """Packeta carrier of the delivery order (empty for 'Packeta Pickup Point / Z-BOX')."""
        self.ensure_one()
        if self.packeta_delivery_mode == 'home':
            return self._packeta_get_carrier(self._packeta_recipient(picking)[1].country_id)
        if self.packeta_delivery_mode == 'carrier_pudo':
            return self._packeta_get_carrier(picking.packeta_pickup_point_id.country_id)
        return self.env['packeta.carrier']

    @staticmethod
    def _packeta_clean(value, length):
        """Keep letters, digits and the punctuation Packeta accepts, cut to the max length."""
        value = re.sub(r"[^\w ,.'\-&()]", "", value or "").replace("_", "").strip()
        return value[:length]

    def _packeta_split_name(self, name):
        full = self._packeta_clean(name, 64)
        parts = full.split()
        if len(parts) > 1:
            return self._packeta_clean(" ".join(parts[:-1]), 32), self._packeta_clean(parts[-1], 32)
        return self._packeta_clean(full, 32), self._packeta_clean(full, 32)

    @staticmethod
    def _packeta_recipient(picking):
        """The person the packet is for. With a pickup point chosen on the website, Odoo replaces the
        delivery address by a 'pickup location' contact named after the point: use its parent then."""
        partner = picking.partner_id
        if partner.is_pickup_location and partner.parent_id:
            return partner.parent_id, partner
        return partner, partner

    @staticmethod
    def _packeta_format_phone(partner):
        phone = ""
        if 'mobile' in partner._fields and partner.mobile:
            phone = partner.mobile
        elif partner.phone:
            phone = partner.phone
        phone = re.sub(r"[^\d+]", "", phone or "")
        if not phone:
            return ""
        if phone.startswith("00"):
            phone = "+" + phone[2:]
        if not phone.startswith("+") and partner.country_id.phone_code:
            phone = "+%s%s" % (partner.country_id.phone_code, phone.lstrip("0"))
        return phone

    @staticmethod
    def _packeta_split_street(street):
        """'Ceskomoravska 2408/1a' -> ('Ceskomoravska', '2408/1a'); '12 Main St' -> ('Main St', '12')."""
        street = (street or "").strip()
        match = re.search(r"\s+(\d[\w]*(?:\s?[/\-]\s?\d[\w]*)?)\s*$", street)
        if match:
            return street[:match.start()].strip(" ,"), match.group(1).replace(" ", "")
        match = re.match(r"^(\d[\w]*(?:\s?[/\-]\s?\d[\w]*)?)\s+(.+)$", street)
        if match:
            return match.group(2).strip(" ,"), match.group(1).replace(" ", "")
        return street, ""

    @staticmethod
    def _packeta_money(amount):
        return "%.2f" % (amount or 0.0)

    @staticmethod
    def _packeta_round_cod(amount, currency):
        """CZK: whole number, HUF: multiple of 5 (Packeta rules)."""
        if currency == 'CZK':
            return float(round(amount))
        if currency == 'HUF':
            return float(round(amount / 5.0) * 5)
        return round(amount, 2)

    def _packeta_weight_kg(self, weight):
        """Odoo weights are in the product weight unit (kg, or lb when configured); Packeta wants kg."""
        weight_uom = self.env['product.template']._get_weight_uom_id_from_ir_config_parameter()
        kg = self.env.ref('uom.product_uom_kgm')
        return weight_uom._compute_quantity(weight or 0.0, kg, round=False) if weight_uom != kg else (weight or 0.0)

    # ------------------------------------------------------------------ #
    # Rate
    # ------------------------------------------------------------------ #
    def packeta_rate_shipment(self, order):
        """Packeta has no rate API: the fixed price of the delivery method is returned.
        (free_over / margin of the standard delivery method are applied by Odoo afterwards.)"""
        self.ensure_one()
        country = order.partner_shipping_id.country_id
        if not country:
            return {'success': False, 'price': 0.0, 'warning_message': False,
                    'error_message': _("The delivery address of the order has no country.")}
        if self.packeta_delivery_mode in ('home', 'carrier_pudo'):
            try:
                packeta_carrier = self._packeta_get_carrier(country)
            except UserError as error:
                return {'success': False, 'price': 0.0, 'warning_message': False, 'error_message': error.args[0]}
            weight = self._packeta_weight_kg(order._get_estimated_weight())
            if packeta_carrier.max_weight and weight > packeta_carrier.max_weight:
                return {'success': False, 'price': 0.0, 'warning_message': False,
                        'error_message': _("The order weighs %(weight).2f kg, %(carrier)s accepts maximum "
                                           "%(max).2f kg per packet.", weight=weight,
                                           carrier=packeta_carrier.name, max=packeta_carrier.max_weight)}
        return {'success': True, 'price': self.packeta_fixed_price,
                'error_message': False, 'warning_message': False}

    # ------------------------------------------------------------------ #
    # Pickup point selection (website checkout and sales order, Odoo location selector)
    # ------------------------------------------------------------------ #
    def _packeta_point_domain(self, country):
        """Pickup points the delivery method can deliver to in `country`."""
        self.ensure_one()
        if self.packeta_delivery_mode == 'carrier_pudo':
            return [('point_type', '=', 'carrier'), ('packeta_carrier_id', '=', self._packeta_get_carrier(country).id)]
        return [('point_type', 'in', ('branch', 'zbox'))]

    def _packeta_nearest_points(self, country, zip_code=None, city=None, company=None):
        """Nearest points of the delivery method. Packeta pickup points / Z-BOXes of a country are
        downloaded automatically the first time that country is needed."""
        self.ensure_one()
        if self.packeta_delivery_mode == 'pudo':
            self.env['packeta.pickup.point']._packeta_ensure_country_points(self._packeta_company(company), country)
        return self.env['packeta.pickup.point'].sudo()._packeta_find_nearest(
            self._packeta_point_domain(country), country, zip_code=zip_code, city=city,
            limit=max(1, self.packeta_pickup_max_results))

    def _packeta_get_close_locations(self, partner_address, **kwargs):
        """Called by sale.order._get_pickup_locations() for the website and the backend location selector."""
        self.ensure_one()
        country = partner_address.country_id
        if not country:
            raise UserError(_("Please enter the country of the delivery address."))
        points = self._packeta_nearest_points(country, zip_code=partner_address.zip, city=partner_address.city)
        return [point._packeta_location_data() for point in points]

    # ------------------------------------------------------------------ #
    # Parcels and validation
    # ------------------------------------------------------------------ #
    def _packeta_size_in_mm(self, package_type):
        """Dimensions of a package type as {'length','width','height'} in millimetres, or None."""
        if not package_type:
            return None
        length, width, height = package_type.packaging_length, package_type.width, package_type.height
        if not (length and width and height):
            return None
        unit = (package_type.length_uom_name or 'mm').lower()
        factor = {'mm': 1.0, 'cm': 10.0, 'm': 1000.0, 'in': 25.4, 'inch': 25.4, 'ft': 304.8}.get(unit, 1.0)
        return OrderedDict([('length', int(round(length * factor))),
                            ('width', int(round(width * factor))),
                            ('height', int(round(height * factor)))])

    def _packeta_get_parcels(self, picking):
        """One parcel per (outermost) package + one for the products that are not in a package."""
        self.ensure_one()
        parcels = []
        for package in picking.move_line_ids.result_package_id.outermost_package_id:
            weight = package.shipping_weight or package.with_context(picking_id=picking.id).weight
            if not weight:
                raise UserError(_("Please enter the shipping weight of package %s.", package.name))
            parcels.append({
                'name': package.name,
                'weight': self._packeta_weight_kg(weight),
                'size': self._packeta_size_in_mm(package.package_type_id),
                'move_lines': picking.move_line_ids.filtered(
                    lambda ml: ml.result_package_id.outermost_package_id == package),
            })
        if picking.weight_bulk:
            parcels.append({
                'name': picking.name,
                'weight': self._packeta_weight_kg(picking.weight_bulk),
                'size': self._packeta_size_in_mm(self.packeta_package_id),
                'move_lines': picking.move_line_ids.filtered(lambda ml: not ml.result_package_id),
            })
        return parcels

    def _packeta_check_picking(self, picking, parcels):
        self.ensure_one()
        recipient, address = self._packeta_recipient(picking)
        if not address:
            raise UserError(_("The delivery order has no delivery address."))
        if not parcels:
            raise UserError(_("There is nothing to ship: put the products in a package or set the product weight."))
        if not self._packeta_split_name(recipient.name)[0]:
            raise UserError(_("The recipient needs a name."))
        email, phone = address.email or recipient.email, \
            self._packeta_format_phone(address) or self._packeta_format_phone(recipient)
        if not email and not phone:
            raise UserError(_("Packeta needs an email address or a phone number on the customer %s.", recipient.name))
        if not self._packeta_get_sender(picking.company_id):
            raise UserError(_("Please set the Packeta sender indication on the company or on the delivery method."))
        packeta_carrier = self.env['packeta.carrier']
        point = picking.packeta_pickup_point_id
        if self.packeta_delivery_mode == 'home':
            packeta_carrier = self._packeta_get_carrier(address.country_id)
            missing = [label for label, value in (
                (_("country"), address.country_id), (_("city"), address.city),
                (_("zip"), address.zip), (_("street"), address.street)) if not value]
            if missing:
                raise UserError(_("Missing the values of the customer address.\nMissing field(s): %s",
                                  ", ".join(missing)))
            if packeta_carrier.separate_house_number and not self._packeta_split_street(address.street)[1]:
                raise UserError(_("%(carrier)s needs a house number. Please add it to the street of "
                                  "%(partner)s (e.g. 'Main Street 12').",
                                  carrier=packeta_carrier.name, partner=address.name))
        else:
            if not point:
                raise UserError(_("Please select the Packeta pickup point on the delivery order (tab 'Packeta')."))
            if not point.active:
                raise UserError(_("The pickup point %s no longer accepts packets, please select another one.",
                                  point.display_name))
            if self.packeta_delivery_mode == 'pudo' and point.point_type not in ('branch', 'zbox'):
                raise UserError(_("Please select a Packeta pickup point or Z-BOX (not a carrier pickup point)."))
            if self.packeta_delivery_mode == 'carrier_pudo':
                packeta_carrier = self._packeta_get_carrier(point.country_id)
                if point.point_type != 'carrier' or point.packeta_carrier_id != packeta_carrier:
                    raise UserError(_("Please select a pickup point of %s.", packeta_carrier.name))
        if packeta_carrier:
            if packeta_carrier.requires_email and not email:
                raise UserError(_("%(carrier)s needs the email address of %(partner)s.",
                                  carrier=packeta_carrier.name, partner=recipient.name))
            if packeta_carrier.requires_phone and not phone:
                raise UserError(_("%(carrier)s needs the phone number of %(partner)s.",
                                  carrier=packeta_carrier.name, partner=recipient.name))
            if packeta_carrier.requires_size and any(not parcel['size'] for parcel in parcels):
                raise UserError(_("%s needs the packet dimensions: use a package type with length, width and "
                                  "height, and set the Default Package of the delivery method.",
                                  packeta_carrier.name))
        max_weight = packeta_carrier.max_weight or point.max_weight
        for parcel in parcels:
            if max_weight and parcel['weight'] > max_weight:
                raise UserError(_("%(parcel)s weighs %(weight).2f kg, the maximum is %(max).2f kg per packet.",
                                  parcel=parcel['name'], weight=parcel['weight'], max=max_weight))
        if picking.packeta_value <= 0:
            raise UserError(_("The declared value must be greater than 0. Set it in tab 'Packeta'."))
        if picking.packeta_cod_amount < 0:
            raise UserError(_("The cash on delivery amount cannot be negative."))
        if picking.packeta_cod_amount:
            if packeta_carrier.disallows_cod:
                raise UserError(_("%s does not accept cash on delivery.", packeta_carrier.name))
            if point and not point.cod_allowed:
                raise UserError(_("The pickup point %s does not accept cash on delivery.", point.display_name))
        if picking.packeta_adult_content and not (
                self.packeta_delivery_mode == 'pudo' and point.point_type == 'branch'
                and point.country_id.code in PACKETA_ADULT_CONTENT_COUNTRIES):
            raise UserError(_("Adult content (age check) is only possible at Packeta pickup points (not Z-BOXes) "
                              "in Czech Republic, Slovakia, Hungary and Romania."))
        if picking.packeta_deliver_on:
            today = fields.Date.context_today(picking)
            if not today <= picking.packeta_deliver_on <= today + timedelta(days=PACKETA_DELIVER_ON_MAX_DAYS):
                raise UserError(_("'Deliver On' must be within the next %s days.", PACKETA_DELIVER_ON_MAX_DAYS))
        if packeta_carrier.customs_declarations:
            self._packeta_check_customs(picking, parcels)
        return True

    # ------------------------------------------------------------------ #
    # Customs declaration (home delivery outside the EU)
    # ------------------------------------------------------------------ #
    @staticmethod
    def _packeta_customs_invoice(picking):
        return picking.packeta_customs_invoice_id or picking.sale_id.invoice_ids.filtered(
            lambda inv: inv.state == 'posted' and inv.move_type == 'out_invoice').sorted('id')[-1:]

    def _packeta_check_customs(self, picking, parcels):
        ead = picking.packeta_customs_ead or self.packeta_customs_ead
        if ead in ('own', 'create') and not self._packeta_customs_invoice(picking):
            raise UserError(_("The customs declaration needs a posted customer invoice: post the invoice of the "
                              "sales order or select it in tab 'Packeta'."))
        if ead == 'own' and not (picking.packeta_customs_mrn and picking.packeta_customs_ead_file):
            raise UserError(_("Customs declaration 'Own': enter the MRN and upload the EAD document in tab 'Packeta'."))
        products = picking.move_line_ids.product_id
        missing = products.filtered(lambda p: not p.hs_code)
        if missing:
            raise UserError(_("The customs declaration needs the HS code of: %s",
                              ", ".join(missing.mapped('display_name'))))
        if any(not ml.quantity for parcel in parcels for ml in parcel['move_lines']):
            raise UserError(_("All the products of the customs declaration need a quantity."))
        return True

    def _packeta_customs_files(self, picking, client):
        """Upload the invoice / EAD with createStorageFile (needed once per delivery order)."""
        ead = picking.packeta_customs_ead or self.packeta_customs_ead
        files = {}
        if ead in ('own', 'create'):
            invoice = self._packeta_customs_invoice(picking)
            if invoice.invoice_pdf_report_id:
                content = invoice.invoice_pdf_report_id.raw
            else:
                content = self.env['ir.actions.report'].sudo()._render_qweb_pdf(
                    'account.account_invoices', invoice.ids)[0]
            files['invoiceFile'] = client.create_storage_file(
                content, "%s.pdf" % re.sub(r"[^\w\-]", "_", invoice.name or "invoice"))
        if ead == 'own':
            files['eadFile'] = client.create_storage_file(
                base64.b64decode(picking.packeta_customs_ead_file),
                picking.packeta_customs_ead_filename or "EAD-%s.pdf" % re.sub(r"[^\w\-]", "_", picking.name))
        return files

    def _packeta_customs_attributes(self, picking, parcel, files):
        ead = picking.packeta_customs_ead or self.packeta_customs_ead
        delivery_cost = sum(picking.sale_id.order_line.filtered('is_delivery').mapped('price_total'))
        attributes = [{'key': 'ead', 'value': ead},
                      {'key': 'deliveryCost', 'value': self._packeta_money(delivery_cost)}]
        invoice = self._packeta_customs_invoice(picking)
        if invoice:
            attributes += [{'key': 'invoiceNumber', 'value': invoice.name},
                           {'key': 'invoiceIssueDate', 'value': fields.Date.to_string(invoice.invoice_date)}]
        if files.get('invoiceFile'):
            attributes.append({'key': 'invoiceFile', 'value': files['invoiceFile']})
        if ead == 'own':
            attributes += [{'key': 'mrn', 'value': picking.packeta_customs_mrn},
                           {'key': 'eadFile', 'value': files.get('eadFile')}]

        lines = defaultdict(lambda: {'qty': 0.0, 'value': 0.0})
        for ml in parcel['move_lines']:
            product = ml.product_id
            qty = ml.product_uom_id._compute_quantity(ml.quantity, product.uom_id)
            sale_line = ml.move_id.sale_line_id
            if sale_line and sale_line.product_uom_qty:
                sale_qty = ml.product_uom_id._compute_quantity(ml.quantity, sale_line.product_uom_id)
                value = sale_line.price_total / sale_line.product_uom_qty * sale_qty
            else:
                value = product.lst_price * qty
            lines[product]['qty'] += qty
            lines[product]['value'] += value
        warehouse_country = picking.picking_type_id.warehouse_id.partner_id.country_id
        items = []
        lang = self._packeta_recipient(picking)[0].lang
        for product, data in lines.items():
            item = [
                {'key': 'customsCode', 'value': product.hs_code},
                {'key': 'countryOfOrigin', 'value': (product.country_of_origin or warehouse_country).code or ''},
                {'key': 'productName', 'value': product.with_context(lang=lang).name if lang else product.name},
                {'key': 'productNameEn', 'value': product.with_context(lang='en_US').name},
                {'key': 'value', 'value': self._packeta_money(data['value'])},
                {'key': 'unitsCount', 'value': str(max(1, int(round(data['qty']))))},
                {'key': 'weight', 'value': "%.3f" % self._packeta_weight_kg(product.weight * data['qty'])},
            ]
            if product.barcode and product.barcode.isdigit() and 8 <= len(product.barcode) <= 14:
                item.append({'key': 'ean', 'value': product.barcode})
            items.append({'attributes': {'attribute': item}})
        return {'attribute': attributes}, {'item': items}

    # ------------------------------------------------------------------ #
    # Packet attributes
    # ------------------------------------------------------------------ #
    def _packeta_number(self, picking, attempt, index, total, prefix=""):
        base = prefix + re.sub(r"[^A-Za-z0-9]", "", picking.name or str(picking.id))
        if not self.prod_environment:
            base = "TEST" + base
        suffix = ("R%d" % attempt if attempt else "") + ("P%d" % (index + 1) if total > 1 else "")
        return base[:36 - len(suffix)] + suffix

    @staticmethod
    def _packeta_next_attempt(picking, packet_type='outgoing'):
        attempts = picking.packeta_packet_ids.filtered(lambda p: p.packet_type == packet_type).mapped('attempt')
        return max(attempts) + 1 if attempts else 0

    def _packeta_prepare_attributes(self, picking, parcels, index, attempt, customs_files=None):
        """PacketAttributes of parcel `index` (keys in the order of the Packeta documentation)."""
        self.ensure_one()
        recipient, address = self._packeta_recipient(picking)
        total = len(parcels)
        parcel = parcels[index]
        currency = picking.packeta_currency or ""
        point = picking.packeta_pickup_point_id

        # declared value is split by weight, COD is charged on the first packet only
        total_weight = sum(p['weight'] for p in parcels) or 1.0
        if index == total - 1:
            value = picking.packeta_value - sum(
                round(picking.packeta_value * p['weight'] / total_weight, 2) for p in parcels[:-1])
        else:
            value = round(picking.packeta_value * parcel['weight'] / total_weight, 2)
        value = max(value, 0.01)
        cod = self._packeta_round_cod(picking.packeta_cod_amount, currency) if index == 0 else 0.0

        first_name, surname = self._packeta_split_name(recipient.name)
        company_name = ""
        if recipient.is_company or recipient.parent_id:
            company_name = self._packeta_clean(recipient.commercial_company_name, 32)
        note = picking.packeta_note or ""
        if not self.prod_environment:
            note = "TEST - DO NOT SHIP"
        note = re.sub(r'["\;]', "", note)[:128]

        packeta_carrier = self._packeta_destination_carrier(picking)
        address_id = int(point.code) if self.packeta_delivery_mode == 'pudo' else packeta_carrier.carrier_code

        attrs = OrderedDict()
        attrs['number'] = self._packeta_number(picking, attempt, index, total)
        attrs['name'] = first_name
        attrs['surname'] = surname
        attrs['company'] = company_name or None
        attrs['email'] = address.email or recipient.email or None
        attrs['phone'] = self._packeta_format_phone(address) or self._packeta_format_phone(recipient) or None
        attrs['addressId'] = address_id
        attrs['currency'] = currency or None
        attrs['cod'] = self._packeta_money(cod) if cod else None
        attrs['value'] = self._packeta_money(value)
        attrs['weight'] = "%.3f" % parcel['weight']
        attrs['deliverOn'] = fields.Date.to_string(picking.packeta_deliver_on) if picking.packeta_deliver_on else None
        attrs['eshop'] = self._packeta_get_sender(picking.company_id) or None
        attrs['adultContent'] = 1 if picking.packeta_adult_content else None
        attrs['note'] = note or None
        if self.packeta_delivery_mode == 'home':
            street, house_number = self._packeta_split_street(address.street)
            attrs['street'] = self._packeta_clean(street, 32)
            attrs['houseNumber'] = house_number[:16] or None
            attrs['city'] = self._packeta_clean(address.city, 32)
            attrs['province'] = self._packeta_clean(address.state_id.name, 32) or None
            attrs['zip'] = (address.zip or "").strip()
        if self.packeta_delivery_mode != 'pudo' and self.packeta_carrier_service:
            attrs['carrierService'] = re.sub(r"\s", "", self.packeta_carrier_service)
        if self.packeta_delivery_mode == 'carrier_pudo':
            attrs['carrierPickupPoint'] = point.code
        attrs['size'] = parcel['size']
        if packeta_carrier.customs_declarations:
            attrs['attributes'], attrs['items'] = self._packeta_customs_attributes(
                picking, parcel, customs_files or {})
        return attrs

    # ------------------------------------------------------------------ #
    # Pre-flight validation (creates no packet at Packeta)
    # ------------------------------------------------------------------ #
    def packeta_validate_picking(self, picking):
        """packetAttributesValid for every parcel. Safe to run in production: no packet is created."""
        self.ensure_one()
        parcels = self._packeta_get_parcels(picking)
        self._packeta_check_picking(picking, parcels)
        client = self._packeta_get_client(picking.company_id)
        attempt = self._packeta_next_attempt(picking)
        customs_files = self._packeta_customs_files_if_needed(picking, client)
        for index in range(len(parcels)):
            attrs = self._packeta_prepare_attributes(picking, parcels, index, attempt, customs_files)
            try:
                client.packet_attributes_valid(attrs)
            except PacketaError as error:
                raise UserError(_("Packeta rejected packet %(index)s of %(total)s:\n%(error)s",
                                  index=index + 1, total=len(parcels), error=error.message))
        return True

    def _packeta_customs_files_if_needed(self, picking, client):
        if not self._packeta_destination_carrier(picking).customs_declarations:
            return {}
        try:
            return self._packeta_customs_files(picking, client)
        except PacketaError as error:
            raise UserError(_("Packeta could not store the customs document: %s", error.message))

    # ------------------------------------------------------------------ #
    # Send shipping
    # ------------------------------------------------------------------ #
    def packeta_send_shipping(self, pickings):
        """Create one Packeta packet per parcel, fetch the label(s) and return the tracking numbers."""
        res = []
        for picking in pickings:
            parcels = self._packeta_get_parcels(picking)
            self._packeta_check_picking(picking, parcels)
            client = self._packeta_get_client(picking.company_id)
            attempt = self._packeta_next_attempt(picking)
            customs_files = self._packeta_customs_files_if_needed(picking, client)

            created = []
            try:
                for index in range(len(parcels)):
                    attrs = self._packeta_prepare_attributes(picking, parcels, index, attempt, customs_files)
                    packet = client.create_packet(attrs)
                    created.append((packet, attrs, parcels[index]))
            except PacketaError as error:
                # all or nothing: remove the packets already created for this delivery order
                for packet, _attrs, _parcel in created:
                    try:
                        client.cancel_packet(packet['id'])
                    except PacketaError as cancel_error:
                        _logger.warning("Could not roll back Packeta packet %s: %s",
                                        packet['id'], cancel_error.message)
                raise UserError(_("Packeta error: %s", error.message))

            packets = self.env['packeta.packet']
            for packet, attrs, parcel in created:
                packets |= self.env['packeta.packet'].create({
                    'picking_id': picking.id,
                    'packet_type': 'outgoing',
                    'packet_id': packet['id'],
                    'barcode': packet['barcode'],
                    'barcode_text': packet['barcode_text'],
                    'number': attrs['number'],
                    'attempt': attempt,
                    'weight': parcel['weight'],
                    'value': float(attrs['value']),
                    'cod': float(attrs['cod'] or 0.0),
                    'currency': attrs.get('currency') or False,
                })

            tracking = [p.barcode or p.packet_id for p in packets]
            body = _("Packeta shipment created. Tracking number: %s", ", ".join(tracking))
            attachments, warnings = self._packeta_get_label_attachments(picking, packets, client)
            if warnings:
                body = Markup("%s<br/><b>%s</b><br/>%s") % (
                    body, _("Label warning:"), Markup("<br/>").join(warnings))
            picking.message_post(body=body, attachments=attachments)

            if self.return_label_on_delivery:
                try:
                    self.packeta_get_return_label(picking)
                except UserError as error:
                    picking.message_post(body=_("The Packeta return could not be created: %s", error.args[0]))

            res.append({'exact_price': self.packeta_fixed_price, 'tracking_number': ",".join(tracking)})
        return res

    # ------------------------------------------------------------------ #
    # Labels
    # ------------------------------------------------------------------ #
    def _packeta_label_name(self, packets, extension, carrier_label=False):
        return "%s%s-%s.%s" % (self._get_delivery_label_prefix(), "-carrier" if carrier_label else "",
                               ",".join(packets.mapped(lambda p: p.barcode or p.packet_id)), extension)

    def _packeta_courier_label_format(self):
        """Carrier labels exist only in A6: on an A6 page or 4 per A4 page."""
        if self.packeta_label_format and self.packeta_label_format.endswith('on A4'):
            return 'A6 on A4', self.packeta_label_offset or 0
        return 'A6 on A6', 0

    def _packeta_get_label_attachments(self, picking, packets, client):
        """Return ([(filename, content)], [warnings]). Never raises: the packets exist already,
        the labels can be downloaded again with the 'Print Packeta Label' button."""
        attachments, warnings = [], []
        remaining = packets
        dpi = int(self.packeta_zpl_dpi or 203)
        if self.packeta_use_courier_label and self.packeta_delivery_mode in ('home', 'carrier_pudo'):
            remaining = self.env['packeta.packet']
            with_number = self.env['packeta.packet']
            for packet in packets:
                try:
                    courier_number = packet.courier_number or client.packet_courier_number(packet.packet_id)[0]
                    if not courier_number:
                        raise PacketaError(_("the carrier number is not available yet"))
                    packet.courier_number = courier_number
                    with_number |= packet
                except PacketaError as error:
                    warnings.append(_("Carrier label of %(barcode)s not available (%(error)s), "
                                      "the Packeta label is used instead.",
                                      barcode=packet.barcode, error=error.message))
                    remaining |= packet
            if with_number:
                try:
                    if self.packeta_label_type == 'zpl':
                        for packet in with_number:
                            attachments.append((self._packeta_label_name(packet, 'zpl', True),
                                                client.packet_courier_label_zpl(
                                                    packet.packet_id, packet.courier_number, dpi).encode('utf-8')))
                    elif len(with_number) == 1:
                        attachments.append((self._packeta_label_name(with_number, 'pdf', True),
                                            client.packet_courier_label_pdf(with_number.packet_id,
                                                                            with_number.courier_number)))
                    else:
                        label_format, offset = self._packeta_courier_label_format()
                        attachments.append((self._packeta_label_name(with_number, 'pdf', True),
                                            client.packets_courier_labels_pdf(
                                                [(p.packet_id, p.courier_number) for p in with_number],
                                                label_format, offset)))
                except PacketaError as error:
                    warnings.append(_("Carrier label not available (%s), the Packeta label is used instead.",
                                      error.message))
                    remaining |= with_number
        if remaining:
            try:
                if self.packeta_label_type == 'zpl':
                    for packet in remaining:
                        attachments.append((self._packeta_label_name(packet, 'zpl'),
                                            client.packet_label_zpl(packet.packet_id, dpi).encode('utf-8')))
                else:
                    ids = remaining.mapped('packet_id')
                    label_format = self.packeta_label_format or 'A6 on A6'
                    offset = self.packeta_label_offset or 0
                    if len(ids) == 1:
                        pdf = client.packet_label_pdf(ids[0], label_format, offset)
                    else:
                        pdf = client.packets_labels_pdf(ids, label_format, offset)
                    attachments.append((self._packeta_label_name(remaining, 'pdf'), pdf))
            except PacketaError as error:
                warnings.append(_("Packeta label could not be downloaded: %s. "
                                  "Use the button 'Print Packeta Label' to retry.", error.message))
        return attachments, warnings

    # ------------------------------------------------------------------ #
    # Returns (Packeta claim assistant: createPacketClaimWithPassword)
    # ------------------------------------------------------------------ #
    def packeta_get_return_label(self, pickings, tracking_number=None, origin_date=None):
        """Create a Packeta return packet for the delivery order(s). The customer hands the parcel in at a
        Packeta pickup point or Z-BOX with the consign password (or with the attached return label)."""
        self.ensure_one()
        for picking in pickings:
            recipient, address = self._packeta_recipient(picking)
            sender = self._packeta_get_sender(picking.company_id)
            if not sender:
                raise UserError(_("Please set the Packeta sender indication on the company or on the delivery method."))
            email = address.email or recipient.email
            if self.packeta_return_send_email and not email:
                raise UserError(_("Packeta needs the email address of %s to send the return instructions.",
                                  recipient.name))
            client = self._packeta_get_client(picking.company_id)
            attempt = self._packeta_next_attempt(picking, 'return')
            country_code = (address.country_id or recipient.country_id).code
            claim = OrderedDict()
            claim['number'] = self._packeta_number(picking, attempt, 0, 1, prefix="RET")
            claim['email'] = email or None
            claim['phone'] = self._packeta_format_phone(address) or self._packeta_format_phone(recipient) or None
            claim['value'] = self._packeta_money(max(picking.packeta_value, 0.01))
            claim['currency'] = picking.packeta_currency or None
            claim['eshop'] = sender
            claim['consignCountry'] = country_code or None
            claim['sendEmailToCustomer'] = bool(self.packeta_return_send_email)
            try:
                result = client.create_packet_claim_with_password(claim)
            except PacketaError as error:
                raise UserError(_("Packeta could not create the return: %s", error.message))
            packet = self.env['packeta.packet'].create({
                'picking_id': picking.id,
                'packet_type': 'return',
                'packet_id': result['id'],
                'barcode': result['barcode'],
                'barcode_text': result['barcode_text'],
                'consign_password': result['password'],
                'number': claim['number'],
                'attempt': attempt,
                'value': float(claim['value']),
                'currency': claim['currency'] or False,
            })
            body = _("Packeta return created: %(barcode)s, consign password: %(password)s",
                     barcode=packet.barcode, password=packet.consign_password or "-")
            attachment_ids = []
            try:
                if self.packeta_label_type == 'zpl':
                    content = client.packet_label_zpl(packet.packet_id, int(self.packeta_zpl_dpi or 203)).encode('utf-8')
                    extension, mimetype = 'zpl', 'text/plain'
                else:
                    content = client.packet_label_pdf(packet.packet_id, self.packeta_label_format or 'A6 on A6',
                                                      self.packeta_label_offset or 0)
                    extension, mimetype = 'pdf', 'application/pdf'
                attachment = self.env['ir.attachment'].create({
                    'name': "%s-%s.%s" % (self.get_return_label_prefix(), packet.barcode, extension),
                    'datas': base64.b64encode(content),
                    'res_model': 'stock.picking',
                    'res_id': picking.id,
                    'mimetype': mimetype,
                })
                attachment_ids = attachment.ids
            except PacketaError as error:
                body = Markup("%s<br/>%s") % (body, _("The return label could not be downloaded: %s", error.message))
            picking.message_post(body=body, attachment_ids=attachment_ids)
        return True

    # ------------------------------------------------------------------ #
    # Cancel
    # ------------------------------------------------------------------ #
    def packeta_cancel_shipment(self, pickings):
        """cancelPacket for every active packet. Packeta only allows this until the packet is
        physically handed over (afterwards: CancelNotAllowedFault).

        The call is idempotent: if an earlier attempt cancelled some packets at Packeta but the Odoo
        transaction was rolled back (because another packet could not be cancelled), a retry detects
        those packets as 'already cancelled' through packetStatus."""
        for picking in pickings:
            client = self._packeta_get_client(picking.company_id)
            active = picking.packeta_packet_ids.filtered(lambda p: p.state == 'active' and p.packet_type == 'outgoing')
            if not active:
                raise UserError(_("No active Packeta packet is registered on %s, nothing to cancel.", picking.name))
            errors = []
            for packet in active:
                try:
                    client.cancel_packet(packet.packet_id)
                    packet.write({'state': 'cancelled', 'status_text': _("Cancelled")})
                except PacketaError as error:
                    if self._packeta_is_already_cancelled(client, packet):
                        packet.write({'state': 'cancelled', 'status_text': _("Cancelled")})
                    elif error.fault == 'CancelNotAllowedFault':
                        errors.append(_("%s: the packet was already handed over to Packeta and can no longer "
                                        "be cancelled.", packet.barcode or packet.packet_id))
                    else:
                        errors.append("%s: %s" % (packet.barcode or packet.packet_id, error.message))
            if errors:
                raise UserError(_("The Packeta shipment of %(picking)s could not be fully cancelled:\n%(errors)s",
                                  picking=picking.name, errors="\n".join(errors)))
        return True

    @staticmethod
    def _packeta_is_already_cancelled(client, packet):
        try:
            data = client.packet_status(packet.packet_id)
        except PacketaError:
            return False
        try:
            code = int(data.get('statusCode') or 0)
        except (TypeError, ValueError):
            code = 0
        text = " ".join(x for x in (data.get('codeText'), data.get('statusText')) if x)
        return packet._packeta_status_is_cancelled(code, text)

    # ------------------------------------------------------------------ #
    # Tracking
    # ------------------------------------------------------------------ #
    def packeta_get_tracking_link(self, picking):
        packets = picking.packeta_packet_ids.filtered(lambda p: p.state == 'active' and p.packet_type == 'outgoing')
        barcode = (packets[:1].barcode or (picking.carrier_tracking_ref or "").split(",")[0]).strip()
        return PACKETA_TRACKING_URL % barcode if barcode else False
