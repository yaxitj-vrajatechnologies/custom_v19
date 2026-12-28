"""Odoo model: shopify.instance.integration. All connector implementations are maintained here."""
from ..graphql.alerts import report
import json
import logging
import requests
from odoo import models, fields, _, api
from .. import shopify
from datetime import datetime, timedelta
from ..shopify.pyactiveresource.connection import ForbiddenAccess, ClientError
from odoo.exceptions import UserError, ValidationError
from ..graphql.queue_helpers import _ShopDetails, _enqueue
from ..graphql.client import Client, GraphQLError, legacy_id, shop_host

_logger = logging.getLogger("Shopify: ")

_logger_queue = logging.getLogger(__name__)


class ShopifyInstanceIntegrations(models.Model):
    _name = 'shopify.instance.integration'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Shopify Instance Integration'

    name = fields.Char(string='Name', help='Enter Instance Name', copy=False, tracking=True)
    active = fields.Boolean(string='Active', copy=False, tracking=True, default=True)
    company_id = fields.Many2one('res.company', string='Company', help='Select Company',
                                 copy=False, tracking=True, default=lambda self: self.env.user.company_id)
    warehouse_id = fields.Many2one('stock.warehouse', string='Warehouse', help='Select Warehouse',
                                   copy=False, tracking=True)
    shopify_store_time_zone = fields.Char(string='Shopify Store Time Zone',
                                          help='This field used to import order process', copy=False)
    last_order_synced_date = fields.Datetime(string="Last Order Synced Date", copy=False, tracking=True)
    last_product_synced_date = fields.Datetime(string="Last Product Synced Date", copy=False, tracking=True)
    last_synced_customer_date = fields.Datetime(string='Last Customer Synced Date', copy=False, tracking=True)
    last_synced_inventory_date = fields.Datetime(string='Last Inventory Synced Date', copy=False, tracking=True)
    shopify_url = fields.Char(string='Shopify Url', help='Enter Shopify Url', copy=False, tracking=True)
    shopify_api_key = fields.Char(string='Shopify Client ID', help='Enter Shopify Client ID', copy=False, tracking=True)
    shopify_pwd = fields.Char(string='Shopify Token', help='Shopify Token', copy=False, tracking=True)
    shopify_secret_key = fields.Char(string='Shopify Secret Key', help='Enter Shopify Secret Key', copy=False,
                                     tracking=True)
    price_list_id = fields.Many2one('product.pricelist', string="Price List", copy=False, tracking=True)
    shopify_default_pos_customer_id = fields.Many2one('res.partner', string='Shopify Default POS Customer',
                                                      domain="[('customer_rank','>', 0)]",
                                                      help="If customer is not found in POS Orders then set this customer.")
    image = fields.Binary(string="Image", help="Select Image.")
    create_product_if_not_found = fields.Boolean('Create Product in Odoo if not matched.', default=False)
    is_sync_images = fields.Boolean("Sync Product Images?",
                                    help="If true then Images will be sync at the time of Import Products.",
                                    default=False)

    shopify_discount_product_id = fields.Many2one('product.product', string="Shopify Discount Product",
                                                  copy=False, tracking=True, default=lambda self: self.env.ref(
            'vraja_shopify_odoo_integration.discount_product', False),
                                                  help="this product will be considered as a discount product for add \n"
                                                       "sale order line with discount value")
    shopify_gift_product_id = fields.Many2one('product.product', string="Shopify Gift Product",
                                              copy=False, tracking=True,
                                              default=lambda self: self.env.ref(
                                                  'vraja_shopify_odoo_integration.gift_card_product', False),
                                              help="this product will be considered as a gift product for add \n"
                                                   "sale order line")
    shopify_shipping_product_id = fields.Many2one('product.product', string="Shopify Shipping Product",
                                                  copy=False, tracking=True,
                                                  default=lambda self: self.env.ref(
                                                      'vraja_shopify_odoo_integration.shipping_product', False),
                                                  help="this product will be considered as a Shipping product for add \n"
                                                       "sale order line")
    shopify_custom_product_id = fields.Many2one('product.product', string='Custom Product',
                                                default=lambda self: self.env.ref(
                                                    'vraja_shopify_odoo_integration.custom_line_product', False),
                                                help="This product will be included in Shopify orders that contain custom items during the import process.")
    shopify_custom_storable_product_id = fields.Many2one('product.product', string='Custom Storable Product',
                                                         default=lambda self: self.env.ref(
                                                             'vraja_shopify_odoo_integration.shopify_custom_storable_line_product',
                                                             False),
                                                         help="This product will be included in Shopify orders containing custom fulfillable items during the import process.")
    shopify_duties_product_id = fields.Many2one('product.product', string='Duties Product',
                                                domain=[('type', '=', 'service')],
                                                default=lambda self: self.env.ref(
                                                    'vraja_shopify_odoo_integration.shopify_duties_product', False),
                                                help="This product will be imported along with Shopify Duties order lines, restricted to Service type products.")

    apply_tax_in_order = fields.Selection(
        [("odoo_tax", "Odoo Default Tax Behaviour"), ("create_shopify_tax",
                                                      "Create new tax If Not Found")], default='odoo_tax',
        copy=False, help=""" For Shopify Orders :- \n
                        1) Odoo Default Tax Behaviour - The Taxes will be set based on Odoo's
                                     default functional behaviour i.e. based on Odoo's Tax and Fiscal Position configurations. \n
                        2) Create New Tax If Not Found - System will search the tax data received 
                        from Shopify in Odoo, will create a new one if it fails in finding it.""")

    auto_fulfilled_gif_card_order = fields.Boolean(string='Auto Fulfilled Gift Card Order', default=True, tracking=True)
    notify_customer = fields.Boolean(string='Notify Customer Once Update Order Status', default=False, tracking=True)
    webhook_ids = fields.One2many("shopify.webhook", "instance_id", "Webhooks")
    shopify_invoice_instance_id = fields.Many2one('shopify.instance.integration', string="Instance", copy=False)

    def prepare_shopify_shop_url(self, host, api_key, password):
        """
        This method is used to prepare a shop URL.
        """
        if host:
            shop = host.split("//")
            if len(shop) == 2:
                shop[0] = 'https:' if shop[0] == 'http:' else shop[0]
                shop_url = shop[0] + "//" + api_key + ":" + password + "@" + shop[1] + "/admin/api/2025-07"
            else:
                shop_url = "https://" + api_key + ":" + password + "@" + shop[0] + "/admin/api/2025-07"
            return shop_url
        else:
            raise UserError("Shopify instance credential details missing/invalid.")

    def get_shopify_access_token(self,instance_id):
        '''
        This method is used to generate a shopify token.
        '''
        instance_record = self.env['shopify.instance.integration'].browse(instance_id)
        url = f"{instance_record.shopify_url}/admin/oauth/access_token"

        payload = {
            "client_id": instance_record.shopify_api_key,
            "client_secret": instance_record.shopify_secret_key,
            "grant_type": "client_credentials"
        }

        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json"
        }
        try:
            response = requests.post(url, data=payload, headers=headers)
            if response.status_code == 200:
                response_data = response.json()

                access_token = response_data.get('access_token')
                if not access_token:
                    raise UserError(_("Shopify did not return an access token. Response: %s") % response.text)

                instance_record.shopify_pwd = access_token
                message = _("Shopify token retrieved successfully!")
                return {
                    'effect': {
                        'fadeout': 'slow',
                        'message': message,
                        'img_url': '/web/static/img/smile.svg',
                        'type': 'rainbow_man',
                    }
                }
            else:
                raise UserError(_(
                    "Failed to generate Shopify access token.\n"
                    "Status Code: %s\n"
                    "Response: %s"
                ) % (response.status_code, response.text))
        except Exception as e:
            raise ValidationError(e)

    def fetch_shopify_access_token(self):
        '''
        This method is used to fetch a shopify access token.
        '''
        self.get_shopify_access_token(self.id)

    def connect_in_shopify(self):
        """
        This method used to connect with Odoo to Shopify.
        """
        api_key = self.shopify_api_key
        password = self.shopify_pwd
        shop_url = self.prepare_shopify_shop_url(self.shopify_url, api_key, password)
        shopify.ShopifyResource.set_site(shop_url)
        return True

    def test_shopify_connection(self):
        """
        This method is used to check connection for shopify.
        """
        self.connect_in_shopify()
        try:
            shop_id = shopify.Shop.current()
            return shop_id
        except ForbiddenAccess as error:
            if error.response.body:
                errors = json.loads(error.response.body.decode())
                raise UserError(_("%s\n%s\n%s" % (error.response.code, error.response.msg, errors.get("errors"))))
        except ClientError as error:
            if error.response.body:
                errors = json.loads(error.response.body.decode())
                raise UserError(_("%s\n%s\n%s" % (error.response.code, error.response.msg, errors.get("errors"))))
        except Exception as e:
            raise ValidationError(e)

    def action_test_connection(self):
        """
        This method is used to test connection for shopify with & it import payment gateway, set financial status
        & payment gateway.
        """
        shopify_location_object = self.env["shopify.location"]
        payment_gateway_object = self.env["shopify.payment.gateway"]
        financial_status_object = self.env["shopify.financial.status.configuration"]
        shop_id = self.test_shopify_connection()
        self.get_shopify_access_token(self.id)
        shop_detail = shop_id.to_dict()
        self.write({"shopify_store_time_zone": shop_detail.get("iana_timezone")})

        shopify_location_object.import_shopify_locations(self)
        payment_gateway_object.import_payment_gateway(self)
        financial_status_object.create_shopify_financial_status(self, "paid")

        self.create_order_queue_of_shopify_order_in_odoo_using_cron()
        self.create_order_queue_of_shopify_shipped_order_in_odoo_using_cron()
        self.create_order_queue_of_shopify_cancel_order_in_odoo_using_cron()
        self.setup_shopify_update_order_status_cron()
        self.setup_shopify_export_stock_cron()
        self.create_shopify_authentication_token_cron()

        default_location_id = shop_detail.get('primary_location_id')
        default_location = default_location_id and shopify_location_object.search(
            [('shopify_location_id', '=', default_location_id), ('instance_id', '=', self.id)]) or False
        if default_location:
            default_location.write({'is_primary_location': True})

        message = _("Connection Test Succeeded!")
        return {
            'effect': {
                'fadeout': 'slow',
                'message': message,
                'img_url': '/web/static/img/smile.svg',
                'type': 'rainbow_man',
            }
        }

    def set_default_pos_customer_for_shopify(self):
        if not self.shopify_default_pos_customer_id:
            partner_obj = self.env['res.partner']
            pos_customer_id = partner_obj.search(
                [('name', '=', 'Shopify POS Customer ({})'.format(self.name)), ('customer_rank', '>', 0)])
            if not pos_customer_id:
                partner_vals = {'name': 'Shopify POS Customer ({})'.format(self.name), 'customer_rank': 1}
                pos_customer_id = partner_obj.create(partner_vals)
            self.shopify_default_pos_customer_id = pos_customer_id.id
        return True

    @api.model_create_multi
    def create(self, vals):
        """
        In this method auto generated cron added at the time of instance creation.
        """
        instance = super(ShopifyInstanceIntegrations, self).create(vals)
        instance.get_shopify_access_token(instance.id)
        instance.action_test_connection()
        # instance.create_order_queue_of_shopify_order_in_odoo_using_cron()
        # instance.create_order_queue_of_shopify_cancel_order_in_odoo_using_cron()
        # instance.setup_shopify_update_order_status_cron()
        # instance.setup_shopify_export_stock_cron()
        instance.set_default_pos_customer_for_shopify()
        return instance

    def write(self, vals):
        """
        In this method check connection if in credentials any change.
        """
        res = super(ShopifyInstanceIntegrations, self).write(vals)
        self.test_shopify_connection()
        self.set_default_pos_customer_for_shopify()
        return res

    def action_shopify_open_instance_view_form(self):
        form_id = self.sudo().env.ref('vraja_shopify_odoo_integration.shopify_instance_integration_form')
        action = {
            'name': _('Shopify Instance'),
            'view_id': False,
            'res_model': 'shopify.instance.integration',
            'context': self._context,
            'view_mode': 'form',
            'res_id': self.id,
            'views': [(form_id.id, 'form')],
            'type': 'ir.actions.act_window',
        }
        return action

    def get_stock_updates(self):
        """
        This method is used to fetch odoo product in which last stock updated in last 3 hours.
        """
        to_date = datetime.now()
        date = to_date - timedelta(hours=3)
        query = """SELECT product_id FROM stock_move WHERE date >= %s AND
                   state IN ('partially_available', 'assigned', 'done')"""
        self.env.cr.execute(query, (date,))
        result = self.env.cr.fetchall()
        return [item[0] for item in result]

    def prepare_export_stock_data_for_shopify(self, instance):
        """
        This method if used to prepare export stock data for shopify
        """
        instance_id = self.env['shopify.instance.integration'].browse(instance)
        prepare_export_stock_data_message = []
        log_id = self.env['shopify.log'].generate_shopify_logs(shopify_operation_name='inventory',
                                                               shopify_operation_type='export',
                                                               instance=instance_id,
                                                               shopify_operation_message='Process Started')

        # Fetch odoo product in which last stock updated in last 3 hours.
        updated_odoo_product_ids = self.get_stock_updates()
        if not updated_odoo_product_ids:
            return True
        _logger.info("Odoo Products List => {}".format(updated_odoo_product_ids))

        # Fetch current instance product listing items
        product_query = """SELECT product_id,inventory_item_id
                        FROM shopify_product_listing_item
                        WHERE product_id IN %s AND shopify_instance_id = %s"""
        self.env.cr.execute(product_query, (tuple(updated_odoo_product_ids), (str(instance_id.id))))
        shopify_product_listing_items = self.env.cr.fetchall()

        # Extract product_id and inventory_item_id from the first query result
        inventory_item_mapping = {t[0]: t[1] for t in shopify_product_listing_items}
        _logger.info("Inventory Item mapping => {}".format(inventory_item_mapping))

        location_ids = self.env["shopify.location"].search([("instance_id", "=", instance_id.id)])
        if not location_ids:
            message = "Location not found for instance %s while update stock" % instance_id.name
            self.env['shopify.log.line'].generate_shopify_process_line('inventory', 'export', instance, message,
                                                                       False, message, log_id, True)
            _logger.info(message)
            self._cr.commit()
            return False

        for location_id in location_ids:
            shopify_location_warehouse = location_id.export_stock_warehouse_ids or False
            if not shopify_location_warehouse:
                message = "No Warehouse found for Export Stock in Shopify Location: %s" % location_id.name
                prepare_export_stock_data_message.append(message)
                continue

            final_product_ids = self.env['product.product'].with_context(
                warehouse=shopify_location_warehouse.ids).browse(
                list(tuple(inventory_item_mapping.keys())))

            queue_line_data = []
            for product in final_product_ids:
                if inventory_item_mapping.get(product.id):
                    actual_stock = getattr(product, 'free_qty')
                    shopify_product_listing_item = self.env['shopify.product.listing.item'].search(
                        [('inventory_item_id', '=', inventory_item_mapping.get(product.id))])
                    quantity = self.calculate_qty_for_export_stock(actual_stock, shopify_product_listing_item)
                    inventory_data_to_process_vals = {
                        'inventory_item_id': int(inventory_item_mapping.get(product.id)),
                        'location_id': int(location_id.shopify_location_id),
                        'available': quantity
                    }
                    vals = {
                        'product_id': product.id,
                        'inventory_data_to_process': inventory_data_to_process_vals,
                    }
                    queue_line_data.append(vals)
            if queue_line_data:
                self.env['inventory.data.queue'].create_shopify_inventory_queue_job(instance_id, location_id,
                                                                                    queue_line_data, log_id)
        if len(prepare_export_stock_data_message) > 0:
            self.env['shopify.log.line'].generate_shopify_process_line('inventory', 'import', instance_id,
                                                                       prepare_export_stock_data_message, False,
                                                                       prepare_export_stock_data_message,
                                                                       log_id, True)
            _logger.info(prepare_export_stock_data_message)
            self._cr.commit()
            return True
        log_id.shopify_operation_message = 'Process Has Been Finished'
        if not log_id.shopify_operation_line_ids:
            log_id.unlink()
        return True

    def create_cron_for_automation_task(self, cron_name, model_name, code_method, interval_number=10,
                                        interval_type='minutes', nextcall_timegap_minutes=10):
        """
        This method is used for create cron record.
        """
        self.env['ir.cron'].create({
            'name': cron_name,
            'model_id': self.env['ir.model'].search([('model', '=', model_name)]).id,
            'state': 'code',
            'code': code_method,
            'interval_number': interval_number,
            'interval_type': interval_type,
            'nextcall': datetime.now() + timedelta(minutes=nextcall_timegap_minutes),
            'shopify_instance': self.id
        })
        return True

    def search_picking_to_update_status_in_shopify(self, instance):
        SQL = """SELECT id FROM stock_picking 
                    WHERE instance_id = """ + str(instance.id) + """
                    AND updated_status_in_shopify = false
                    AND state = 'done'
                    And location_dest_id in (select id from stock_location where usage = 'customer')
                    AND is_shopify_delivery_order = true
                    AND is_order_cancelled_in_shopify = false
                    AND is_shopify_error = false
                    order by date
                    limit 300"""
        self.env.cr.execute(SQL)
        picking_ids = [a for (a,) in self.env.cr.fetchall()]
        picking_objs = self.env["stock.picking"].browse(picking_ids)
        return picking_objs

    def update_order_status_cron_action(self, instance):
        """
        Update order status cron process
        """
        instance_id = self.env['shopify.instance.integration'].browse(instance)
        shopify_log_id = self.env['shopify.log'].generate_shopify_logs(shopify_operation_name='order_status',
                                                                       shopify_operation_type='export',
                                                                       instance=instance_id,
                                                                       shopify_operation_message='Process Started')
        instance_id.connect_in_shopify()
        picking_objs = self.search_picking_to_update_status_in_shopify(instance_id)
        for pick in picking_objs:
            self.env['sale.order'].update_order_status_in_shopify(shopify_instance=instance_id, picking_ids=pick,
                                                                  log_id=shopify_log_id)
        shopify_log_id.shopify_operation_message = 'Process Has Been Finished'
        if not shopify_log_id.shopify_operation_line_ids:
            shopify_log_id.unlink()

    def setup_shopify_update_order_status_cron(self):
        """
        From this method update order status cron creation process declared.
        """
        code_method = 'model.update_order_status_cron_action({0})'.format(self.id)
        existing_cron = self.env['ir.cron'].search([('code', '=', code_method), ('active', 'in', [True, False])])
        if existing_cron:
            return True
        cron_name = "Shopify: [{0}] Update Order Status in Shopify".format(self.name)
        model_name = 'shopify.instance.integration'
        # code_method = 'model.update_order_status_cron_action({0})'.format(self.id)
        self.create_cron_for_automation_task(cron_name, model_name, code_method,
                                             interval_type='minutes', interval_number=30,
                                             nextcall_timegap_minutes=20)
        return True

    def shopify_unlink_old_records_cron(self):
        """
        This method is used when unlink old records cron will execute and logs more than 30 days old will be deleted.
        """
        today_date = datetime.now().date()
        month_ago = today_date - timedelta(days=30)
        shopify_log_date = self.env['shopify.log'].search([]).filtered(lambda x: x.create_date.date() < month_ago)
        if shopify_log_date:
            shopify_log_date.unlink()
        order_data_queue = self.env['order.data.queue'].search([]).filtered(lambda x: x.create_date.date() < month_ago)
        if order_data_queue:
            order_data_queue.unlink()
        inventory_data_queue = self.env['inventory.data.queue'].search([]).filtered(
            lambda x: x.create_date.date() < month_ago)
        if inventory_data_queue:
            inventory_data_queue.unlink()

    def setup_shopify_export_stock_cron(self):
        """
        From this method export stock cron creation process declared.
        """
        code_method = 'model.prepare_export_stock_data_for_shopify({0})'.format(self.id)
        existing_cron = self.env['ir.cron'].search([('code', '=', code_method), ('active', 'in', [True, False])])
        if existing_cron:
            return True
        cron_name = "Shopify: [{0}] Prepare export stock data for Shopify".format(self.name)
        model_name = 'shopify.instance.integration'
        # code_method = 'model.prepare_export_stock_data_for_shopify({0})'.format(self.id)
        self.create_cron_for_automation_task(cron_name, model_name, code_method,
                                             interval_type='minutes', interval_number=40,
                                             nextcall_timegap_minutes=20)
        return True

    def create_shopify_authentication_token_cron(self):
        """
        From this method Authentication cron creation process declared.
        """
        code_method = 'model.get_shopify_access_token({0})'.format(self.id)
        existing_cron = self.env['ir.cron'].search([('code', '=', code_method), ('active', 'in', [True, False])])
        if existing_cron:
            return True
        cron_name = "Shopify: [%s] Generate Authentication Token" % self.name
        model_name = 'shopify.instance.integration'
        self.create_cron_for_automation_task(cron_name, model_name, code_method,
                                             interval_type='hours', interval_number=20,
                                             nextcall_timegap_minutes=10)
        return True

    def create_order_queue_of_shopify_order_in_odoo_using_cron(self):
        """
        From this method create order queue for regular order cron creation process declared.
        """
        code_method = 'model.auto_import_order_from_shopify_using_cron({0})'.format(self.id)
        existing_cron = self.env['ir.cron'].search([('code', '=', code_method), ('active', 'in', [True, False])])
        if existing_cron:
            return True
        cron_name = "Shopify: [{0}] Prepare Queue Of Order From Shopify To Odoo".format(self.name)
        model_name = 'order.data.queue'
        # code_method = 'model.auto_import_order_from_shopify_using_cron({0})'.format(self.id)
        self.create_cron_for_automation_task(cron_name, model_name, code_method,
                                             interval_type='minutes', interval_number=30,
                                             nextcall_timegap_minutes=20)
        return True

    def create_order_queue_of_shopify_shipped_order_in_odoo_using_cron(self):
        """
        From this method create order queue for regular order cron creation process declared.
        """
        code_method = 'model.auto_import_shipped_order_from_shopify_using_cron({0})'.format(self.id)
        existing_cron = self.env['ir.cron'].search([('code', '=', code_method), ('active', 'in', [True, False])])
        if existing_cron:
            return True
        cron_name = "Shopify: [{0}] Prepare Queue Of Shipped Order From Shopify To Odoo".format(self.name)
        model_name = 'order.data.queue'
        # code_method = 'model.auto_import_order_from_shopify_using_cron({0})'.format(self.id)
        self.create_cron_for_automation_task(cron_name, model_name, code_method,
                                             interval_type='minutes', interval_number=30,
                                             nextcall_timegap_minutes=20)
        return True

    def create_order_queue_of_shopify_cancel_order_in_odoo_using_cron(self):
        """
        From this method create order queue for cancel order cron creation process declared.
        """
        code_method = 'model.auto_import_cancel_order_from_shopify_using_cron({0})'.format(self.id)
        existing_cron = self.env['ir.cron'].search([('code', '=', code_method), ('active', 'in', [True, False])])
        if existing_cron:
            return True
        cron_name = "Shopify: [{0}] Prepare Queue Of Cancel Order From Shopify To Odoo".format(self.name)
        model_name = 'order.data.queue'
        # code_method = 'model.auto_import_cancel_order_from_shopify_using_cron({0})'.format(self.id)
        self.create_cron_for_automation_task(cron_name, model_name, code_method,
                                             interval_type='minutes', interval_number=30,
                                             nextcall_timegap_minutes=20)
        return True

    def unlink(self):
        cron_records = self.env['ir.cron'].search([('shopify_instance', 'in', self.ids)])
        if cron_records:
            cron_records.unlink()
        return super(ShopifyInstanceIntegrations, self).unlink()

    def calculate_qty_for_export_stock(self, product_stock, shopify_product):
        """
        From this method used to find qty base on the configuration of Shopify Listing Item.
        """
        quantity = product_stock
        if shopify_product.stock_type == 'fix':
            if shopify_product.stock_value < quantity:
                quantity = shopify_product.stock_value
        elif shopify_product.stock_type == 'percentage':
            percentage_stock = int((quantity * shopify_product.stock_value) / 100.0)
            if percentage_stock < quantity:
                quantity = percentage_stock

        return quantity


class ShopifyInstanceIntegrationGraphQLQueue(models.Model):
    _inherit = 'shopify.instance.integration'

    graphql_api_version = fields.Char(default='2026-10', required=True,
                                      help='Supported Shopify Admin GraphQL API release (YYYY-MM).')
    graphql_page_size = fields.Integer(default=25, help='GraphQL nodes per page, between 1 and 100.')
    graphql_auto_products = fields.Boolean(help='Automatically fetch updated products.')
    graphql_auto_customers = fields.Boolean(help='Automatically fetch updated customers.')
    graphql_last_shipped_sync = fields.Datetime(copy=False, help='Independent checkpoint for legacy shipped orders.')
    graphql_partial_orders = fields.Boolean(help='Import outstanding quantities from partially fulfilled orders.')
    graphql_allow_test_orders = fields.Boolean(help='Include Shopify test orders.')

    # Credentials must not be copied to mail tracking during GraphQL authorization.
    shopify_pwd = fields.Char(tracking=False)
    shopify_secret_key = fields.Char(tracking=False)

    def _graphql_client(self):
        """Build a client scoped to this instance and its permitted company."""
        self.ensure_one()
        if not self.active or not self.company_id or self.company_id not in self.env.companies:
            raise UserError('Select an active Shopify instance in an allowed company.')
        try:
            return Client(self.shopify_url, self.shopify_pwd, self.graphql_api_version,
                          self.graphql_page_size or 25, audit=self._graphql_audit)
        except GraphQLError as error:
            raise UserError(str(error)) from None

    def test_shopify_connection(self):
        """Check existing token with GraphQL; initialize legacy context for unmigrated callers."""
        client = self._graphql_client()
        try:
            data = client.execute('query { shop { id name ianaTimezone } }')
        except GraphQLError as error:
            raise UserError(str(error)) from None
        self.connect_in_shopify()
        # Existing connection button expects a library object exposing to_dict().
        return _ShopDetails(data['shop'])

    def action_test_connection(self):
        """Test GraphQL scopes and bootstrap legacy setup without regenerating valid tokens."""
        self.ensure_one()
        client = self._graphql_client()
        try:
            data = client.execute('query { shop { id name ianaTimezone } currentAppInstallation { accessScopes { handle } } }')
            scopes = {item['handle'] for item in data['currentAppInstallation']['accessScopes']}
            missing = {scope for scope in ('read_products', 'read_customers', 'read_orders')
                       if scope not in scopes and scope.replace('read_', 'write_') not in scopes}
            if missing:
                raise GraphQLError('Missing Shopify scopes: ' + ', '.join(sorted(missing)))
        except GraphQLError as error:
            raise UserError(str(error)) from None
        self.write({'shopify_store_time_zone': data['shop']['ianaTimezone']})
        self.connect_in_shopify()
        if 'read_locations' in scopes or 'write_locations' in scopes:
            locations = self.env['shopify.location'].with_company(self.company_id)
            query = ('query($first: Int!, $after: String) { locations(first: $first, after: $after) '
                     '{ nodes { id name } pageInfo { hasNextPage endCursor } } }')
            for node in client.pages(query, ('locations',)):
                ref = legacy_id(node['id'])
                location = locations.search([('instance_id', '=', self.id), ('shopify_location_id', '=', ref)], limit=1)
                if location:
                    location.name = node['name']
                else:
                    locations.create({'instance_id': self.id, 'company_id': self.company_id.id,
                                      'shopify_location_id': ref, 'name': node['name']})
        # Preserve instance-specific cron initialization and the existing setup operations.
        self.create_order_queue_of_shopify_order_in_odoo_using_cron()
        self.create_order_queue_of_shopify_shipped_order_in_odoo_using_cron()
        self.create_order_queue_of_shopify_cancel_order_in_odoo_using_cron()
        self.setup_shopify_update_order_status_cron()
        self.setup_shopify_export_stock_cron()
        if self.shopify_api_key and self.shopify_secret_key:
            self.create_shopify_authentication_token_cron()
        return {'effect': {'fadeout': 'slow', 'message': 'GraphQL connection and core read scopes verified.',
                           'type': 'rainbow_man'}}

    def get_shopify_access_token(self, instance_id):
        """Preserve the original client credentials grant with safe transport and errors."""
        import requests
        instance = self.browse(instance_id).exists()
        instance.ensure_one()
        if instance.company_id not in self.env.companies:
            raise UserError('Shopify instance company is not allowed.')
        event = {'operation':'authentication','status':'no_response',
                 'request':{'grant_type':'client_credentials','credentials':'[omitted]'},'response':None}
        try:
            url = 'https://' + shop_host(instance.shopify_url) + '/admin/oauth/access_token'
            response = requests.post(url, data={'client_id': instance.shopify_api_key,
                                                'client_secret': instance.shopify_secret_key,
                                                'grant_type': 'client_credentials'},
                                     timeout=(10, 30), allow_redirects=False)
            event.update(http_status=response.status_code, status='success' if response.status_code==200 else 'http_failure',
                         response={'notice':'Authentication payload omitted to protect credentials.','http_status':response.status_code})
            if response.status_code != 200:
                raise GraphQLError('Shopify token request failed (HTTP %s).' % response.status_code)
            token = response.json().get('access_token')
            if not token:
                raise GraphQLError('Shopify returned no access token.')
        except (requests.RequestException, ValueError):
            raise UserError('Shopify token request failed.') from None
        except GraphQLError as error:
            raise UserError(str(error)) from None
        finally:
            instance._graphql_audit(event)
        instance.shopify_pwd = token
        return {'effect': {'fadeout': 'slow', 'message': 'Shopify token retrieved.', 'type': 'rainbow_man'}}

    def _graphql_lock(self):
        """Serialize fetch and processing per instance within the Odoo transaction."""
        self.ensure_one()
        self.env.cr.execute('SELECT pg_try_advisory_xact_lock(%s, %s)', (190619, self.id))
        return self.env.cr.fetchone()[0]

    def shopify_unlink_old_records_cron(self):
        """Preserve all synchronization history, including pending inventory lines."""
        # Retain processing history, including pending and failed inventory lines.
        return True

    @api.model
    def _cron_graphql_imports(self):
        """Run opt-in catalog/customer fetches independently by store."""
        for instance in self.search([]):
            for kind, enabled in [('product', instance.graphql_auto_products),
                                  ('customer', instance.graphql_auto_customers)]:
                if enabled:
                    try:
                        with self.env.cr.savepoint():
                            _enqueue(instance.with_company(instance.company_id), kind)
                        report(instance, kind + '_import', 'discovery')
                    except Exception as error:
                        report(instance, kind + '_import', 'discovery', str(error) if isinstance(error, GraphQLError) else type(error).__name__)
                        _logger_queue.warning('Shopify %s fetch failed for instance %s: %s',
                                        kind, instance.id, type(error).__name__)


class ShopifyInstanceIntegrationGraphQLExport(models.Model):
    _inherit = 'shopify.instance.integration'

    graphql_web_publication_ids = fields.Char(help='Comma-separated Shopify publication IDs for web channels.')
    graphql_pos_publication_ids = fields.Char(help='Comma-separated publication IDs for POS channels.')


class ShopifyInstanceIntegrationGraphQLStockExport(models.Model):
    _inherit = 'shopify.instance.integration'

    graphql_outbound_batch = fields.Integer(default=25, help='Maximum outbound jobs processed per store and cron.')
    graphql_share_stock = fields.Boolean(help='Explicitly allow overlapping stock sources; may cause overselling.')
    graphql_auto_inventory = fields.Boolean(help='Opt in to scheduled stock queue preparation.')
    graphql_last_inventory_item = fields.Integer(copy=False, help='Round-robin catalog cursor for scheduled inventory preparation.')

    def prepare_export_stock_data_for_shopify(self, instance):
        """Prepare a bounded, rotating inventory batch using existing queue models."""
        store = self.browse(instance).exists()
        if store and store.graphql_auto_inventory:
            store._graphql_queue_inventory(scheduled=True)
        return True

    def _graphql_queue_inventory(self, products=False, locations=False, scheduled=False):
        """Queue product/location pairs; actual stock is recalculated at execution."""
        self.ensure_one()
        self._graphql_client()
        if not self._graphql_lock():
            raise UserError('Shopify instance is busy, retry shortly.')
        location_model = self.env['shopify.location']
        locations = locations or location_model.search([('instance_id', '=', self.id),
                                                          ('graphql_export_enabled', '=', True), ('graphql_sync_direction', '=', 'export')])
        if not locations or any(rec.instance_id != self or not rec.graphql_export_enabled or rec.graphql_sync_direction != 'export' for rec in locations):
            raise UserError('Enable stock export on mapped Shopify locations first.')
        item_model = self.env['shopify.product.listing.item']
        domain = [('shopify_instance_id', '=', self.id), ('inventory_management', '=', 'shopify'),
                  ('exported_in_shopify', '=', True)]
        if products:
            domain.append(('product_id', 'in', products.ids))
        if scheduled:
            items = item_model.search(domain + [('id', '>', self.graphql_last_inventory_item)],
                                      limit=max(1, min(500, self.graphql_outbound_batch or 25)), order='id')
            if not items:
                self.graphql_last_inventory_item = 0
                return []
            self.graphql_last_inventory_item = items[-1].id
        else:
            items = item_model.search(domain)
        queue_model = self.env['inventory.data.queue']
        line_model = self.env['inventory.data.queue.line']
        result = []
        for location in locations:
            queue = queue_model.browse()
            count = 0
            for item in items:
                if line_model.search_count([('instance_id', '=', self.id), ('product_id', '=', item.product_id.id),
                    ('shopify_inventory_queue_id.shopify_location_id', '=', location.id), ('state', '=', 'draft')]):
                    continue
                if not queue or count == 50:
                    queue = queue_model.generate_shopify_inventory_queue(self, location)
                    result.append(queue.id)
                    count = 0
                line_model.create({'instance_id': self.id, 'product_id': item.product_id.id,
                                   'shopify_inventory_queue_id': queue.id,
                                   'inventory_data_to_process': '{"graphql": true}'})
                count += 1
        return result


class ShopifyInstanceIntegrationGraphQLFulfillment(models.Model):
    _inherit = 'shopify.instance.integration'

    def update_order_status_cron_action(self, instance):
        """Queue completed outbound customer deliveries; imported Shopify shipments are excluded."""
        store = self.browse(instance).exists()
        if not store or not store.active:
            return
        jobs = self.env['shopify.graphql.outbound.job']
        pickings = self.env['stock.picking'].search([
            ('instance_id', '=', store.id), ('state', '=', 'done'), ('location_dest_id.usage', '=', 'customer'),
            ('is_shopify_delivery_order', '=', True), ('updated_status_in_shopify', '=', False),
            ('graphql_imported_shipment', '=', False), ('sale_id.graphql_shipped_origin', '=', False),
            ('sale_id.sale_auto_workflow_id.graphql_export_fulfillment', '=', True)],
            limit=max(1, min(100, store.graphql_outbound_batch or 25)), order='id')
        for picking in pickings:
            jobs.enqueue(store, 'fulfillment', picking=picking)
        tracked = self.env['stock.picking'].search([
            ('instance_id', '=', store.id), ('state', '=', 'done'), ('updated_status_in_shopify', '=', True),
            ('shopify_fulfillment_id', '!=', False), ('carrier_tracking_ref', '!=', False),
            ('sale_id.graphql_shipped_origin', '=', False), ('graphql_imported_shipment', '=', False),
            ('sale_id.sale_auto_workflow_id.graphql_export_tracking', '=', True)],
            limit=max(1, min(100, store.graphql_outbound_batch or 25)), order='write_date desc')
        for picking in tracked:
            if picking.graphql_tracking_signature != picking._graphql_tracking_signature():
                jobs.enqueue(store, 'tracking', picking=picking)


class ShopifyInstanceIntegrationGraphQLAccounting(models.Model):
    _inherit = 'shopify.instance.integration'

    graphql_shipped_mode = fields.Selection([('historical', 'Historical: draft, no stock/accounting'),
                                             ('live', 'Live: configured automation')],
                                            default='historical', required=True)


class ShopifyInstanceIntegrationGraphQLRiskCancellation(models.Model):
    _inherit = 'shopify.instance.integration'

    graphql_auto_cancel = fields.Boolean(help='Fetch cancelled Shopify orders automatically.')
    graphql_cancel_orders = fields.Boolean(help='Cancel eligible quotations and unshipped orders automatically.')
    graphql_cancel_pending_delivery = fields.Boolean(help='Cancel outstanding delivery movements after cancellation.')
    graphql_cancel_draft_invoice = fields.Boolean(help='Cancel draft invoices for entirely unshipped cancelled orders.')
    graphql_historical_cancel = fields.Boolean(help='Create a historical cancelled order when no mapping exists.')
    graphql_cancel_refunds = fields.Boolean(help='Import related refunds separately after cancellation.')
    graphql_risk_policy = fields.Selection([
        ('disabled', 'Manual risk review only'), ('high', 'Hold high risk'),
        ('high_unknown', 'Hold high risk and unavailable'), ('medium_unknown', 'Hold medium/high and unavailable')],
        default='high_unknown', required=True)
    graphql_auto_refunds = fields.Boolean(help='Schedule refund discovery and import.')
    graphql_auto_returns = fields.Boolean(help='Schedule return discovery and import.')
    graphql_auto_payments = fields.Boolean(help='Schedule capture/transaction discovery; payment registration requires gateway authorization.')
    graphql_auto_risk = fields.Boolean(help='Schedule risk refresh of Shopify orders.')
    graphql_prepare_returns = fields.Boolean(help='Automatically prepare eligible draft stock returns; receiving stays manual.')
    graphql_prepare_credit = fields.Boolean(help='Automatically prepare credit notes from exact confirmed refund lines.')
    graphql_post_credit = fields.Boolean(help='Post matching credit notes automatically.')
    graphql_refund_payment = fields.Boolean(help='Register confirmed refund payments only if gateway also permits.')
    graphql_refund_adjustment_product_id = fields.Many2one('product.product', help='Service product for approved amount-only refunds.')
    graphql_return_location_id = fields.Many2one('stock.location', help='Explicit internal receiving location; otherwise use original delivery source.')


class ShopifyInstanceIntegrationGraphQLStockImport(models.Model):
    _inherit = 'shopify.instance.integration'

    graphql_auto_import_inventory = fields.Boolean(help='Schedule Shopify-owned inventory snapshot import.')


class ShopifyInstanceNotifications(models.Model):
    _inherit = 'shopify.instance.integration'

    graphql_alert_enabled = fields.Boolean(string='Enable failure alerts')
    graphql_alert_email = fields.Boolean(string='Send email notification')
    graphql_alert_odoo = fields.Boolean(string='Send Odoo notification')
    graphql_alert_activity = fields.Boolean(string='Create activity')
    graphql_alert_user_ids = fields.Many2many('res.users', 'shopify_alert_instance_user_rel', string='Responsible users')
    graphql_alert_recipients = fields.Char(string='Email recipients', help='Comma-separated email addresses; otherwise use responsible users.')
    graphql_alert_template_id = fields.Many2one('mail.template', string='Email template', domain="[('model', '=', 'shopify.failure.alert')]")
    graphql_alert_operation_ids = fields.Many2many('shopify.alert.operation', string='Alert operations', help='Leave empty to alert on all operations.')
    graphql_alert_attempts = fields.Integer(string='Alert after failed attempts', default=1)
    graphql_alert_frequency = fields.Selection([('immediate', 'Immediate (next alert cron)'), ('attempts', 'After configured attempts'),
        ('final', 'Final failure only'), ('summary', 'Consolidated summary')], default='immediate', required=True, string='Notification frequency')
    graphql_alert_recovery = fields.Boolean(string='Notify on recovery')
    graphql_refund_reconcile = fields.Boolean(default=True, string='Automatically reconcile refund')
    graphql_refund_approval = fields.Boolean(string='Require refund approval')
    graphql_return_approval = fields.Boolean(default=True, string='Require return approval')
    graphql_validate_returns = fields.Boolean(string='Automatically validate return picking')
    graphql_restock_returns = fields.Boolean(string='Automatically restock returned products')
    graphql_damaged_location_id = fields.Many2one('stock.location', string='Damaged / inspection location')

    def action_test_connection(self):
        """Persist authorization errors after the failed connection savepoint."""
        self.ensure_one()
        try:
            with self.env.cr.savepoint():
                result = super().action_test_connection()
        except Exception as error:
            if not self.graphql_alert_enabled:
                raise
            report(self, 'authorization', 'connection', str(error) if isinstance(error, (GraphQLError, UserError)) else type(error).__name__)
            return {'type': 'ir.actions.client', 'tag': 'display_notification', 'params': {
                'title': 'Shopify connection failed', 'message': 'Check credentials and alert history.', 'type': 'danger', 'sticky': True}}
        report(self, 'authorization', 'connection')
        return result

    def get_shopify_access_token(self, instance_id):
        """Report authorization grant failures without exposing credentials."""
        store = self.browse(instance_id).exists()
        try:
            with self.env.cr.savepoint():
                result = super().get_shopify_access_token(instance_id)
        except Exception as error:
            if not store or not store.graphql_alert_enabled:
                raise
            report(store, 'authorization', 'token', str(error) if isinstance(error, (GraphQLError, UserError)) else type(error).__name__)
            return {'type': 'ir.actions.client', 'tag': 'display_notification', 'params': {
                'title': 'Shopify token retrieval failed', 'message': 'Check alert history.', 'type': 'danger', 'sticky': True}}
        report(store, 'authorization', 'token')
        return result


    def prepare_export_stock_data_for_shopify(self, instance):
        """Report scheduled stock preparation failure separately from stock queue lines."""
        store = self.browse(instance).exists()
        return self._alert_scheduled(store, 'inventory_export', lambda: super(ShopifyInstanceNotifications, self).prepare_export_stock_data_for_shopify(instance))

    def update_order_status_cron_action(self, instance):
        """Report scheduled fulfillment queue preparation."""
        store = self.browse(instance).exists()
        return self._alert_scheduled(store, 'fulfillment', lambda: super(ShopifyInstanceNotifications, self).update_order_status_cron_action(instance))

    def _alert_scheduled(self, store, operation, callback):
        """Retain a durable alert for a failed scheduled task."""
        try:
            with self.env.cr.savepoint():
                result = callback()
        except Exception as exc:
            if not store or not store.graphql_alert_enabled:
                raise
            report(store, operation, 'discovery', str(exc) if isinstance(exc, GraphQLError) else type(exc).__name__)
            return False
        report(store, operation, 'discovery')
        return result


class ShopifyInstanceRetryConfiguration(models.Model):
    _inherit = 'shopify.instance.integration'

    retry_enabled = fields.Boolean(string='Enable automatic retry')
    retry_operation_ids = fields.Many2many('shopify.alert.operation', 'shopify_retry_operation_rel',
                                           string='Retry operations', help='Empty means all supported operations.')
    retry_max_attempts = fields.Integer(default=5, string='Maximum additional attempts')
    retry_strategy = fields.Selection([('fixed', 'Fixed interval'), ('exponential', 'Exponential backoff')],
                                      default='exponential', required=True)
    retry_initial_minutes = fields.Integer(default=5)
    retry_max_minutes = fields.Integer(default=60)
    retry_multiplier = fields.Float(default=2)
    retry_jitter = fields.Boolean(default=True)
    retry_batch_size = fields.Integer(default=50)
    retry_health_minutes = fields.Integer(default=5)
    retry_auto_recovery = fields.Boolean(default=True)
    retry_alert_exhaustion = fields.Boolean(default=True)
    retry_timeout_minutes = fields.Integer(default=30)
    retry_connection_state = fields.Selection([('available', 'Available'), ('unavailable', 'Unavailable'),
        ('throttled', 'Throttled'), ('authorization', 'Authorization required')], default='available', readonly=True)
    retry_health_at = fields.Datetime(readonly=True, copy=False)

    @api.constrains('retry_max_attempts', 'retry_initial_minutes', 'retry_max_minutes', 'retry_multiplier',
                    'retry_batch_size', 'retry_health_minutes', 'retry_timeout_minutes')
    def _check_retry_policy(self):
        """Validate limits to prevent unbounded workers or immediate retry loops."""
        import math
        for rec in self:
            if not (0 <= rec.retry_max_attempts <= 100 and 1 <= rec.retry_initial_minutes <= rec.retry_max_minutes <= 10080
                    and math.isfinite(rec.retry_multiplier) and 1 <= rec.retry_multiplier <= 10
                    and 1 <= rec.retry_batch_size <= 100 and 1 <= rec.retry_health_minutes <= 1440
                    and 1 <= rec.retry_timeout_minutes <= 1440):
                raise ValidationError('Invalid retry policy. Check limits, intervals and batch size.')

    def _graphql_client(self):
        """Pause API work while the retry circuit is open; health probes bypass it."""
        self.ensure_one()
        if self.retry_enabled and not self.env.context.get('shopify_retry_probe'):
            if self.retry_connection_state == 'authorization':
                raise GraphQLError('Shopify authorization requires correction.', 'authorization')
            if self.retry_connection_state in ('unavailable', 'throttled'):
                raise GraphQLError('Shopify requests paused until connection health check.',
                                   'connectivity' if self.retry_connection_state == 'unavailable' else 'throttle')
        return super()._graphql_client()

    def action_retry_check_connection(self):
        """Allow an authorized user to request a read-only connectivity probe."""
        for rec in self:
            rec.env['shopify.retry.record']._probe(rec, manual=True)
        return True


class ShopifyInstanceSettlementBundle(models.Model):
    _inherit = 'shopify.instance.integration'

    settlement_enabled = fields.Boolean(string='Enable Shopify Payments settlement')
    settlement_auto_import = fields.Boolean()
    settlement_auto_balance = fields.Boolean()
    settlement_auto_disputes = fields.Boolean()
    settlement_auto_accounting = fields.Boolean(string='Schedule accounting for individually approved payouts')
    settlement_post = fields.Boolean(string='Allow approved payout posting')
    settlement_reconcile = fields.Boolean(string='Allow clearing reconciliation')
    settlement_bank_match = fields.Boolean(string='Allow bank matching')
    settlement_start = fields.Date(help='Only import payouts issued on or after this date in scheduled imports.')
    settlement_recheck_days = fields.Integer(default=14)
    settlement_interval_hours = fields.Integer(default=24)
    settlement_last_queued = fields.Datetime(copy=False)
    settlement_bank_days = fields.Integer(default=7)
    settlement_journal_id = fields.Many2one('account.journal', string='Settlement journal')
    settlement_bank_journal_id = fields.Many2one('account.journal', string='Bank journal')
    settlement_clearing_id = fields.Many2one('account.account', string='Payment clearing')
    settlement_transit_id = fields.Many2one('account.account', string='Payout transit')
    settlement_fee_id = fields.Many2one('account.account', string='Fee expense')
    settlement_dispute_fee_id = fields.Many2one('account.account', string='Dispute fee expense')
    settlement_dispute_id = fields.Many2one('account.account', string='Dispute receivable / loss')
    settlement_reserve_id = fields.Many2one('account.account', string='Reserve')
    settlement_adjustment_id = fields.Many2one('account.account', string='Adjustment')
    bundle_enabled = fields.Boolean(string='Enable native bundle processing')
    bundle_auto_bom = fields.Boolean(string='Allow explicit kit BoM creation')
    bundle_partial = fields.Boolean(string='Allow component partial fulfillment')

    def write(self, vals):
        """Restrict new accounting and bundle configuration to authorized managers."""
        if not self.env.su:
            from odoo.exceptions import AccessError
            if any(key.startswith('settlement_') for key in vals) and not self.env.user.has_group('account.group_account_manager'):
                raise AccessError('Accounting manager rights required for settlement configuration.')
            if any(key.startswith('bundle_') for key in vals) and not self.env.user.has_group('stock.group_stock_manager'):
                raise AccessError('Inventory manager rights required for bundle configuration.')
        return super().write(vals)

    @api.constrains('settlement_interval_hours','settlement_recheck_days','settlement_bank_days')
    def _check_settlement_limits(self):
        """Reject invalid schedule and bank search windows."""
        for rec in self:
            if not (1 <= rec.settlement_interval_hours <= 720 and 0 <= rec.settlement_recheck_days <= 365 and 0 <= rec.settlement_bank_days <= 60):
                raise ValidationError('Invalid settlement schedule or matching window.')

    def _check_settlement_enabled(self):
        """Require an active, explicitly opted-in authorized instance."""
        self.ensure_one()
        if not self.active or not self.settlement_enabled or self.company_id not in self.env.companies:
            raise GraphQLError('Enable Shopify Payments for an active allowed company.')

    def _settlement_validate_accounts(self):
        """Validate accounting mapping without choosing or creating GL accounts."""
        self.ensure_one()
        self._check_settlement_enabled()
        accounts = self.settlement_clearing_id | self.settlement_transit_id
        optional = self.settlement_fee_id | self.settlement_dispute_fee_id | self.settlement_dispute_id | self.settlement_reserve_id | self.settlement_adjustment_id
        if len(accounts) != 2 or any(not a.reconcile for a in accounts) or accounts & optional:
            raise GraphQLError('Configure distinct reconcilable clearing/transit accounts and separate expense/adjustment accounts.')
        for account in accounts | optional:
            companies = account.company_ids if 'company_ids' in account._fields else account.company_id
            if self.company_id not in companies or getattr(account,'deprecated',False) or (account.currency_id and account.currency_id != self.company_id.currency_id):
                raise GraphQLError('Settlement account company, currency or active status invalid.')
        journal = self.settlement_journal_id
        if not journal or journal.company_id != self.company_id or journal.type != 'general' or (journal.currency_id and journal.currency_id != self.company_id.currency_id):
            raise GraphQLError('Configure a company general settlement journal in company currency.')
        bank = self.settlement_bank_journal_id
        if bank and (bank.company_id != self.company_id or bank.type != 'bank' or (bank.currency_id and bank.currency_id != self.company_id.currency_id)):
            raise GraphQLError('Configured bank journal company or currency is invalid.')

    def _settlement_move(self, reference, date, pairs):
        """Post balanced signed entries through native Odoo, with no direct bank debit."""
        self.ensure_one()
        self._settlement_validate_accounts()
        if not self.settlement_post:
            raise GraphQLError('Settlement posting disabled.')
        from odoo import Command
        currency = self.company_id.currency_id
        lines = [Command.create({'name':reference,'account_id':account.id,'debit':currency.round(max(0, amount)),
                                 'credit':currency.round(max(0,-amount))}) for account, amount in pairs if not currency.is_zero(amount)]
        if not lines:
            raise GraphQLError('Empty settlement accounting entry.')
        move = self.env['account.move'].with_company(self.company_id).create({'move_type':'entry','journal_id':self.settlement_journal_id.id,
                    'date':date,'ref':reference,'line_ids':lines})
        move.action_post()
        if move.state != 'posted':
            raise GraphQLError('Settlement entry not posted.')
        return move

    def _graphql_client(self):
        """Only opt-in stores query native line item grouping fields."""
        client = super()._graphql_client()
        client.bundle_enabled = self.bundle_enabled
        return client


class ShopifyInstanceDiagnostics(models.Model):
    _inherit = 'shopify.instance.integration'

    def _graphql_audit(self, event):
        """Commit sanitized audit rows independently; never commit business transactions.

        Only committed instance/company identities are foreign keys. Source references are
        plain text because the source job may be uncommitted or rolled back by the caller.
        """
        from odoo import api, SUPERUSER_ID
        from ..graphql.diagnostics import formatted, metadata, remember_event, sanitize
        self.ensure_one()
        values = dict(metadata(), **event)
        secrets = (self.shopify_pwd, self.shopify_secret_key)
        remember_event(sanitize(values,secrets))
        # A distinct cursor keeps diagnostics when an RPC or business savepoint rolls back.
        with self.env.registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {'allowed_company_ids': [self.company_id.id],
                                                   'company_id': self.company_id.id})
            store = env[self._name].browse(self.id).exists()
            if not store:
                return  # Installation/onchange records are not yet durable audit targets.
            direction = 'export' if values.get('mutation') else 'import'
            log = env['shopify.log'].create({'instance_id':store.id,'company_id':store.company_id.id,
                'shopify_operation_type':direction,'shopify_operation_message':values.get('operation') or values.get('graphql_operation') or 'Shopify operation'})
            env['shopify.log.line'].create({'shopify_operation_id':log.id,'instance_id':store.id,
                'company_id':store.company_id.id,'shopify_operation_type':direction,
                'shopify_operation_message':values.get('status','diagnostic'),
                'fault_operation':values.get('status') not in ('success','business_success'),
                'process_request_message':formatted(values.get('request') if values.get('request') is not None else {'notice':'No request recorded for this local event.'},secrets),
                'process_response_message':formatted(values.get('response') if values.get('response') is not None else {'notice':'No HTTP response recorded.'},secrets),
                'diagnostic_details':formatted({k:v for k,v in values.items() if k not in ('request','response')},secrets),
                'diagnostic_source_model':values.get('source_model'),
                'diagnostic_source_id':values.get('source_id') or 0,
                'diagnostic_operation':values.get('operation') or values.get('graphql_operation'),
                'diagnostic_http_status':values.get('http_status') or 0,
                'diagnostic_attempt':values.get('attempt') or 0,
                'diagnostic_duration_ms':values.get('duration_ms') or 0,
                'diagnostic_correlation_id':values.get('correlation_id') or False})
            cr.commit()


class ShopifyInstanceProductStockImport(models.Model):
    _inherit = 'shopify.instance.integration'

    graphql_import_stock_with_products = fields.Boolean(default=False,
        string='Import stock with products',
        help='Prepare stock counts for imported product variants at mapped Shopify-owned locations. Counts remain subject to inventory approval.')
