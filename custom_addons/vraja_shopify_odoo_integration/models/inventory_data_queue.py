from ..graphql.diagnostics import operation_context
"""Odoo model: inventory.data.queue. All connector implementations are maintained here."""
from ..graphql.alerts import report
from ..graphql.retry import outcome, managed
import logging
import requests
import json
from odoo import models, fields, tools, api
from ..shopify.pyactiveresource.connection import ClientError
from ..graphql.client import GraphQLError, legacy_id
from ..graphql import imports, outbound
from ..graphql.model_helpers import one

_logger = logging.getLogger("Shopify Inventory Queue")


class InventoryDataQueue(models.Model):
    _name = "inventory.data.queue"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _description = "Inventory Data Queue"
    _order = 'id DESC'

    @api.depends('shopify_inventory_queue_line_ids.state')
    def _compute_queue_line_state_and_count(self):
        """
        Compute method to set queue state automatically based on queue line states.
        """
        for queue in self:
            queue_line_ids = queue.shopify_inventory_queue_line_ids
            if all(line.state == 'draft' for line in queue_line_ids):
                queue.state = 'draft'
            elif all(line.state == 'failed' for line in queue_line_ids):
                queue.state = 'failed'
            elif all(line.state == 'completed' for line in queue_line_ids):
                queue.state = 'completed'
            else:
                queue.state = 'partially_completed'

    name = fields.Char(string='Name')
    shopify_location_id = fields.Many2one('shopify.location', 'Shopify Location')
    instance_id = fields.Many2one('shopify.instance.integration', string='Instance', help='Select Instance Id')
    state = fields.Selection(selection=[('draft', 'Draft'), ('partially_completed', 'Partially Completed'),
                                        ('completed', 'Completed'), ('failed', 'Failed')],
                             tracking=True, default='draft', compute="_compute_queue_line_state_and_count")
    shopify_inventory_queue_line_ids = fields.One2many("inventory.data.queue.line",
                                                       "shopify_inventory_queue_id",
                                                       "Inventory Queue Lines")
    shopify_log_id = fields.Many2one('shopify.log', string="Logs")

    @api.model_create_multi
    def create(self, vals_list):
        """
        This method is used to add sequence number in new record.
        """
        sequence = self.env.ref("vraja_shopify_odoo_integration.seq_inventory_queue")
        for vals in vals_list:
            name = sequence and sequence.next_by_id() or '/'
            if type(vals) == dict:
                vals.update({'name': name})
        return super(InventoryDataQueue, self).create(vals_list)

    def unlink(self):
        """
        This method is used for unlink queue lines when deleting main queue.
        """
        for queue in self:
            if queue.shopify_inventory_queue_line_ids:
                queue.shopify_inventory_queue_line_ids.unlink()
        return super(InventoryDataQueue, self).unlink()

    def generate_shopify_inventory_queue(self, instance, location):
        """
        This method is used to create new record of inventory queue.
        """
        return self.create({
            'instance_id': instance.id,
            'shopify_location_id': location.id
        })

    def create_shopify_inventory_queue_job(self, instance_id, location_id, shopify_inventory_list, log_id):
        """
        Based on the batch size inventory queue will create.
        """
        queue_id_list = []
        batch_size = 50
        for shopify_inventories in tools.split_every(batch_size, shopify_inventory_list):
            queue_id = self.generate_shopify_inventory_queue(instance_id, location_id)
            for inventory in shopify_inventories:
                self.env['inventory.data.queue.line'].create_shopify_inventory_queue_line(inventory, instance_id,
                                                                                          queue_id, location_id, log_id)
            queue_id_list.append(queue_id.id)
            if not queue_id.shopify_inventory_queue_line_ids:
                queue_id.unlink()
        return queue_id_list

    def process_queue_to_export_stock(self):
        """
        In this method from queue record button clicked & export inventory from odoo to shopify.
        """
        self.export_inventory_from_odoo_to_shopify()

    def export_inventory_from_odoo_to_shopify(self):
        """
        This method is used to export inventory from odoo to shopify.
        """
        if self._context.get('from_cron'):
            process_records = self.search([('state', 'not in', ['completed', 'failed'])])
        else:
            process_records = self
        if process_records:
            for rec in process_records:
                if rec.shopify_log_id:
                    log_id = rec.shopify_log_id
                else:
                    log_id = self.env['shopify.log'].generate_shopify_logs('inventory', 'export', rec.instance_id,
                                                                           'Process Started')
                self._cr.commit()

                # API Call
                shop_url = rec.instance_id.shopify_url.replace("https://", "").replace("http://", "").replace("www.",
                                                                                                              "")
                api_key = rec.instance_id.shopify_api_key
                password = rec.instance_id.shopify_pwd
                shopify_url = f'https://{api_key}:{password}@{shop_url}/admin/api/2025-07/inventory_levels/set.json'

                if self._context.get('from_cron'):
                    product_data_queue_lines = rec.shopify_inventory_queue_line_ids.filtered(
                        lambda line: line.state == 'draft')
                else:
                    product_data_queue_lines = rec.shopify_inventory_queue_line_ids.filtered(
                        lambda x: x.state in ['draft', 'failed'] and x.number_of_fails < 3)

                for inventory_line in product_data_queue_lines:
                    response = ''
                    shopify_data = {}
                    try:
                        export_data = eval(inventory_line.inventory_data_to_process)
                        shopify_data = {
                            'inventory_item_id': export_data.get('inventory_item_id'),
                            'available': int(export_data.get('available')),
                            'location_id': export_data.get('location_id')
                        }
                        headers = {'Content-Type': 'application/json'}
                        response = requests.post(shopify_url, data=json.dumps(shopify_data), headers=headers)
                        if not response:
                            inventory_line.number_of_fails += 1
                    except ClientError as error:
                        inventory_line.state = 'failed'
                        message = "Client Error while Export stock for Product ID: %s & Product Name: '%s' for instance:" \
                                  "'%s'\nError: %s\n%s" % (
                                      inventory_line.product_id.id, inventory_line.product_id.name,
                                      rec.instance_id.name, str(error.response.code) + " " + error.response.msg,
                                      json.loads(error.response.body.decode()).get("errors")[0])
                        self.env['shopify.log.line'].generate_shopify_process_line('inventory', 'import',
                                                                                   rec.instance_id, message, False,
                                                                                   error, log_id, True)
                        _logger.info(message)
                    except Exception as error:
                        message = "Error while Export stock for Product ID: %s & Product Name: '%s' for instance: " \
                                  "'%s'\nError: %s" % (
                                      inventory_line.product_id.id, inventory_line.product_id.name,
                                      rec.instance_id.name, str(error))
                        self.env['shopify.log.line'].generate_shopify_process_line('inventory', 'import',
                                                                                   rec.instance_id, message, False,
                                                                                   error, log_id, True)
                        _logger.info(message)
                    if response and response.status_code in [200, 201]:
                        inventory_line.state = 'completed'
                        message = "Successfully updated stock for product: {}.".format(inventory_line.product_id.name)
                        fault_or_not = False
                    else:
                        _logger.info("SOME ERROR FROM  %s" % shopify_url)
                        _logger.info("RESPONSE DATA  %s" % response.text)
                        inventory_line.state = 'failed'
                        message = "Error while Export stock for Product: {}.".format(inventory_line.product_id.name)
                        fault_or_not = True
                    self.env['shopify.log.line'].generate_shopify_process_line('inventory', 'import', rec.instance_id,
                                                                               message, shopify_data, response.text,
                                                                               log_id, fault_or_not)
                rec.shopify_log_id = log_id
                log_id.shopify_operation_message = 'Process Has Been Finished'
                if not log_id.shopify_operation_line_ids:
                    log_id.unlink()
            return True


class InventoryDataQueueGraphQLStockExport(models.Model):
    _inherit = 'inventory.data.queue'

    def export_inventory_from_odoo_to_shopify(self):
        """Process old and new inventory lines via GraphQL, using live stock and compare-and-set."""
        queues = self if not self.env.context.get('from_cron') else self.search(
            [('state', 'not in', ['completed', 'failed'])], limit=30, order='id')
        for queue in queues:
            instance = queue.instance_id.with_company(queue.instance_id.company_id)
            if not instance.active or not instance._graphql_lock():
                continue
            log = queue.shopify_log_id or self.env['shopify.log'].with_context(company_id=instance.company_id.id).generate_shopify_logs(
                'inventory', 'export', instance, 'GraphQL inventory processing')
            queue.shopify_log_id = log
            states = ['draft'] if self.env.context.get('from_cron') else ['draft', 'failed']
            for line in queue.shopify_inventory_queue_line_ids.filtered(lambda rec: rec.state in states):
                if managed(line) or (queue.env.context.get('shopify_retry_target') and line.id != queue.env.context['shopify_retry_target']):
                    continue
                failure = False
                try:
                    with operation_context(source_model=line._name, source_id=line.id, operation="inventory_export", product_id=line.product_id.id, location_id=queue.shopify_location_id.id), self.env.cr.savepoint():
                        location = queue.shopify_location_id
                        if line.instance_id != instance or location.instance_id != instance or not location.graphql_export_enabled:
                            raise GraphQLError('Inventory line or location is not enabled for this instance.')
                        item = one(self.env['shopify.product.listing.item'].search([
                            ('shopify_instance_id', '=', instance.id), ('product_id', '=', line.product_id.id)]), 'inventory item')
                        if not item or item.inventory_management != 'shopify':
                            raise GraphQLError('Tracked product listing missing.')
                        client = instance._graphql_client()
                        if not item.inventory_item_id:
                            variant = imports.detail(client, 'productVariant', 'ProductVariant', item.shopify_product_variant_id,
                                                     'inventoryItem { id }')
                            item.inventory_item_id = legacy_id(variant['inventoryItem']['id'])
                        quantity = location._graphql_quantity(item)
                        outbound.set_stock(client, item.inventory_item_id, location.shopify_location_id, quantity,
                                           allow_activate=location.graphql_activate_inventory)
                        line.state = 'completed'
                    message = 'Stock synchronized for product %s, quantity %s.' % (line.product_id.id, quantity)
                except Exception as error:
                    failure = error
                    line.write({'state': 'failed', 'number_of_fails': line.number_of_fails + 1})
                    message = str(error) if isinstance(error, GraphQLError) else 'Stock export failed (%s).' % type(error).__name__
                self.env['shopify.log.line'].create({'shopify_operation_id': log.id, 'instance_id': instance.id,
                    'shopify_operation_name': 'inventory', 'shopify_operation_type': 'export',
                    'shopify_operation_message': message, 'fault_operation': line.state == 'failed'})
                outcome(instance, 'inventory_export', '%s:%s' % (queue.shopify_location_id.id, line.product_id.id), line, failure, log)
            log.shopify_operation_message = 'Inventory queue processed; review failed lines.'
        return True


class ShopifyQueueSafeDeletion(models.Model):
    _inherit = 'inventory.data.queue'

    def unlink(self):
        """Delete only effect-free queue lines; preserve logs and completed business records."""
        from ..graphql.recovery import guard_delete
        lines = self.mapped('shopify_inventory_queue_line_ids')
        guard_delete(lines)
        lines.unlink()
        return super().unlink()
