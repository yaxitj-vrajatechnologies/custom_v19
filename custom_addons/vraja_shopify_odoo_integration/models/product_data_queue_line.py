"""Odoo model: product.data.queue.line. All connector implementations are maintained here."""
import pprint
from odoo import models, fields

class ProductDataQueueLine(models.Model):
    _name = "product.data.queue.line"
    _description = "Product Data Queue Line"
    _inherit = ["mail.thread", "mail.activity.mixin"]

    name = fields.Char(string='Product Name')
    shopify_product_queue_id = fields.Many2one('product.data.queue', string='Product Data Queue')
    instance_id = fields.Many2one('shopify.instance.integration', string='Instance',
                                  help='Select Instance Id')
    product_data_id = fields.Char(string="Product Data ID", help='This is the Product Id of Shopify Product')
    state = fields.Selection(selection=[('draft', 'Draft'), ('partially_completed', 'Partially Completed'),
                                        ('completed', 'Completed'), ('failed', 'Failed')], default='draft')
    product_data_to_process = fields.Text(string="Product Data")
    number_of_fails = fields.Integer(string="Number of attempts",
                                     help="This field gives information regarding how many time we will try to proceed the order",
                                     copy=False)
    log_line = fields.One2many('shopify.log.line', 'product_queue_line')

    def create_shopify_product_queue_line(self, shopify_product_dict, instance_id, queue_id):
        """
        From this method queue line will create.
        """
        product_queue_line_id = self.create({
            'product_data_id': shopify_product_dict.get('id'),
            'state': 'draft',
            'name': shopify_product_dict.get('title', '').strip(),
            'product_data_to_process': pprint.pformat(shopify_product_dict),
            'instance_id': instance_id and instance_id.id or False,
            'shopify_product_queue_id': queue_id and queue_id.id or False,
        })
        return product_queue_line_id

    def action_queue_retry(self):
        """Queue selected existing failed lines in the shared retry scheduler."""
        return self.env['shopify.retry.record']._queue_targets(self)


class ShopifySafeDeletion(models.Model):
    _inherit = 'product.data.queue.line'

    def unlink(self):
        """Keep completed, claimed and remotely uncertain audit targets intact."""
        from ..graphql.recovery import guard_delete
        guard_delete(self)
        return super().unlink()
