"""Odoo model: inventory.data.queue.line. All connector implementations are maintained here."""
from odoo import models, fields

class InventoryDataQueueLine(models.Model):
    _name = "inventory.data.queue.line"
    _inherit = ["mail.thread", "mail.activity.mixin"]

    product_id = fields.Many2one('product.product')
    shopify_inventory_queue_id = fields.Many2one('inventory.data.queue', string='Inventory Data Queue')
    instance_id = fields.Many2one('shopify.instance.integration', string='Instance',
                                  help='Select Instance Id')
    state = fields.Selection(selection=[('draft', 'Draft'), ('completed', 'Completed'), ('failed', 'Failed')],
                             default='draft')
    inventory_data_to_process = fields.Text(string="Inventory Data")
    number_of_fails = fields.Integer(string="Number of attempts",
                                     help="This field gives information regarding how many time we will try to proceed the order",
                                     copy=False)

    def create_shopify_inventory_queue_line(self, shopify_inventory_dict, instance_id, queue_id, location_id, log_id):
        """
        From this method queue line will create if not exists.
        """
        existing_queue = self.search([('product_id', '=', shopify_inventory_dict.get('product_id')),
                                      ('shopify_inventory_queue_id.shopify_location_id', '=', location_id.id),
                                      ('state', '=', 'draft')])
        if existing_queue:
            existing_queue.inventory_data_to_process = shopify_inventory_dict.get('inventory_data_to_process')
            message = "Inventory data queue line already exists with product => {}".format(
                existing_queue.product_id.name)
            self.env['shopify.log.line'].generate_shopify_process_line('inventory', 'import', instance_id,
                                                                       message, False, message, log_id, True)
            return existing_queue
        inventory_queue_line_id = self.create({
            'product_id': shopify_inventory_dict.get('product_id'),
            'state': 'draft',
            'inventory_data_to_process': shopify_inventory_dict.get('inventory_data_to_process'),
            'instance_id': instance_id and instance_id.id or False,
            'shopify_inventory_queue_id': queue_id and queue_id.id or False,
        })
        message = "New Inventory data queue line created with product => {}".format(
            inventory_queue_line_id.product_id.name)
        self.env['shopify.log.line'].generate_shopify_process_line('inventory', 'import', instance_id,
                                                                   message, False, message, log_id, False)
        return inventory_queue_line_id

    def action_queue_retry(self):
        """Queue selected existing failed lines in the shared retry scheduler."""
        return self.env['shopify.retry.record']._queue_targets(self)


class ShopifySafeDeletion(models.Model):
    _inherit = 'inventory.data.queue.line'

    def unlink(self):
        """Keep completed, claimed and remotely uncertain audit targets intact."""
        from ..graphql.recovery import guard_delete
        guard_delete(self)
        return super().unlink()
