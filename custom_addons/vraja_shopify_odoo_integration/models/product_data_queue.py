"""Odoo model: product.data.queue. All connector implementations are maintained here."""
import logging
import re
from datetime import timedelta
from odoo import models, fields, tools, api
from .. import shopify
from ..graphql.queue_helpers import _enqueue, _process

_logger = logging.getLogger("Shopify Product Queue")

_logger_queue = logging.getLogger(__name__)


class ProductDataQueue(models.Model):
    _name = "product.data.queue"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _description = "Shopify Product Data Queue"
    _order = 'id DESC'

    @api.depends('shopify_product_queue_line_ids.state')
    def _compute_product_queue_line_state_and_count(self):
        for queue in self:
            queue_line_ids = queue.shopify_product_queue_line_ids
            if all(line.state == 'draft' for line in queue_line_ids):
                queue.state = 'draft'
            elif all(line.state == 'failed' for line in queue_line_ids):
                queue.state = 'failed'
            elif all(line.state == 'completed' for line in queue_line_ids):
                queue.state = 'completed'
            else:
                queue.state = 'partially_completed'

    name = fields.Char(string='Name')
    instance_id = fields.Many2one('shopify.instance.integration', string='Instance', help='Select Instance Id')
    state = fields.Selection(selection=[('draft', 'Draft'), ('partially_completed', 'Partially Completed'),
                                        ('completed', 'Completed'), ('failed', 'Failed')],
                             tracking=True, default='draft', compute="_compute_product_queue_line_state_and_count")
    product_queue_line_total_record = fields.Integer(string='Total Records',
                                                     help="This Button Shows Number of Total Records")
    product_queue_line_draft_record = fields.Integer(string='Draft Records',
                                                     help="This Button Shows Number of Draft Records")
    product_queue_line_fail_record = fields.Integer(string='Fail Records',
                                                    help="This Button Shows Number of Fail Records")
    product_queue_line_done_record = fields.Integer(string='Done Records',
                                                    help="This Button Shows Number of Done Records")
    product_queue_line_cancel_record = fields.Integer(string='Cancel Records',
                                                      help="This Button Shows Number of Done Records")
    shopify_product_queue_line_ids = fields.One2many("product.data.queue.line",
                                                     "shopify_product_queue_id", "Product Queue Lines")
    shopify_log_id = fields.Many2one('shopify.log', string="Logs")

    @api.model_create_multi
    def create(self, vals_list):
        """
        This method is used to add sequence number in new record.
        """
        sequence = self.env.ref("vraja_shopify_odoo_integration.seq_product_queue")
        for vals in vals_list:
            name = sequence and sequence.next_by_id() or '/'
            if type(vals) == dict:
                vals.update({'name': name})
        return super(ProductDataQueue, self).create(vals_list)

    def unlink(self):
        """
        This method is used for unlink queue lines when deleting main queue
        """
        for queue in self:
            if queue.shopify_product_queue_line_ids:
                queue.shopify_product_queue_line_ids.unlink()
        return super(ProductDataQueue, self).unlink()

    def generate_shopify_product_queue(self, instance):
        return self.create({'instance_id': instance.id})

    def create_shopify_product_queue_job(self, instance_id, shopify_product_list):
        """
        Based on the batch size product queue will create.
        """
        queue_id_list = []
        batch_size = 50
        for shopify_products in tools.split_every(batch_size, shopify_product_list):
            queue_id = self.generate_shopify_product_queue(instance_id)
            for product in shopify_products:
                shopify_product_dict = product.to_dict()
                self.env['product.data.queue.line'].create_shopify_product_queue_line(shopify_product_dict, instance_id,
                                                                                      queue_id)
            queue_id_list.append(queue_id.id)
        return queue_id_list

    def fetch_product_from_shopify_to_odoo(self, from_date=False, to_date=False, shopify_product_ids=False):
        """
        From shopify library API calls to get product response.
        """
        shopify_product_list = []
        if shopify_product_ids:
            template_ids = list(set(re.findall(re.compile(r"(\d+)"), shopify_product_ids)))
            try:
                shopify_product_list = shopify.Product().find(ids=",".join(template_ids))
                _logger.info(shopify_product_list)
            except Exception as error:
                _logger.info("Getting Some Error In Fetch The product :: \n {}".format(error))
            return shopify_product_list
        if not shopify_product_ids:
            shopify_product_list = shopify.Product().find(status='active', processed_at_min=from_date,
                                                          processed_at_max=to_date, limit=250)
        return shopify_product_list

    def import_product_from_shopify_to_odoo(self, instance, from_date=False, to_date=False, shopify_product_ids=False):
        """
        From operation wizard's button this method will call if product import option get selected.
        """
        instance.test_shopify_connection()
        queue_id_list, shopify_product_list = [], []

        from_date = fields.Datetime.now() - timedelta(10) if not from_date else from_date
        to_date = fields.Datetime.now() if not to_date else to_date
        last_synced_date = fields.Datetime.now()

        if shopify_product_ids:
            shopify_product_list = self.fetch_product_from_shopify_to_odoo(shopify_product_ids=shopify_product_ids)
        else:
            shopify_product_list = self.fetch_product_from_shopify_to_odoo(from_date=from_date, to_date=to_date)
        if shopify_product_list:
            queue_id_list = self.create_shopify_product_queue_job(instance, shopify_product_list)
            if queue_id_list:
                instance.last_product_synced_date = last_synced_date
        return queue_id_list

    def process_shopify_product_queue(self, instance_id=False):
        """
        In product queue given process button, from this button this method get executed.
        From this method from shopify product will get imported into Odoo.
        """
        shopify_product_object, instance_id = self.env['shopify.product.listing'], instance_id or self.instance_id

        if self._context.get('from_cron'):
            product_data_queues = self.search([('instance_id', '=', instance_id.id), ('state', '!=', 'completed')],
                                              order="id asc")
        else:
            product_data_queues = self
        for product_data_queue in product_data_queues:
            if product_data_queue.shopify_log_id:
                log_id = product_data_queue.shopify_log_id
            else:
                log_id = self.env['shopify.log'].generate_shopify_logs('product', 'import', instance_id,
                                                                       'Process Started')
            self._cr.commit()

            if self._context.get('from_cron'):
                product_data_queue_lines = product_data_queue.shopify_product_queue_line_ids.filtered(
                    lambda x: x.state in ['draft', 'partially_completed'])
            else:
                product_data_queue_lines = product_data_queue.shopify_product_queue_line_ids.filtered(
                    lambda x: x.state in ['draft', 'partially_completed', 'failed'] and x.number_of_fails < 3)

            commit_counter = 0
            for line in product_data_queue_lines:
                commit_counter += 1
                if commit_counter == 10:
                    self._cr.commit()
                    commit_counter = 0
                try:
                    product_id = shopify_product_object.shopify_create_products(product_queue_line=line,
                                                                                instance=instance_id,
                                                                                log_id=log_id)
                    if not product_id:
                        line.number_of_fails += 1
                except Exception as error:
                    line.state = 'failed'
                    error_msg = 'Getting Some Error When Try To Process Product Queue From Shopify To Odoo'
                    self.env['shopify.log.line'].with_context(for_variant_line=line).generate_shopify_process_line('product', 'import', instance_id,
                                                                               error_msg,
                                                                               False, error, log_id, True)
                    _logger.info(error)
            self.shopify_log_id = log_id.id
            log_id.shopify_operation_message = 'Process Has Been Finished'
            if not log_id.shopify_operation_line_ids:
                log_id.unlink()

    def process_shopify_product_queue_using_cron(self):
        """This method was used for process Product data queue automatically using cron job"""
        instance_ids = self.env['shopify.instance.integration'].search([])
        if instance_ids:
            for instance_id in instance_ids:
                self.with_context(from_cron=True).process_shopify_product_queue(instance_id)


class ProductDataQueueGraphQLQueue(models.Model):
    _inherit = 'product.data.queue'

    def import_product_from_shopify_to_odoo(self, instance, from_date=False, to_date=False, shopify_product_ids=False):
        """Queue product references via GraphQL with the original wizard signature."""
        return _enqueue(instance, 'product', from_date, to_date, shopify_product_ids)

    def process_shopify_product_queue_using_cron(self):
        """Process pending products per instance with independent failure boundaries."""
        for instance in self.env['shopify.instance.integration'].search([]):
            try:
                with self.env.cr.savepoint():
                    _process(self.with_context(from_cron=True), 'product', instance)
            except Exception as error:
                _logger_queue.warning('Shopify product queue instance %s failed: %s', instance.id, type(error).__name__)

    def process_shopify_product_queue(self, instance_id=False):
        """Process product references and pre-upgrade queue IDs using GraphQL."""
        return _process(self, 'product', instance_id)


class ShopifyQueueSafeDeletion(models.Model):
    _inherit = 'product.data.queue'

    def unlink(self):
        """Delete only effect-free queue lines; preserve logs and completed business records."""
        from ..graphql.recovery import guard_delete
        lines = self.mapped('shopify_product_queue_line_ids')
        guard_delete(lines)
        lines.unlink()
        return super().unlink()
