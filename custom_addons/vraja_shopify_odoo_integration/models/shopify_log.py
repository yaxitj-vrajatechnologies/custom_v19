"""Odoo model: shopify.log. All connector implementations are maintained here."""
from odoo import models, fields, api

class ProcessDetail(models.Model):
    _name = 'shopify.log'
    _inherit = ['mail.thread']
    _description = 'Process Detail'
    _order = 'id DESC'

    name = fields.Char(string='Name')
    shopify_operation_name = fields.Selection(selection=[('gateway', 'Gateway'),
                                                         ('product', 'Product'),
                                                         ('customer', 'Customer'),
                                                         ('location', 'location'),
                                                         ('product_attribute', 'Product Attribute'),
                                                         ('product_variant', 'Product Variant'),
                                                         ('order', 'Order'),
                                                         ('inventory', 'Inventory'),
                                                         ('order_status', 'Order Status')],
                                              string="Process Name")
    shopify_operation_type = fields.Selection(selection=[('export', 'Export'),
                                                         ('import', 'Import'),
                                                         ('update', 'Update'),
                                                         ('delete', 'Cancel / Delete')], string="Process Type")
    company_id = fields.Many2one('res.company', string='Company', default=lambda self: self.env.user.company_id)
    instance_id = fields.Many2one('shopify.instance.integration', string='Instance',
                                  help='Select Instance Id')
    shopify_operation_line_ids = fields.One2many("shopify.log.line", "shopify_operation_id",
                                                 string="Operation")
    shopify_operation_message = fields.Char(string="Message")
    create_date = fields.Datetime(string='Created on')

    @api.model_create_multi
    def create(self, vals_list):
        """
        In this method auto generated sequence added in log name.
        """
        for vals in vals_list:
            sequence = self.env.ref("vraja_shopify_odoo_integration.seq_shopify_log")
            name = sequence and sequence.next_by_id() or '/'
            instance = self.env['shopify.instance.integration'].browse(vals.get('instance_id')).exists()
            company_id = instance.company_id.id if instance else vals.get('company_id') or self.env.company.id
            if type(vals) == dict:
                vals.update({'name': name, 'company_id': company_id})
        return super(ProcessDetail, self).create(vals_list)

    def unlink(self):
        """
        This method is used for unlink appropriate log and logline both from both log model
        """
        for selected_main_log in self:
            if selected_main_log.shopify_operation_line_ids:
                selected_main_log.shopify_operation_line_ids.unlink()
        return super(ProcessDetail, self).unlink()

    def generate_shopify_logs(self, shopify_operation_name, shopify_operation_type, instance,
                              shopify_operation_message):
        """
        From this method shopify log's record will create.
        """
        log_id = self.create({
            'shopify_operation_name': shopify_operation_name,
            'shopify_operation_type': shopify_operation_type,
            'instance_id': instance.id,
            'shopify_operation_message': shopify_operation_message
        })
        return log_id
