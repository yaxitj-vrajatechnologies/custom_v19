"""Odoo model: order.data.queue.line. All connector implementations are maintained here."""
import pprint
from odoo import models, fields

class OrderDataQueueLine(models.Model):
    _name = 'order.data.queue.line'
    _description = "Shopify Order Data Queue Line"
    _rec_name = 'name'

    name = fields.Char(string='Name')
    shopify_order_queue_id = fields.Many2one('order.data.queue', string='Order Data Queue')

    instance_id = fields.Many2one('shopify.instance.integration', string='Instance', help='Select Instance Id')
    order_data_id = fields.Char(string="Order Data ID", help='This is the Order Id of Shopify Order')
    state = fields.Selection(
        [('draft', 'Draft'), ('partially_completed', 'Partially Completed'),
         ('completed', 'Completed'), ('failed', 'Failed')], tracking=True,
        default='draft')
    order_data_to_process = fields.Text(string="Order Data")
    number_of_fails = fields.Integer(string="Number of attempts",
                                     help="This field gives information regarding how many time we will try to proceed the order",
                                     copy=False)
    sale_order_id = fields.Many2one('sale.order', string="Sale Order")

    def _valid_field_parameter(self, field, name):
        return name == 'tracking' or super()._valid_field_parameter(field, name)

    def create_shopify_order_queue_line(self, shopify_order_dict, instance_id, queue_id):
        """
        From this method queue line will create.
        """
        order_queue_line_id = self.create({
            'order_data_id': shopify_order_dict.get('id', ''),
            'state': 'draft',
            'name': shopify_order_dict.get('name', '').strip(),
            'order_data_to_process': pprint.pformat(shopify_order_dict),
            'instance_id': instance_id and instance_id.id or False,
            'shopify_order_queue_id': queue_id and queue_id.id or False,
        })
        return order_queue_line_id

    def action_queue_retry(self):
        """Queue selected existing failed lines in the shared retry scheduler."""
        return self.env['shopify.retry.record']._queue_targets(self)


class ShopifySafeDeletion(models.Model):
    _inherit = 'order.data.queue.line'

    def unlink(self):
        """Keep completed, claimed and remotely uncertain audit targets intact."""
        from ..graphql.recovery import guard_delete
        guard_delete(self)
        return super().unlink()
