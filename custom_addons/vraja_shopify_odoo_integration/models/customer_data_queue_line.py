"""Odoo model: customer.data.queue.line. All connector implementations are maintained here."""
import pprint
from odoo import models, fields

class CustomerDataQueueLine(models.Model):
    _name = 'customer.data.queue.line'
    _description = 'Customer Data Line'

    name = fields.Char(string='Customer')
    instance_id = fields.Many2one('shopify.instance.integration', string='Instance', help='Select Instance Id',
                                  copy=False)
    customer_id = fields.Char(string="Customer ID", help='This is the Customer Id of Shopify customer',
                              copy=False)
    state = fields.Selection([('draft', 'Draft'), ('partially_completed', 'Partially Completed'),
                              ('completed', 'Completed'), ('failed', 'Failed')], tracking=True,
                             default='draft', copy=False)
    customer_data_to_process = fields.Text(string="customer Data", copy=False)
    customer_queue_id = fields.Many2one('customer.data.queue', string='Customer Queue')
    res_partner_id = fields.Many2one("res.partner")
    number_of_fails = fields.Integer(string="Number of attempts",
                                     help="This field gives information regarding how many time we will try to proceed the order",
                                     copy=False)
    def _valid_field_parameter(self, field, name):
        return name == 'tracking' or super()._valid_field_parameter(field, name)

    def create_shopify_customer_queue_line(self, shopify_customer_dict, instance_id, queue_id):
        """This method used to create a shopify customer queue  line """
        name = "%s %s" % (shopify_customer_dict.get('first_name') or "", (shopify_customer_dict.get('last_name') or ""))
        customer_queue_line_id = self.create({
            'customer_id': shopify_customer_dict.get('id'),
            'state': 'draft',
            'name': name.strip(),
            'customer_data_to_process': pprint.pformat(shopify_customer_dict),
            'instance_id': instance_id and instance_id.id or False,
            'customer_queue_id': queue_id and queue_id.id or False,
        })
        return customer_queue_line_id

    def action_queue_retry(self):
        """Queue selected existing failed lines in the shared retry scheduler."""
        return self.env['shopify.retry.record']._queue_targets(self)


class ShopifySafeDeletion(models.Model):
    _inherit = 'customer.data.queue.line'

    def unlink(self):
        """Keep completed, claimed and remotely uncertain audit targets intact."""
        from ..graphql.recovery import guard_delete
        guard_delete(self)
        return super().unlink()
