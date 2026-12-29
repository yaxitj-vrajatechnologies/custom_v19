from odoo import api, fields, models


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    post_at_cod = fields.Boolean(related='carrier_id.post_at_cod')
    post_at_declared_value = fields.Boolean(related='carrier_id.post_at_declared_value')
    post_at_insurance = fields.Boolean(related='carrier_id.post_at_insurance')
    post_at_pickup_service = fields.Selection(related='carrier_id.post_at_pickup_service')

    post_at_cod_amount = fields.Float(string="COD Amount", digits=(16, 2), copy=False,
                                      help="Amount that Post collects for this delivery order, in the currency of the sale order.\n"
                                           "Leave 0 to use the value of the delivered products including taxes. Delivery charge, "
                                           "services and discounts are added to the first delivery order only.\n"
                                           "Payments already received are not deducted, enter the open amount yourself.\n"
                                           "An amount you enter is not changed. Limit: EUR 25,000.")
    post_at_declared_amount = fields.Float(string="Declared Amount", digits=(16, 2), copy=False,
                                           help="Declared value of this delivery order, in the currency of the sale order.\n"
                                                "Leave 0 to use the value of the delivered products including taxes.\n"
                                                "An amount you enter is not changed. Limit: EUR 10,000.")
    post_at_insured_amount = fields.Float(string="Insured Amount (EUR)", digits=(16, 2), copy=False,
                                          help="Insured value of this delivery order in EUR.\n"
                                               "Leave 0 to use the value of the delivered products including taxes.\n"
                                               "An amount you enter is not changed. Limit: EUR 10,000.")
    post_at_pickup_code = fields.Char(string="Pickup Location Code", compute='_compute_post_at_pickup_code',
                                      store=True, readonly=False, copy=True,
                                      help="Filled with the pickup location selected on the sale order or website.\n"
                                           "You can also enter it. Preferred Post Office and Pickup Station: the 17-digit Branchkey "
                                           "from https://secure.post.at/downloads/DepositoriesV2.csv\n"
                                           "Open the list with a text editor, Excel changes the last digit.\n"
                                           "Direct Delivery (204): the Locker ID.")

    @api.depends('sale_id.pickup_location_data', 'carrier_id.post_at_use_locations')
    def _compute_post_at_pickup_code(self):
        for picking in self:
            pickup_code = picking.post_at_pickup_code
            # An existing code is kept, so a manual change is not overwritten
            if not pickup_code and picking.carrier_id.post_at_use_locations and picking.sale_id.pickup_location_data:
                pickup_code = picking.sale_id.pickup_location_data.get('id')
            picking.post_at_pickup_code = pickup_code
