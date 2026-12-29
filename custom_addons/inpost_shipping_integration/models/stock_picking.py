from odoo import _, api, fields, models


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    inpost_shipment_status = fields.Text(string="InPost Shipment Status", copy=False, readonly=True,
                                         help="Last status received with the button Update InPost Status.")
    inpost_attempt = fields.Integer(copy=False, readonly=True)
    inpost_currency_id = fields.Many2one('res.currency', string="InPost Currency", compute='_compute_inpost_route',
                                         help="Currency of cash on delivery and insurance: PLN inside Poland, EUR "
                                              "for all other shipments.")
    inpost_customs_currency_id = fields.Many2one('res.currency', string="InPost Customs Currency",
                                                 compute='_compute_inpost_route',
                                                 help="Currency of the declared value: PLN, GBP or EUR, according "
                                                      "to the country of the warehouse.")
    inpost_customs_type = fields.Selection([
        ('1', 'Northern Ireland'),
        ('2', 'Channel Islands'),
        ('3', 'Full Customs Declaration'),
    ], string="InPost Customs Rule", compute='_compute_inpost_route',
        help="Customs rule of InPost for this route. Channel Islands: every product needs an Origin of Goods. Full "
             "Customs Declaration: also an HS Code on every product and the EORI Number on the company.")
    inpost_cod_amount = fields.Monetary(
        string="InPost Cash on Delivery", currency_field='inpost_currency_id', copy=False,
        help="Amount InPost collects for THIS delivery order, taxes included, at most 5000. Leave 0: it is filled "
             "when the shipment is sent, from the shipped quantities. Delivery costs and other charges of the sales "
             "order are added to the first delivery only. An amount entered manually is kept.")
    inpost_insurance_amount = fields.Monetary(
        string="InPost Insurance", currency_field='inpost_currency_id', copy=False,
        help="Insured value of THIS delivery order, at most 5000 per shipment. Leave 0: it is filled when the "
             "shipment is sent, from the shipped quantities, taxes included. An amount entered manually is kept.")
    inpost_declared_value = fields.Monetary(
        string="InPost Declared Value", currency_field='inpost_customs_currency_id', copy=False,
        help="Customs value of the goods of THIS delivery order, without taxes. Leave 0: it is filled when the "
             "shipment is sent, from the shipped quantities. A value entered manually is kept and spread over the "
             "products.")
    inpost_invoice_number = fields.Char(
        string="InPost Invoice Number", size=255, copy=False,
        help="Commercial invoice number for the customs. Leave empty to use the last posted customer invoice of the "
             "sales order, or the number of the delivery order if there is none.")
    inpost_invoice_date = fields.Date(
        string="InPost Invoice Date", copy=False,
        help="Date of the commercial invoice. Leave empty to use the date of the last posted customer invoice, or "
             "today if there is none.")

    @api.depends('carrier_id', 'partner_id', 'picking_type_id', 'sale_id.pickup_location_data')
    def _compute_inpost_route(self):
        """ Currencies and customs rule, from the countries of the warehouse and of the destination """
        for picking in self:
            carrier = picking.carrier_id
            if carrier.delivery_type != 'inpost':
                picking.inpost_currency_id = picking.inpost_customs_currency_id = False
                picking.inpost_customs_type = False
                continue
            route = carrier._inpost_get_route(picking)
            picking.inpost_currency_id = self.env.ref('base.%s' % route['currency'])
            picking.inpost_customs_currency_id = self.env.ref('base.%s' % route['customs_currency'])
            picking.inpost_customs_type = route['customs_type']

    def _compute_return_picking(self):
        super()._compute_return_picking()
        # Only a return from the customer uses the Returns API. A return to the vendor is a normal InPost shipment
        self.filtered(lambda picking: picking.delivery_type == 'inpost'
                                      and picking.picking_type_code != 'incoming').is_return_picking = False

    def _inpost_get_tracking_numbers(self):
        self.ensure_one()
        return [number.strip() for number in (self.carrier_tracking_ref or '').split(',') if number.strip()]

    def action_inpost_update_status(self):
        for picking in self:
            numbers = picking._inpost_get_tracking_numbers()
            statuses = []
            for start in range(0, len(numbers), 10):  # the Tracking API takes 10 numbers at most
                result = picking.carrier_id._inpost_send_request(
                    'GET', '/tracking/v1/parcels', picking.company_id,
                    params={'trackingNumbers': numbers[start:start + 10]})
                for block in filter(lambda item: isinstance(item, dict), result.get('items') or [result]):
                    for parcel in block.get('parcels') or []:
                        events = sorted(parcel.get('events') or [], key=lambda e: e.get('eventTimestamp') or '')
                        status = parcel.get('status') or (events and events[-1].get('eventCode')) or _("no events yet")
                        statuses.append("%s: %s" % (parcel.get('trackingNumber'), status))
            picking.inpost_shipment_status = "\n".join(statuses) or _("No tracking information yet.")
        return True

    def action_inpost_get_label(self):
        for picking in self:
            picking.carrier_id._inpost_attach_labels(picking, picking._inpost_get_tracking_numbers(),
                                                     picking.company_id.sudo(), is_return=picking.is_return_picking)
        return True
