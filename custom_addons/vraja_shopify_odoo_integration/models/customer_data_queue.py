"""Odoo model: customer.data.queue. All connector implementations are maintained here."""
import logging
from odoo import models, api, fields, tools
from .. import shopify
from datetime import timedelta
from ..graphql.queue_helpers import _enqueue, _process

_logger = logging.getLogger("Customer Queue Line")

_logger_queue = logging.getLogger(__name__)


class CustomerDataQueue(models.Model):
    _name = 'customer.data.queue'
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _description = 'Shopify Customer Data'
    _order = 'id DESC'

    @api.depends('customer_queue_line_ids.state')
    def _compute_customer_queue_line_state_and_count(self):
        for queue in self:
            queue_line_ids = queue.customer_queue_line_ids
            if all(line.state == 'draft' for line in queue_line_ids):
                queue.state = 'draft'
            elif all(line.state == 'failed' for line in queue_line_ids):
                queue.state = 'failed'
            elif all(line.state == 'completed' for line in queue_line_ids):
                queue.state = 'completed'
            else:
                queue.state = 'partially_completed'

    name = fields.Char(size=120, readonly=True, )
    instance_id = fields.Many2one("shopify.instance.integration", string="Instance")
    state = fields.Selection([("draft", "Draft"), ("partially_completed", "Partially Completed"),
                              ("completed", "Completed"), ("failed", "Failed")],
                             default="draft", store=True, compute="_compute_customer_queue_line_state_and_count")
    customer_queue_line_ids = fields.One2many("customer.data.queue.line",
                                              "customer_queue_id", "Customers")
    queue_process_count = fields.Integer(help="It is used for know, how many time queue is processed.")
    shopify_log_id = fields.Many2one('shopify.log', string="Logs")

    @api.model_create_multi
    def create(self, vals_list):
        """
        This method is used to add sequence number in new record.
        """
        sequence = self.env.ref("vraja_shopify_odoo_integration.seq_shopify_customer_queue")
        for vals in vals_list:
            name = sequence and sequence.next_by_id() or '/'
            if type(vals) == dict:
                vals.update({'name': name})
        return super(CustomerDataQueue, self).create(vals_list)

    def generate_shopify_customer_queue(self, instance):
        return self.create({'instance_id': instance.id})

    def create_shopify_customer_queue_job(self, instance_id, shopify_customer_list):
        """
        This method used to create a customer queue.
        """
        res_id_list = []
        batch_size = 50
        for shopify_customer in tools.split_every(batch_size, shopify_customer_list):
            queue_id = self.generate_shopify_customer_queue(instance_id)
            for customer in shopify_customer:
                shopify_customer_dict = customer.to_dict()
                self.env['customer.data.queue.line'].create_shopify_customer_queue_line(shopify_customer_dict,
                                                                                        instance_id, queue_id)
            res_id_list.append(queue_id.id)
        return res_id_list

    def fetch_customers_from_shopify_to_odoo(self, from_date, to_date):
        """
        This method used to fetch a shopify customer
        """
        shopify_customer_list = []
        try:
            shopify_customer_list = shopify.Customer().find(processed_at_min=from_date, processed_at_max=to_date,
                                                            limit=250)
            _logger.info(shopify_customer_list)
        except Exception as error:
            _logger.info("Getting Some Error In Fetch The customer :: {0}".format(error))
        return shopify_customer_list

    def import_customers_from_shopify_to_odoo(self, instance, from_date=False, to_date=False):
        """
        This method use for import customer shopipy to odoo
        """
        instance.test_shopify_connection()
        from_date = fields.Datetime.now() - timedelta(10) if not from_date else from_date
        to_date = fields.Datetime.now() if not to_date else to_date
        shopify_customer_list = self.fetch_customers_from_shopify_to_odoo(from_date, to_date)
        if shopify_customer_list:
            res_id_list = self.create_shopify_customer_queue_job(instance, shopify_customer_list)
            instance.last_synced_customer_date = to_date
            return res_id_list

    def process_shopify_customer_queue(self):
        """
        This method is used for Create Customer from Shopify To Odoo
        From customer queue create customer in odoo
        """
        instance_id = self.instance_id
        to_process_customer_queue_line_ids = self.customer_queue_line_ids.filtered(
            lambda x: x.state in ['draft', 'partially_completed', 'failed'] and x.number_of_fails < 3)

        if not self.shopify_log_id:
            log_id = self.env['shopify.log'].generate_shopify_logs('customer', 'import', instance_id, 'Process Started')
        else:
            log_id = self.shopify_log_id
        self.shopify_log_id = log_id.id
        for customer_line in to_process_customer_queue_line_ids:
            try:
                customer_id = self.env['res.partner'].create_update_customer_shopify_to_odoo(instance_id, customer_line,
                                                                                             log_id=log_id)
                if not customer_id:
                    customer_line.number_of_fails += 1

            except Exception as error:
                customer_line.state = 'failed'
                error_msg = '{0} - Getting Some Error When Try To Process Customer Queue From Shopify To Odoo'.format(
                    customer_line.name)
                self.env['shopify.log.line'].generate_shopify_process_line('customer', 'import', instance_id, error_msg,
                                                                           False, error, log_id, True)
                _logger.info(error)
        log_id.shopify_operation_message = 'Process Has Been Finished'
        if not log_id.shopify_operation_line_ids:
            log_id.unlink()


class CustomerDataQueueGraphQLQueue(models.Model):
    _inherit = 'customer.data.queue'

    def import_customers_from_shopify_to_odoo(self, instance, from_date=False, to_date=False):
        """Queue customer references via GraphQL."""
        return _enqueue(instance, 'customer', from_date, to_date)

    def process_shopify_customer_queue(self):
        """Process selected customer queues with individual savepoints."""
        return _process(self, 'customer')

    @api.model
    def _cron_graphql_customer_queue(self):
        """Process pending customer queues for each store in manageable batches."""
        for instance in self.env['shopify.instance.integration'].search([]):
            try:
                with self.env.cr.savepoint():
                    _process(self.with_context(from_cron=True), 'customer', instance)
            except Exception as error:
                _logger_queue.warning('Shopify customer queue instance %s failed: %s', instance.id, type(error).__name__)


class ShopifyQueueSafeDeletion(models.Model):
    _inherit = 'customer.data.queue'

    def unlink(self):
        """Delete only effect-free queue lines; preserve logs and completed business records."""
        from ..graphql.recovery import guard_delete
        lines = self.mapped('customer_queue_line_ids')
        guard_delete(lines)
        lines.unlink()
        return super().unlink()
