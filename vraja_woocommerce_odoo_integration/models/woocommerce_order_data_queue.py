# -*- coding: utf-8 -*-
# See LICENSE file for full copyright and licensing details.
from odoo import models, fields, api, tools, _
from datetime import datetime, timedelta
from odoo.tools.safe_eval import safe_eval
import logging
import pprint
import pytz

_logger = logging.getLogger("WooCommerce Order Queue")


class WooCommerceOrderDataQueue(models.Model):
    _name = "woocommerce.order.data.queue"
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = "WooCommerce Order Data Queue"
    _order = 'id DESC'

    @api.depends('woocommerce_order_queue_line_ids.state')
    def _compute_queue_line_state_and_count(self):
        for queue in self:
            queue_line_ids = queue.woocommerce_order_queue_line_ids
            if all(line.state == 'draft' for line in queue_line_ids):
                queue.state = 'draft'
            elif all(line.state == 'failed' for line in queue_line_ids):
                queue.state = 'failed'
            elif all(line.state == 'completed' for line in queue_line_ids):
                queue.state = 'completed'
            else:
                queue.state = 'partially_completed'

    name = fields.Char(string='Name')
    instance_id = fields.Many2one('woocommerce.instance.integration', string='Instance', help='Select Instance Id',
                                  copy=False, tracking=True)
    state = fields.Selection([('draft', 'Draft'), ('partially_completed', 'Partially Completed'),
                              ('completed', 'Completed'), ('failed', 'Failed')], tracking=True,
                             default='draft', compute="_compute_queue_line_state_and_count", store=True)

    woocommerce_order_queue_line_ids = fields.One2many("woocommerce.order.data.queue.line",
                                                       "woocommerce_order_queue_id", string="Order Queue")
    woocommerce_log_id = fields.Many2one('woocommerce.log', string="Logs")

    @api.model_create_multi
    def create(self, vals_list):
        sequence = self.env.ref("vraja_woocommerce_odoo_integration.seq_woocommerce_order_queue")
        for vals in vals_list:
            name = sequence and sequence.next_by_id() or '/'
            if type(vals) == dict:
                vals.update({'name': name})
        return super(WooCommerceOrderDataQueue, self).create(vals_list)

    def unlink(self):
        """
        This method is used for unlink queue lines when deleting main queue
        """
        for queue in self:
            if queue.woocommerce_order_queue_line_ids:
                queue.woocommerce_order_queue_line_ids.unlink()
        return super(WooCommerceOrderDataQueue, self).unlink()

    def create_woocommerce_order_queue_job(self, instance, woocommerce_order_list):
        res_id_list = []
        batch_size = 50
        for woocommerce_orders in tools.split_every(batch_size, woocommerce_order_list):
            queue_id = self.create({'instance_id': instance.id})
            for woocommerce_order in woocommerce_orders:
                woocommerce_order_dict = woocommerce_order
                self.env['woocommerce.order.data.queue.line'].create_woocommerce_order_queue_line(
                    woocommerce_order_dict, 'draft',
                    instance, queue_id)
            res_id_list.append(queue_id.id)
        return res_id_list

    def fetch_orders_from_woocommerce_to_odoo(self, instance, from_date, to_date, woocommerce_order_ids,
                                              order_status_ids):
        """This method used to fetch a woocommerce orders"""
        woocommerce_order_list = []
        status = ",".join(map(str, order_status_ids)) if order_status_ids else ",".join(
            map(str, instance.woocommerce_order_status_ids.mapped("status")))

        from_date = pytz.utc.localize(from_date).astimezone(pytz.timezone(instance.woocommerce_store_timezone))
        to_date = pytz.utc.localize(to_date).astimezone(pytz.timezone(instance.woocommerce_store_timezone))
        try:
            cancelled = self.env.context.get('cancelled')
            params = (
                {'include': woocommerce_order_ids} if woocommerce_order_ids else (
                    {'per_page': 100, 'status': 'cancelled', 'after': datetime.today() - timedelta(days=1),
                     'before': datetime.today()} if cancelled else
                    {'after': from_date, 'before': to_date, 'per_page': 100,
                     'status': status}
                ))
            url = "{0}/wp-json/wc/v3/orders".format(instance.woocommerce_url)
            response_status, response_data, next_page_link = instance.woocommerce_api_calling_process("GET", url,
                                                                                                      params=params)
            if not response_status:
                _logger.info("Getting Some error while fetch order from Woocommerce : {0}".format(response_data))
                return False
            woocommerce_order_list = response_data
            while next_page_link:
                response_status, response_data, next_page_link = instance.woocommerce_api_calling_process("GET",
                                                                                                          next_page_link,
                                                                                                          params=params)
                woocommerce_order_list += response_data
            _logger.info(woocommerce_order_list)
        except Exception as error:
            _logger.info("Getting Some Error In Fetch The orders :: {0}".format(error))
        return woocommerce_order_list

    def import_order_from_woocommerce_to_odoo(self, instance, from_date=False, to_date=False,
                                              woocommerce_order_ids=False, order_status_ids=False):
        """import order from woocommerce"""
        from_date = from_date if from_date else fields.Datetime.now() - timedelta(10)
        to_date = to_date if to_date else fields.Datetime.now()
        cancelled = self.env.context.get('cancelled', False)
        woocommerce_order_list = self.fetch_orders_from_woocommerce_to_odoo(instance, from_date, to_date,
                                                                            woocommerce_order_ids, order_status_ids)
        res_id_list = []
        if cancelled and not woocommerce_order_list:
            _logger.info("No CANCELLED orders found to import for instance: %s", instance.name)
            return True
        if woocommerce_order_list:
            res_id_list = self.create_woocommerce_order_queue_job(instance, woocommerce_order_list)
            if cancelled:
                for queue in self.env['woocommerce.order.data.queue'].browse(res_id_list):
                    queue.name = f"{queue.name} - Cancelled Orders"
        if not woocommerce_order_list:
            _logger.info("There is no order to import for instance: %s", instance.name)
        return res_id_list

    def process_woocommerce_order_queue(self, instance_id=False):
        sale_order_object = self.env['sale.order']
        cancelled = 'cancelled orders' in (self.name or '').lower()

        order_queues = self.search(
            [('state', 'in', ('draft', 'partially completed', 'failed'))]) if self.env.context.get(
            'from_cron') else self

        for order_data_queue in order_queues:
            instance_id = instance_id or order_data_queue.instance_id

            log_id = order_data_queue.woocommerce_log_id or \
                     self.env['woocommerce.log'].generate_woocommerce_logs(
                         'order', 'import', instance_id, 'Process Started'
                     )

            self.env.cr.commit()

            lines = order_data_queue.woocommerce_order_queue_line_ids.filtered(
                lambda x: x.state in ['draft', 'partially_completed', 'failed']
            )

            for line in lines:
                try:
                    woocommerce_order_dictionary = safe_eval(line.order_data_to_process)

                    result, msg, fault_or_not, line_state = \
                        sale_order_object.process_import_order_from_woocommerce(
                            woocommerce_order_dictionary,
                            instance_id,
                            log_id,
                            line,
                            cancelled=cancelled
                        )

                    line.state = line_state

                    self.env['woocommerce.log.line'].generate_woocommerce_process_line(
                        'order', 'import', instance_id, msg, False,
                        woocommerce_order_dictionary, log_id, fault_or_not
                    )
                    if fault_or_not:
                        activity_vals = {
                            'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
                            'res_model_id': self.env['ir.model']._get_id(order_data_queue._name),
                            'res_id': order_data_queue.id,
                            'summary': "WooCommerce Sale Order Queue Process Error!",
                            'note': msg,
                            'user_id': instance_id.responsible_user_id.id if instance_id.responsible_user_id else self.env.user.id
                        }
                        self.env['mail.activity'].sudo().create(activity_vals)

                    self.env.cr.commit()

                except Exception as error:
                    # 🔥 THIS IS WHAT FIXES YOUR ISSUE
                    self.env.cr.rollback()

                    _logger.exception("Order import crashed for queue line %s", line.id)

                    line.state = 'failed'

                    self.env['woocommerce.log.line'].generate_woocommerce_process_line('order', 'import', instance_id,
                                                                                       str(error), False,
                                                                                       line.order_data_to_process,
                                                                                       log_id, True)
                    activity_vals = {
                        'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
                        'res_model_id': self.env['ir.model']._get_id(order_data_queue._name),
                        'res_id': order_data_queue.id,
                        'summary': "WooCommerce Order Queue Process Error!",
                        'note': f"Order import crashed for queue line {line.id} - {error}",
                        'user_id': instance_id.responsible_user_id.id if instance_id.responsible_user_id else self.env.user.id
                    }
                    self.env['mail.activity'].sudo().create(activity_vals)
                    self.env.cr.commit()

            order_data_queue.woocommerce_log_id = log_id.id
            log_id.woocommerce_operation_message = 'Process Has Been Finished'

            if not log_id.woocommerce_operation_line_ids:
                log_id.unlink()

    def cron_import_cancelled_order(self, instance_id):
        """cron to import cancelled order from woocommerce"""
        instance = self.env['woocommerce.instance.integration'].browse(instance_id)
        _logger.info("Importing CANCELLED WooCommerce orders: %s", instance.name)
        return self.with_context(cancelled=True).import_order_from_woocommerce_to_odoo(instance)

    def cron_import_order(self, instance_id):
        """cron to import order from woocommerce"""
        instance = self.env['woocommerce.instance.integration'].browse(instance_id)
        _logger.info("Importing Woocommerce orders: %s", instance.name)
        return self.import_order_from_woocommerce_to_odoo(instance)


class WoocommerceOrderDataQueueLine(models.Model):
    _name = 'woocommerce.order.data.queue.line'
    _description = "Woocommerce Order Data Queue Line"
    _rec_name = 'woocommerce_order_queue_id'

    name = fields.Char(string='Name')
    woocommerce_order_queue_id = fields.Many2one('woocommerce.order.data.queue', string='Order Data Queue')

    instance_id = fields.Many2one('woocommerce.instance.integration', string='Instance', help='Select Instance Id')
    order_data_id = fields.Char(string="Order Data ID", help='This is the Order Id of Woocommerce Order')
    state = fields.Selection(
        [('draft', 'Draft'), ('partially_completed', 'Partially Completed'),
         ('completed', 'Completed'), ('failed', 'Failed')], tracking=True,
        default='draft')
    order_data_to_process = fields.Text(string="Order Data")
    sale_order_id = fields.Many2one('sale.order', string="Sale Order")

    def create_woocommerce_order_queue_line(self, woocommerce_order_dict, state, instance_id,
                                            queue_id):
        order_queue_line_id = self.create({
            'order_data_id': woocommerce_order_dict.get('id'),
            'state': state,
            'order_data_to_process': pprint.pformat(woocommerce_order_dict),
            'instance_id': instance_id.id,
            'woocommerce_order_queue_id': queue_id.id
        })
        return order_queue_line_id
