"""Odoo model: shopify.log.line. All connector implementations are maintained here."""
from ..graphql.diagnostics import formatted
from odoo.exceptions import AccessError
from odoo import models, fields, api

class ProcessDetailsLine(models.Model):
    _name = 'shopify.log.line'
    _rec_name = 'shopify_operation_id'
    _description = 'Process Details Line'

    _order = 'id DESC'

    shopify_operation_id = fields.Many2one('shopify.log', string='Process')
    shopify_operation_name = fields.Selection(selection=[('gateway', 'Gateway'),
                                                         ('product', 'Product'),
                                                         ('location', 'location'),
                                                         ('customer', 'Customer'),
                                                         ('product_attribute', 'Product Attribute'),
                                                         ('product_variant', 'Product Variant'),
                                                         ('order', 'Order'),
                                                         ('inventory', 'Inventory')],
                                              string="Process Name")
    shopify_operation_type = fields.Selection([('export', 'Export'),
                                               ('import', 'Import'),
                                               ('update', 'Update'),
                                               ('delete', 'Cancel / Delete')], string="Process Type")
    company_id = fields.Many2one("res.company", "Company", default=lambda self: self.env.user.company_id)
    instance_id = fields.Many2one('shopify.instance.integration', string='Instance',
                                  help='Select Instance Id')
    process_request_message = fields.Text("Request Data", groups="base.group_system")
    process_response_message = fields.Text("Response Data", groups="base.group_system")
    diagnostic_details = fields.Text(groups="base.group_system")
    diagnostic_source_model = fields.Char(index=True)
    diagnostic_source_id = fields.Integer(index=True)
    diagnostic_operation = fields.Char(index=True)
    diagnostic_http_status = fields.Integer()
    diagnostic_attempt = fields.Integer()
    diagnostic_duration_ms = fields.Float()
    diagnostic_correlation_id = fields.Char(index=True)
    fault_operation = fields.Boolean("Fault Process", default=False)
    shopify_operation_message = fields.Char("Message")
    create_date = fields.Datetime(string='Created on')
    product_queue_line = fields.Many2one('product.data.queue.line')

    @api.model_create_multi
    def create(self, vals_list):
        """Derive company from the actual store or parent log."""
        for vals in vals_list:
            if type(vals) == dict:
                shopify_operation_id = vals.get('shopify_operation_id')
                operation = shopify_operation_id and self.env['shopify.log'].browse(shopify_operation_id) or False
                instance = self.env['shopify.instance.integration'].browse(vals.get('instance_id')).exists()
                company_id = operation.company_id.id if operation else instance.company_id.id if instance else self.env.company.id
                vals.update({'company_id': company_id})
        return super(ProcessDetailsLine, self).create(vals_list)

    def generate_shopify_process_line(self, shopify_operation_name, shopify_operation_type, instance,
                                      shopify_operation_message, process_request_message, process_response_message,
                                      log_id, fault_operation=False):
        """
        From this method shopify log line's record will create.
        """
        instance.check_access('read')
        if instance.company_id not in self.env.companies or (log_id and log_id.instance_id != instance):
            raise AccessError('Log instance/company mismatch.')
        secrets = (instance.shopify_pwd, instance.shopify_secret_key)
        vals = {
            'shopify_operation_name': shopify_operation_name,
            'shopify_operation_type': shopify_operation_type,
            'instance_id': instance.id,
            'shopify_operation_message': shopify_operation_message,
            'process_request_message': formatted(process_request_message,secrets) if process_request_message else False,
            'process_response_message': formatted(process_response_message,secrets) if process_response_message else False,
            'shopify_operation_id': log_id and log_id.id,
            'fault_operation': fault_operation
        }
        if self._context.get('for_variant_line'):
            vals.update({
                'product_queue_line': self._context.get('for_variant_line').id
            })

        return self.sudo().create(vals)


class ShopifyLogLineGraphQLQueue(models.Model):
    _inherit = 'shopify.log.line'

    graphql_customer_queue_line_id = fields.Many2one('customer.data.queue.line', index=True)
    graphql_order_queue_line_id = fields.Many2one('order.data.queue.line', index=True)
