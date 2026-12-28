from ..graphql.normalization import digital_order
from ..graphql.diagnostics import sanitize
"""Odoo model: sale.order. All connector implementations are maintained here."""
from ..graphql.alerts import report
from ..graphql.retry import outcome, managed
import pytz
import logging
import time
import json
import hashlib
from .. import shopify
from odoo import models, fields, _, Command, api
from dateutil import parser
from ..shopify.pyactiveresource.connection import ClientError
from ..shopify.pyactiveresource.util import xml_to_dict
from odoo.tests import Form
from ..graphql.model_helpers import one, money, company_domain, remote_date
from collections import defaultdict
from datetime import timezone
from dateutil.parser import isoparse
from ..graphql.client import GraphQLError, legacy_id
from ..graphql import imports, outbound, inbound as phase3, validation
from odoo.exceptions import UserError, AccessError

utc = pytz.utc

_logger = logging.getLogger("Shopify Order: ")


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    instance_id = fields.Many2one('shopify.instance.integration', string="Instance", copy=False)
    shopify_order_reference_id = fields.Char(string="Shopify Order Identification", copy=False,
                                             help="This is the represent the reference of shopify order")
    shopify_order_number = fields.Char(string="Shopify Order Number", copy=False,
                                       help="This is the represent the number of shopify order")
    financial_status = fields.Char(string="Financial Status", copy=False)
    fulfillment_status = fields.Char(string="Fulfillment Status", copy=False)
    sale_auto_workflow_id = fields.Many2one("order.workflow.automation", string="Sale Auto Workflow",
                                            copy=False)
    risk_ids = fields.One2many("shopify.risk.order", 'odoo_order_id', "Risks", copy=False)
    is_order_risky = fields.Boolean(string="Is Order Risky?", default=False, copy=False)
    shopify_order_closed_at = fields.Datetime(string='Order Closed At')
    is_shopify_multi_payment = fields.Boolean("Shopify Multi Payments?", default=False, copy=False,
                                              help="This is utilized to determine whether an order involves multiple payment gateways.")
    shopify_payment_transactions_ids = fields.One2many('shopify.order.payment.transactions',
                                                       'sale_order_id', string="Payment Transactions")

    def auto_confirm_sale_order(self, sale_order_id):
        """
        This method used for confirm sale order automatically if permission was granted in sale auto workflow for
        confirm sale order
        @param : instance_id : object of instance
                sale_order_id :object of created sale order
                log_id : object of main log
                line : object of log line
        """
        try:
            date_order = sale_order_id.date_order
            sale_order_id.action_confirm()
            sale_order_id.date_order = date_order
            return True, False, False, 'draft'
        except Exception as e:
            error_msg = 'Can not confirm sale order {0} \n Error: {1}'.format(sale_order_id.name, e)
            return False, error_msg, True, 'failed'

    def auto_validate_delivery_order(self, sale_order_id):
        """This method was used for validate delivery order based on sale auto work flow permission
         @param : instance_id : object of instance
                sale_order_id :object of created sale order
                log_id : object of main log
                line : object of log line
        """
        try:
            for picking_id in sale_order_id.picking_ids.filtered(lambda x: x.state != 'done'):
                for move_id in picking_id.move_ids_without_package:
                    if move_id.state in ['assigned']:
                        move_id.sudo().write({
                            'quantity': move_id.product_uom_qty,
                        })
                # using below code we will validate delivery order automatically
                picking_id.with_context(skip_sms=True).button_validate()
            return True, False, False, 'draft'
        except Exception as e:
            error_msg = 'Can not validate delivery order of sale order - {0} \n Error: {1}'.format(
                sale_order_id.name, e)
            return False, error_msg, True, 'partially_completed'

    def create_invoice_payment(self, inv_id, journal_id, payment_method_line, amount, payment_date):
        """This method was used for create payment of invoice
            @param : inv_id : object of created invoice
                     journal_id : object of journal
                     payment_method_line : object of payment method
                     amount : amount of specific payment
                     payment_date : payment date
        """
        pmt_wizard = self.env['account.payment.register'].with_context(
            active_model='account.move',
            active_ids=inv_id.ids).create(
            {'payment_date': payment_date,
             'journal_id': journal_id.id,
             'payment_method_line_id': payment_method_line.id,
             'currency_id': inv_id.currency_id and inv_id.currency_id.id,
             'amount': amount,
             'group_payment': True,
             'communication': inv_id.name or inv_id.display_name or ' '})
        pmt_wizard._create_payments()

    def auto_create_and_validate_invoice(self, instance_id, sale_order_id, shopify_order_dict, sale_auto_workflow_id):
        """
        This method was used for creating and validate invoice and create payment (multiple payment if find in response)
        @param : instance_id : object of instance
                 sale_order_id : object of created sale order
                 shopify_order_dict : json response of shopify sale order
                 log_id : object of main log
                 line :  object of log line
        """
        try:
            if sale_order_id.shopify_order_reference_id and sale_order_id.financial_status in ['paid', 'Paid', 'PAID']:
                inv_wiz_id = self.env['sale.advance.payment.inv'].create(
                    {'sale_order_ids': [(6, 0, [sale_order_id.id])], 'advance_payment_method': 'delivered'})
                if inv_wiz_id:
                    inv_id = inv_wiz_id._create_invoices(sale_orders=sale_order_id)
                    inv_id.action_post()
                    # Below code will use for generate payment when invoice will be created
                    journal_id = sale_auto_workflow_id.journal_id
                    payment_method_line = journal_id and journal_id.inbound_payment_method_line_ids.filtered(
                        lambda x: x.name.lower() == 'manual payment')
                    instance_id.test_shopify_connection()
                    try:
                        shopify_payment_transactions = shopify.Transaction.find(order_id=shopify_order_dict.get('id'))
                    except Exception as error:
                        _logger.info(error)
                        error_msg = 'Can not find any transaction in order  - {0} \n Error: {1}'.format(
                            sale_order_id.name, error)
                        return False, error_msg, True, 'partially_completed'
                    filtered_transactions = [transaction.to_dict() for transaction in shopify_payment_transactions if
                                             transaction and transaction.status == 'success' and transaction.kind in [
                                                 'capture', 'sale']]
                    for transaction in filtered_transactions:
                        amount = float(transaction.get('amount', 0.0)) if transaction and isinstance(transaction,
                                                                                                     dict) and transaction.get(
                            'amount', 0.0) else 0.0
                        payment_date = self.convert_order_date(transaction)
                        if payment_method_line:
                            self.create_invoice_payment(inv_id, journal_id, payment_method_line, amount, payment_date)
                        else:
                            error_msg = 'Payment method line not found & due to this payment record not get created for this sale order - {0}. Do manually process to create payment.'.format(
                                sale_order_id.name)
                            return False, error_msg, True, 'partially_completed'
                    return True, False, False, 'draft'
        except Exception as e:
            error_msg = 'Can not validate and create invoice of sale order - {0} \n Error: {1}'.format(
                sale_order_id.name, e)
            return False, error_msg, True, 'partially_completed'

    def check_automatic_workflow_process_for_order(self, instance_id, shopify_order_dict, sale_order_id,
                                                   sale_auto_workflow_id):
        """
        This method was used for check automatic workflow for proceed the sale order automatically
        @param : instance_id : object of instance
                shopify_order_dict : json response of shopify sale order
                sale_order_id : object of sale order
                sale_auto_workflow_id: object of sale auto workflow
        """
        result = False
        log_msg = ''
        fault_or_not = False
        line_state = ''
        # This code confirms a sale order if the "confirm sale order" field is true in the sales auto workflow.
        if sale_auto_workflow_id and sale_auto_workflow_id.confirm_sale_order:
            result, log_msg, fault_or_not, line_state = self.auto_confirm_sale_order(sale_order_id)

        # This code confirms a delivery order if the "confirm delivery order" field is true in the sales auto workflow.
        if (
                sale_auto_workflow_id and sale_auto_workflow_id.confirm_sale_order and sale_auto_workflow_id.validate_delivery_order and
                sale_order_id.state == 'sale'):
            result, log_msg, fault_or_not, line_state = self.auto_validate_delivery_order(sale_order_id)

        # This code creates and validates an invoice when the "confirm sale order" and "create and validate invoice" boolean fields are true in the sales auto workflow.
        if sale_auto_workflow_id and sale_auto_workflow_id.confirm_sale_order and sale_auto_workflow_id.create_invoice and sale_order_id.state == 'sale':
            result, log_msg, fault_or_not, line_state = self.auto_create_and_validate_invoice(instance_id,
                                                                                              sale_order_id,
                                                                                              shopify_order_dict,
                                                                                              sale_auto_workflow_id)

        if sale_order_id and not sale_auto_workflow_id.confirm_sale_order and \
                not sale_auto_workflow_id.validate_delivery_order and not sale_auto_workflow_id.create_invoice:
            return True, log_msg, fault_or_not, line_state

        return result, log_msg, fault_or_not, line_state

    def convert_order_date(self, order_response):
        if order_response.get("created_at", False):
            order_date = order_response.get("created_at", False)
            date_order = parser.parse(order_date).astimezone(utc).strftime("%Y-%m-%d %H:%M:%S")
        else:
            date_order = time.strftime("%Y-%m-%d %H:%M:%S")
            date_order = str(date_order)

        return date_order

    def get_order_currency(self, shopify_order_dictionary):
        currency_name = shopify_order_dictionary.get('currency')

        order_currency_id = self.env['res.currency'].search(
            [('name', '=', currency_name), ('active', 'in', [True, False])], limit=1)
        return order_currency_id

    def get_price_list(self, currency_id, instance_id):
        price_list_object = self.env['product.pricelist']
        price_list_id = instance_id.price_list_id or False
        if not price_list_id:
            price_list_id = price_list_object.search([('currency_id', '=', currency_id.id)], limit=1)
        return price_list_id

    def find_create_customer_in_odoo(self, instance_id, shopify_order_dict, log_id=False):
        """
        This method was used for search or create customer in odoo if we have not found customer in odoo then
        we call the api and create that customer in odoo
        @param : instance_id : object of instance
                 shopify_order_dict : json response of shopify sale order response
        @return : if not found customer id in response then return false otherwise return customer id
        """
        # If no customer info in order response, use default POS customer for 'pos' source.
        if not shopify_order_dict.get('customer', False) and shopify_order_dict.get('source_name',
                                                                                    '') == 'pos' and instance_id.shopify_default_pos_customer_id:
            customer_id = instance_id.shopify_default_pos_customer_id
            return customer_id
        shopify_customer_id = shopify_order_dict.get('customer') and shopify_order_dict.get('customer').get('id')
        if not shopify_customer_id:
            return False
        odoo_customer_id = self.env['res.partner'].search([('shopify_customer_id', '=', shopify_customer_id)], limit=1)
        if odoo_customer_id:
            return odoo_customer_id
        else:
            shopify_customer_data = None
            try:
                instance_id.test_shopify_connection()
                shopify_customer_data = shopify.Customer().find(shopify_customer_id)
            except Exception as e:
                _logger.info(e)
            if not shopify_customer_data:
                return False
            so_customer_data = shopify_customer_data.to_dict()
            customer_id = self.env['res.partner'].create_update_customer_shopify_to_odoo(instance_id=instance_id,
                                                                                         so_customer_data=so_customer_data,
                                                                                         log_id=log_id)
            return customer_id

    def check_missing_value_details(self, order_lines, instance_id, order_number, log_id):
        """This method used to check the missing details in the order lines.
            @param order_lines : response of shopify sale order lines
                   instance_id :  object of instance
                   order_number : shopify order number
                   log_id : object of created main log for create log line
            @return : mismatch : if found mismatch value then return true otherwise return false
        """
        mismatch = False
        log_msg = ''
        fault_or_not = False

        for order_line in order_lines:
            shopify_product = self.search_listing_item(order_line, instance_id)
            if shopify_product:
                continue
            if order_line.get('gift_card', False):
                product = instance_id.shopify_gift_product_id or False
                if product:
                    continue
                error_msg = ("Please check instance may be order have gift card product \n"
                             "and in instance gift card product was not set so please upgrade the module because \n"
                             "we will set the some default product at instance level") % order_number
                return True, error_msg, True, 'failed'

            if not order_line.get('variant_id', False) and not order_line.get('product_exists', False):
                if not instance_id.shopify_custom_product_id or not instance_id.shopify_custom_storable_product_id:
                    error_msg = "IMPORT ORDER: Shopify Custom Product not found for Shopify Order ID {}, Please set Product in Custom Product field in Default Shopify Product Detail tab of Instance " \
                                "configuration.".format(order_number)
                    return True, error_msg, True, 'failed'
                shopify_custom_product_id = instance_id.shopify_custom_storable_product_id if order_line.get(
                    'requires_shipping', False) else instance_id.shopify_custom_product_id
                if shopify_custom_product_id:
                    continue

            if not shopify_product:
                variant_id = order_line.get("variant_id", False)
                product_id = order_line.get("product_id", False)
                if variant_id and product_id:
                    self.env['shopify.product.listing'].shopify_create_products(False, instance_id, log_id, product_id)
                    shopify_product_id = self.search_listing_item(order_line, instance_id)
                    if not shopify_product_id:
                        error_msg = "Product {0} {1} not found for Order {2}".format(
                            order_line.get("sku"), order_line.get("name"), order_number)
                        return True, error_msg, True, 'failed'
                    continue
        return mismatch, log_msg, fault_or_not, 'draft'

    def cancelled_order_process_in_odoo(self, sale_order, order_response):
        if sale_order.state != 'cancel':
            if sale_order.state == 'done':
                sale_order.action_unlock()
            sale_order.action_cancel()
            financial_status = order_response.get("financial_status")

            # Find if Invoices available or not, if yes then create credit note & create payment of it.
            if financial_status == "refunded":
                account_moves = self.env['account.move'].search(
                    [('invoice_origin', '=', sale_order.name)])
                for move in account_moves:
                    if move.state == 'posted' and move.payment_state != 'not_paid':
                        credit_note_wizard = self.env['account.move.reversal'].with_context(
                            {'active_ids': [move.id],
                             'active_id': move.id,
                             'active_model': 'account.move',
                             'shopify_sale_order': sale_order}
                        ).create({
                            'refund_method': 'refund',
                            'reason': 'Reverse invoice against ' + str(sale_order.name),
                            'journal_id': move.journal_id.id,
                        })
                        credit_note_wizard.reverse_moves()
                        # the first invoice, its refund, and the new invoice
                        invoice_refund = sale_order.invoice_ids.sorted(key=lambda inv: inv.id, reverse=False)[-1]
                        invoice_refund.action_post()
                        self.env['account.payment.register'].with_context(active_model='account.move',
                                                                          active_ids=invoice_refund.ids).create(
                            {}).with_context(active_sale_order=sale_order)._create_payments()
                    else:
                        move.button_draft()
                        move.button_cancel()

            # Find if DO available or not, if yes then create return of that DO
            restock = order_response.get("refunds")
            if len(restock) > 0:
                if restock[0]["restock"]:
                    stock_pickings = self.env['stock.picking'].search([('origin', '=', sale_order.name)])
                    for stock in stock_pickings:
                        if stock.state == 'done':
                            wizard = self.env['sale.order.cancel'].with_context({'order_id': sale_order.id}).create(
                                {'order_id': sale_order.id})
                            wizard.action_cancel()
                            return_form = Form(self.env['stock.return.picking'].with_context(active_id=stock.id,
                                                                                             active_model='stock.picking'))
                            return_wizard = return_form.save()
                            return_picking_id, pick_type_id = return_wizard._create_returns()
                            return_picking = self.env['stock.picking'].browse(return_picking_id)
                            return_picking.action_assign()
                            return_picking.button_validate()
                        else:
                            stock.action_cancel()
            sale_order.action_cancel()
        if sale_order and sale_order.state == 'cancel':
            return True
        else:
            return False

    def prepare_vals_for_multi_payment(self, instance_id, shopify_order_dict):
        """
        This method is used to prepare a vals for the multi payment.
        """
        instance_id.test_shopify_connection()
        payment_gateway_obj = self.env["shopify.payment.gateway"]
        transactions = shopify.Transaction().find(order_id=shopify_order_dict.get('id'))
        payment_list_vals = []
        final_transactions_results = []
        for result in transactions:
            result = result.to_dict()
            if result.get('kind') in ['void', 'capture', 'authorization'] and result.get(
                    'status') == 'success' and result.get('parent_id'):
                dict_index = next((index for (index, transaction_data) in enumerate(final_transactions_results) if
                                   transaction_data["id"] == result.get('parent_id')), None)
                if dict_index != None:
                    del final_transactions_results[dict_index]
            if result.get('kind') in ['capture', 'sale', 'authorization'] and result.get('status') == 'success':
                final_transactions_results.append(result)

        for result in final_transactions_results:
            payment_transaction_id = result.get('id')
            gateway = result.get('gateway')
            amount = result.get('amount')
            # if shopify_order_dict.get('gateway') == gateway:
            #     payment_list = (
            #         0, 0,
            #         {'payment_gateway_id': shopify_payment_gateway.id, 'auto_workflow_id': sale_auto_workflow_id.id,
            #          'amount': amount, 'payment_transaction_id': payment_transaction_id})
            #     payment_list_vals.append(payment_list)
            #     continue
            new_payment_gateway = payment_gateway_obj.search(
                [('code', '=', gateway), ('instance_id', '=', instance_id.id)], limit=1)
            if not new_payment_gateway:
                new_payment_gateway = payment_gateway_obj.create(
                    {'name': gateway, 'code': gateway, 'instance_id': instance_id.id})

            financial_status = self.env['shopify.financial.status.configuration'].search(
                [('financial_status', '=', shopify_order_dict.get('financial_status')),
                 ('instance_id', '=', instance_id.id), ('payment_gateway_id', '=', new_payment_gateway.id)],
                limit=1)
            new_workflow = financial_status and financial_status.sale_auto_workflow_id or False

            if not all([new_payment_gateway, new_workflow]):
                return False
            payment_list = (0, 0, {'payment_gateway_id': new_payment_gateway.id, 'auto_workflow_id': new_workflow.id,
                                   'amount': amount, 'payment_transaction_id': payment_transaction_id})
            payment_list_vals.append(payment_list)
        return payment_list_vals

    def process_import_order_from_shopify(self, shopify_order_dict, instance_id, log_id, line):
        """
        This method was used for import the order from shopify to doo and process that order.
        If any order cancelled then do appropriate process to generate refund & return.
        @param : shopify_order_dict : json response of specific order queue line
                 instance_id : object of instance__id
                 log_id : object of created log_id when process was start
                 line : object of specific order queue line
        return : sale order : Object of sale order which is created in odoo based on order queue line response data
        """
        # Search for existing sale order
        existing_sale_order_id = self.search(
            [('instance_id', '=', instance_id.id), ('shopify_order_reference_id', '=', shopify_order_dict.get('id')),
             ('shopify_order_number', '=', shopify_order_dict.get('name', ''))])

        # Checked that shopify order is cancelled or not, if cancelled then set appropriate process.
        if shopify_order_dict.get('cancelled_at') and shopify_order_dict.get('cancelled_at') is not None:
            if existing_sale_order_id:
                cancel_order = self.cancelled_order_process_in_odoo(existing_sale_order_id, shopify_order_dict)
                if cancel_order:
                    log_msg, fault_or_not = "Order Number {0} - {1}".format(existing_sale_order_id.name,
                                                                            "is Successfully cancelled in Odoo"), False
                    line_state = 'completed'
                else:
                    log_msg, fault_or_not = "Order Number {0} - {1}".format(existing_sale_order_id.name,
                                                                            "something went wrong at the time of cancelling Sale order."), True
                    line_state = 'failed'
                _logger.info(log_msg)
                return existing_sale_order_id, log_msg, fault_or_not, line_state
            else:
                log_msg = "Order Number {0} - {1}".format(shopify_order_dict.get('name'),
                                                          "is not found in Odoo.")
                _logger.info(log_msg)
                return False, log_msg, True, 'failed'

        # Find sale auto work flow
        sale_auto_workflow_id = self.env['order.workflow.automation']
        shopify_payment_gateway = self.env['shopify.payment.gateway']
        shopify_gateway_list = []
        if shopify_order_dict.get('payment_gateway_names'):
            shopify_gateway_list = shopify_order_dict.get('payment_gateway_names', ['Untitled']) or ['Untitled']
            shopify_gateway_list = list(set(shopify_gateway_list))
        for gateway in shopify_gateway_list:
            new_payment_gateway_created = False
            shopify_payment_gateway = self.env['shopify.payment.gateway'].search(
                [('code', '=', gateway), ('instance_id', '=', instance_id.id)], limit=1)
            if not shopify_payment_gateway:
                shopify_payment_gateway = self.env['shopify.payment.gateway'].create(
                    {'name': gateway, 'code': gateway, 'instance_id': instance_id.id})
                new_payment_gateway_created = True
            financial_status = self.env['shopify.financial.status.configuration'].search(
                [('financial_status', '=', shopify_order_dict.get('financial_status')),
                 ('instance_id', '=', instance_id.id), ('payment_gateway_id', '=', shopify_payment_gateway.id)],
                limit=1)
            if new_payment_gateway_created and not financial_status:
                self.env['shopify.financial.status.configuration'].create_shopify_financial_status(instance_id, "paid")
                financial_status = self.env['shopify.financial.status.configuration'].search(
                    [('financial_status', '=', shopify_order_dict.get('financial_status')),
                     ('instance_id', '=', instance_id.id), ('payment_gateway_id', '=', shopify_payment_gateway.id)],
                    limit=1)
            sale_auto_workflow_id = financial_status and financial_status.sale_auto_workflow_id or False
            if not sale_auto_workflow_id:
                log_msg = "For this Order {0} - {1}".format(shopify_order_dict.get('name'),
                                                            "Sale auto workflow not found. Please configure it.")
                _logger.info(log_msg)
                return False, log_msg, True, 'failed'

        # Find customer if not exists then create new
        customer_id = self.find_create_customer_in_odoo(instance_id, shopify_order_dict, log_id)
        if not customer_id:
            log_msg = 'Can not find customer details in sale order response {0}'.format(
                shopify_order_dict.get('name', ''))
            _logger.info(log_msg)
            return False, log_msg, True, 'failed'

        date_order = self.convert_order_date(shopify_order_dict)
        currency_id = self.get_order_currency(shopify_order_dict)
        price_list_id = self.get_price_list(currency_id, instance_id)

        if existing_sale_order_id:
            line.sale_order_id = existing_sale_order_id.id
            log_msg = "Order Number {0} - {1}".format(existing_sale_order_id.name, "Is Already Exist In Odoo")
            return existing_sale_order_id, log_msg, False, 'completed'
        order_lines = shopify_order_dict.get("line_items")
        order_number = shopify_order_dict.get("order_number")

        # Check mismatch values for sale order line
        if not order_lines:
            log_msg = "Order Number {0} - {1}".format(existing_sale_order_id.name, "have no any order lines.")
            return False, log_msg, True, 'failed'
        else:
            product_result, log_msg, fault_or_not, line_state = self.check_missing_value_details(order_lines,
                                                                                                 instance_id,
                                                                                                 order_number, log_id)
            if product_result:
                return False, log_msg, fault_or_not, line_state

        sale_order_vals = {"partner_id": customer_id and customer_id.id,
                           "date_order": date_order,
                           'company_id': instance_id.company_id.id or '',
                           'warehouse_id': instance_id.warehouse_id.id or '',
                           'state': 'draft',
                           'pricelist_id': price_list_id and price_list_id.id or '',
                           'name': shopify_order_dict.get('name', ''),
                           'instance_id': instance_id.id,
                           'shopify_order_reference_id': shopify_order_dict.get('id'),
                           'shopify_order_number': shopify_order_dict.get('name', ''),
                           'financial_status': shopify_order_dict.get('financial_status') or '',
                           'fulfillment_status': shopify_order_dict.get('fulfillment_status') or '',
                           'sale_auto_workflow_id': sale_auto_workflow_id and sale_auto_workflow_id.id
                           }
        if sale_auto_workflow_id and sale_auto_workflow_id.policy_of_picking:
            sale_order_vals.update({'picking_policy': sale_auto_workflow_id.policy_of_picking})
        if len(shopify_order_dict.get('payment_gateway_names')) > 1:
            payment_vals = self.prepare_vals_for_multi_payment(instance_id, shopify_order_dict)
            if not payment_vals:
                return False
            sale_order_vals.update({'shopify_payment_transactions_ids': payment_vals, 'is_shopify_multi_payment': True})
        sale_order_id = self.create(sale_order_vals)

        if sale_order_id:
            sale_order_id.create_sale_order_line(sale_order_id, shopify_order_dict, instance_id)
            sale_order_id.generate_shopify_shipping_lines(sale_order_id, shopify_order_dict, instance_id)

            # Risk order record creation process if any risky order found
            risk_order_obj = self.env["shopify.risk.order"]
            instance_id.test_shopify_connection()
            risk_result = shopify.OrderRisk().find(order_id=str(shopify_order_dict.get('id')))
            if risk_result:
                risk_order_obj.shopify_create_risk_in_sale_order(risk_result, sale_order_id)
                risk = sale_order_id.risk_ids.filtered(lambda x: x.recommendation != "accept")
                if risk:
                    sale_order_id.is_order_risky = True

            # Based on sale auto workflow process executes in below method.
            check_process_status, log_msg, fault_or_not, line_state = self.check_automatic_workflow_process_for_order(
                instance_id, shopify_order_dict, sale_order_id, sale_auto_workflow_id)
            if check_process_status:
                log_msg = "Sale Order {0} - {1}".format(sale_order_id.name, "Created Successfully")
                return sale_order_id, log_msg, False, 'completed'
            else:
                return False, log_msg, fault_or_not, line_state

    def shopify_get_tax_id(self, instance, tax_lines, tax_included):
        """
        This method is used to find tax in odoo if not found then create new tax based on shopify_tax_line_response
        """
        tax_id = []
        taxes = []
        company = instance.warehouse_id.company_id
        for tax in tax_lines:
            tax_rate = float(tax.get("rate", 0.0))
            tax_price = float(tax.get('price', 0.0))
            tax_title = tax.get("title")
            tax_rate = tax_rate * 100
            if tax_rate != 0.0 and tax_price != 0.0:
                if tax_included:
                    name = "%s_(%s %s included)_%s" % (tax_title, str(tax_rate), "%", company.name)
                else:
                    name = "%s_(%s %s excluded)_%s" % (tax_title, str(tax_rate), "%", company.name)
                tax_id = self.env["account.tax"].search([("price_include", "=", tax_included),
                                                         ("type_tax_use", "=", "sale"), ("amount", "=", tax_rate),
                                                         ("name", "=", name), ("company_id", "=", company.id)], limit=1)
                if not tax_id:
                    account_tax_object = self.env["account.tax"]

                    tax_id = account_tax_object.create({"name": name, "amount": float(tax_rate),
                                                        "type_tax_use": "sale", "price_include": tax_included,
                                                        "company_id": company.id})

                if tax_id:
                    taxes.append(tax_id.id)
        if taxes:
            tax_id = [(6, 0, taxes)]
        return tax_id

    def shopify_add_tax_in_sale_order_line(self, instance, line, order_response, line_vals, is_shipping=False,
                                           is_discount=False, previous_line=False):
        """ This method is used to set tax in the sale order line base on tax configuration in the
            Shopify setting in Odoo.
        """
        if instance.apply_tax_in_order == "create_shopify_tax":
            taxes_included = order_response.get("taxes_included") or False
            tax_ids = []
            if line and line.get("tax_lines"):
                if line.get("taxable"):
                    # This is used for when the one product is taxable and another product is not taxable
                    tax_ids = self.shopify_get_tax_id(instance, line.get("tax_lines"), taxes_included)

                if is_shipping:
                    # In the Shopify store there is configuration regarding tax is applicable on shipping or not,
                    # if applicable then this use.
                    tax_ids = self.shopify_get_tax_id(instance, line.get("tax_lines"), taxes_included)
            elif not line and previous_line:
                # It creates a problem while the customer is using multi taxes in sale orders,
                # so set the previous line taxes on the discount line.
                tax_ids = [(6, 0, previous_line.tax_id.ids)]
            line_vals["tax_id"] = tax_ids
            # When the one order with two products one product with tax and another product
            # without tax and apply the discount on order that time not apply tax on discount line
            if is_discount and not previous_line.tax_id:
                line_vals["tax_id"] = []
        return line_vals

    def prepare_vals_for_sale_order_line(self, quantity, price, product_id, sale_order_id, is_delivery=False):
        """
        This method used to prepare basic vals for sale order line in odoo
        @param : quantity :order line quantity,
                 price : price of sale order line
                 product_id : product detail of sale order line
                 sale_order_id : object of created sale order
                 is_delivery : boolean object of product is delivery or not
        @return : vals for creating order line
        """
        vals = {
            'order_id': sale_order_id.id,
            'product_id': product_id.id,
            'product_uom_qty': quantity,
            'price_unit': price,
            'is_delivery': is_delivery
        }
        return vals

    def search_listing_item(self, line, instance_id):
        """This method was used for find the product in odoo
            @param : line : dictionary of specific shopify sale order line
                    instance_id : object of instance
        """
        product_variant_id = line.get('variant_id')
        shopify_product_listing_item_id = self.env['shopify.product.listing.item'].search(
            [('shopify_product_variant_id', '=', product_variant_id), ('shopify_instance_id', '=', instance_id.id)])
        if not shopify_product_listing_item_id and line.get('sku'):
            shopify_product_listing_item_id = self.env['shopify.product.listing.item'].search(
                [('product_sku', '=', line.get('sku')), ('shopify_instance_id', '=', instance_id.id)])
            if shopify_product_listing_item_id:
                shopify_product_listing_item_id.shopify_product_variant_id = product_variant_id
            return False
        return shopify_product_listing_item_id

    def create_sale_order_line(self, sale_order_id, shopify_order_dict, instance_id):
        """This method was used for create a sale order line in odoo
            @param : sale_order_id : object of created sale order in parent method
                     shopify_order_dict : json response of shopify sale order
                     instance_id : object of instance
        """
        product_id = self.env['product.product']
        order_lines = shopify_order_dict.get('line_items')
        total_discount = shopify_order_dict.get("total_discounts", 0.0)
        if isinstance(order_lines, dict):
            order_lines = [order_lines]
        for line in order_lines:
            is_gift_card_line = False
            if line.get('gift_card'):
                product_id = instance_id.shopify_gift_product_id
                is_gift_card_line = True
            if not is_gift_card_line:
                shopify_product_id = self.env['shopify.product.listing.item'].search(
                    [('shopify_product_variant_id', '=', line.get('variant_id')),
                     ('shopify_instance_id', '=', instance_id.id)])
                product_id = shopify_product_id.product_id
            if not line.get('variant_id', False) and not line.get('product_exists', False):
                product_id = instance_id.shopify_custom_storable_product_id if line.get('requires_shipping',
                                                                                        False) else instance_id.shopify_custom_product_id
            line_vals = self.prepare_vals_for_sale_order_line(line.get('quantity'), line.get('price'), product_id,
                                                              sale_order_id)
            line_vals.update({'shopify_order_line_id': line.get('id')})
            if is_gift_card_line:
                gift_vals = {'is_gift_card_line': True}
                if line.get('name'):
                    gift_vals.update({'name': line.get('name')})
                line_vals.update(gift_vals)

            order_line_vals = self.shopify_add_tax_in_sale_order_line(instance_id, line, shopify_order_dict, line_vals)

            sale_order_line = self.env['sale.order.line'].create(order_line_vals)
            sale_order_line.with_context(round=False)._compute_amount()
            previous_line = sale_order_line

            # below code is check for add the discount line at sale order line
            if float(total_discount) > 0.0:
                discount_amount = 0.0
                for discount_allocation in line.get("discount_allocations"):
                    discount_amount += float(discount_allocation.get("amount"))
                if discount_amount > 0.0:
                    line_vals = self.prepare_vals_for_sale_order_line(1, discount_amount * -1,
                                                                      instance_id.shopify_discount_product_id,
                                                                      sale_order_id)
                    order_line_vals = self.shopify_add_tax_in_sale_order_line(instance_id, line, shopify_order_dict,
                                                                              line_vals, previous_line=previous_line)

                    if instance_id.apply_tax_in_order == "odoo_tax" and previous_line:
                        order_line_vals["tax_id"] = previous_line.tax_id
                    order_line_vals.update({'name': "Discount for {0}".format(product_id.name)})
                    sale_order_line = self.env['sale.order.line'].create(order_line_vals)
                    sale_order_line.with_context(round=False)._compute_amount()

            # Below code is for duties
            if line.get('duties'):
                for duty in line.get('duties'):
                    amount = float(duty.get('price_set', {}).get('shop_money', {}).get('amount', 0.0)) or 0.0
                    if amount > 0.0:
                        line_vals = self.prepare_vals_for_sale_order_line(1, float(amount),
                                                                          instance_id.shopify_duties_product_id,
                                                                          sale_order_id)
                        order_line_vals = self.shopify_add_tax_in_sale_order_line(instance_id, line, shopify_order_dict,
                                                                                  line_vals)
                        sale_order_line = self.env['sale.order.line'].create(order_line_vals)
                        sale_order_line.with_context(round=False)._compute_amount()
        return True

    def generate_shopify_shipping_lines(self, sale_order_id, order_response, instance_id):
        """
        This method is used to create shipping lines in sale order if found in shopify order response
        """
        for line in order_response.get("shipping_lines", []):
            carrier = self.env["delivery.carrier"].shopify_search_generate_delivery_carrier(line, instance_id)
            shipping_product_id = instance_id.shopify_shipping_product_id
            if carrier:
                self.write({"carrier_id": carrier.id})
                shipping_product_id = carrier.product_id
            if shipping_product_id:
                if float(line.get("price")) > 0.0:
                    vals = self.prepare_vals_for_sale_order_line(1, line.get('price'), shipping_product_id,
                                                                 sale_order_id, is_delivery=True)

                    order_line_vals = self.shopify_add_tax_in_sale_order_line(instance_id, line, order_response, vals,
                                                                              is_shipping=True)

                    self.env['sale.order.line'].create(order_line_vals)

    def create_fulfillment_in_shopify(self, fulfillment_vals, sale_order, log_id):
        """
        fulfillment_vals = [{'notify_customer': False, 'line_items_by_fulfillment_order': [{'fulfillment_order_id': '6533175378176', 'fulfillment_order_line_items': [{'id': '13786285801728', 'quantity': 1}]}], 'tracking_info': {'company': 'shopify', 'number': '4561234567893', 'url': ''}}]
        """
        new_fulfillment = False
        fulfillment_result = False
        for new_fulfillment_vals in fulfillment_vals:
            try:
                new_fulfillment = shopify.fulfillment.FulfillmentV2(new_fulfillment_vals)
                fulfillment_result = new_fulfillment.save()
                if not fulfillment_result:
                    return False, fulfillment_result, new_fulfillment
            except ClientError as error:
                if hasattr(error,
                           "response") and error.response.code == 429 and error.response.msg == "Too Many Requests":
                    time.sleep(int(float(error.response.headers.get('Retry-After', 5))))
                    fulfillment_result = new_fulfillment.save()
            except Exception as error:
                message = "%s" % str(error)
                _logger.info(message)
                sale_order.instance_id.generate_shopify_process_line(shopify_operation_name='order_status',
                                                                     shopify_operation_type='export',
                                                                     instance=sale_order.instance_id,
                                                                     process_request_message=False,
                                                                     process_response_message=fulfillment_vals,
                                                                     log_id=log_id,
                                                                     shopify_operation_message=message)
                self.write({'is_shopify_error': True})
                self.message_post(body=message)
                return True, fulfillment_result, new_fulfillment

        return False, fulfillment_result, new_fulfillment

    def prepare_vals_for_create_shopify_fulfillment(self, sale_order, picking, carrier_name,
                                                    location_with_line_items, notify_customer):
        """
        Prepare Request Data Location Wise.
        Create Seprate For Service Product and Gift Card Product.
        """
        tracking_info = {}
        new_fulfillment_vals = []
        if carrier_name:
            tracking_info.update({"company": carrier_name})
        if picking.carrier_tracking_ref:
            tracking_info.update({"number": picking.carrier_tracking_ref, "url": picking.carrier_tracking_url or ''})
        for location, line_item in location_with_line_items.items():
            order_line = self.env['sale.order.line'].search(
                [('is_gift_card_line', '=', False), ('order_id', '=', picking.sale_id.id),
                 ('product_id.type', '=', 'consu'), ('shopify_location_id', '=', location.id)])
            fulfillment_vals = {
                "notify_customer": notify_customer,
                # "location_id": int(location),
                "line_items_by_fulfillment_order": [
                    {
                        "fulfillment_order_id": order_line[0].shopify_fulfillment_order_id,
                        "fulfillment_order_line_items": line_item
                    }]
            }
            if tracking_info:
                fulfillment_vals.update({"tracking_info": tracking_info})
            _logger.info("FULFILLMENT VALS => {}".format(fulfillment_vals))
            if location == list(location_with_line_items.keys())[0]:
                new_fulfillment_vals.append(fulfillment_vals)
                print("")
            else:
                new_fulfillment_vals.extend([fulfillment_vals])

        # get service type product fulfillment data

        if picking.instance_id and not picking.backorder_id and not picking.instance_id.auto_fulfilled_gif_card_order:
            gift_line_ids = not sale_order.is_service_line_fulfilled and sale_order.order_line.filtered(
                lambda l: l.shopify_fulfillment_line_item_id and l.product_id.type == "service" and l.is_gift_card_line)

            if gift_line_ids:
                gift_fulfillment_data = []
                for line in gift_line_ids:
                    service_fulfillment_vals = {
                        "notify_customer": notify_customer,
                        "line_items_by_fulfillment_order": [
                            {
                                "fulfillment_order_id": line.shopify_fulfillment_order_id,
                                "fulfillment_order_line_items": [{"id": line.shopify_fulfillment_line_item_id,
                                                                  "quantity": int(line.product_qty)}]
                            }
                        ]
                    }
                    if tracking_info:
                        service_fulfillment_vals.update({"tracking_info": tracking_info})
                    gift_fulfillment_data.append(service_fulfillment_vals)
                new_fulfillment_vals.extend(gift_fulfillment_data)

        service_product_sale_line_ids = sale_order.order_line.filtered(
            lambda
                x: x.shopify_fulfillment_line_item_id and x.product_id.type == 'service' and not x.is_delivery and not x.is_gift_card_line and not x.is_service_line_fulfilled)

        if service_product_sale_line_ids:
            service_fulfillment_data = []
            for line in service_product_sale_line_ids:
                service_fulfillment_vals = {
                    "notify_customer": notify_customer,
                    "line_items_by_fulfillment_order": [
                        {
                            "fulfillment_order_id": line.shopify_fulfillment_order_id,
                            "fulfillment_order_line_items": [{"id": line.shopify_fulfillment_line_item_id,
                                                              "quantity": int(line.product_qty)}]
                        }
                    ]
                }
                if tracking_info:
                    service_fulfillment_vals.update({"tracking_info": tracking_info})
                service_fulfillment_data.append(service_fulfillment_vals)
                line.is_service_line_fulfilled = True
            new_fulfillment_vals.extend(service_fulfillment_data)
        _logger.info("NEW FULFILLMENT VALS => {}".format(new_fulfillment_vals))
        return new_fulfillment_vals

    def update_shopify_order_line_location(self, shopify_order_dict):
        shopify_location_obj = self.env['shopify.location']
        for order_line_dict in shopify_order_dict.get('line_items'):
            location_id = order_line_dict.get('location_id')
            order_line_id = self.order_line.search([('shopify_order_line_id', '=', order_line_dict.get('id'))])
            if order_line_id and location_id:
                shopify_location_id = shopify_location_obj.search([('shopify_location_id', '=', location_id), (
                    'instance_id', '=', self.instance_id.id)]) if location_id else False
                if location_id:
                    order_line_id.shopify_location_id = shopify_location_id.id
        return True

    def prepare_tracking_numbers_and_lines_for_fulfilment(self, picking):
        """
        Update Tracking Detail and Line Items List
        location_with_line_items = {shopify location obj:line items}

        We Must Need to Fulfill the Order Location Wise..If Multiple Location There Inside one order so we must need to process location wise.
        """
        product_moves = picking.move_ids.filtered(
            lambda x: x.sale_line_id.product_id.id == x.product_id.id and x.state == "done")
        tracking_numbers = []
        line_items = []
        location_with_line_items = {}
        for location in product_moves.mapped('sale_line_id').mapped('shopify_location_id'):
            line_items = []
            for move in product_moves.filtered(
                    lambda line: line.product_id.type == 'consu' and line.sale_line_id.shopify_location_id == location):
                fulfillment_line_id = move.sale_line_id.shopify_fulfillment_line_item_id

                line_items.append({"id": fulfillment_line_id, "quantity": int(move.product_qty)})
                tracking_numbers.append(picking.carrier_tracking_ref or "")

            kit_product_order_line = picking.move_ids.filtered(
                lambda
                    x: x.product_id.id != x.sale_line_id.product_id.id and x.state == "done" and x.sale_line_id.shopify_location_id == location).sale_line_id
            for kit_sale_line in kit_product_order_line:
                fulfillment_line_id = kit_sale_line.shopify_fulfillment_line_item_id
                line_items.append({"id": fulfillment_line_id, "quantity": int(kit_sale_line.product_qty)})
                tracking_numbers.append(picking.carrier_tracking_ref or "")
            location_with_line_items.update({location: line_items})

        return tracking_numbers, location_with_line_items

    def set_fulfillment_order_data(self, order, order_response=False):
        """
        2) Inside the Order Response Check Is there any Fulfillment Data If Yes Take It and Update the Order Line
        With Fulfillment Order ID and Fulfillment Line ID.

        [{'id': 6533175378176, 'shop_id': 68178510080, 'order_id': 5457602969856, 'assigned_location_id': 73413820672, 'request_status': 'unsubmitted', 'status': 'open', 'supported_actions': ['create_fulfillment', 'hold'], 'destination': {'id': 6405945524480, 'address1': '301', 'address2': 'Chandani Apartment, Near Moti tanki Chowk', 'city': 'Rajkot', 'company': None, 'country': 'India', 'email': 'support@vrajatechnologies.com', 'first_name': 'Bhautik', 'last_name': 'Shah', 'phone': None, 'province': 'Gujarat', 'zip': '360001'}, 'line_items': [{'id': 13786285801728, 'shop_id': 68178510080, 'fulfillment_order_id': 6533175378176, 'quantity': 1, 'line_item_id': 13609826124032, 'inventory_item_id': 46298188153088, 'fulfillable_quantity': 1, 'variant_id': 44194789818624}], 'international_duties': None, 'fulfill_at': '2024-01-02T04:00:00-05:00', 'fulfill_by': None, 'fulfillment_holds': [], 'created_at': '2024-01-02T04:43:19-05:00', 'updated_at': '2024-01-02T04:43:19-05:00',
        'delivery_method': {'id': 636332474624, 'method_type': 'shipping', 'min_delivery_date_time': None, 'max_delivery_date_time': None},
        'assigned_location': {'address1': None, 'address2': None, 'city': None, 'country_code': 'IN', 'location_id': 73413820672, 'name': 'Shop location', 'phone': None, 'province': None, 'zip': None}, 'merchant_requests': []}]
        """
        shopify_location_obj = self.env['shopify.location']
        fulfillments = shopify.FulfillmentOrders.find(order_id=order_response.get('id'))
        fulfillment_list = [fulfillment.to_dict() for fulfillment in fulfillments]
        if fulfillment_list:
            for fulfillment_dict in fulfillment_list:
                if fulfillment_dict.get('status', '') not in ['cancelled', 'incomplete']:
                    for line_item in fulfillment_dict.get('line_items'):
                        order_line = order.order_line.filtered(
                            lambda line: line.shopify_order_line_id == str(line_item.get('line_item_id')))
                        if order_line and not order_line.shopify_fulfillment_order_id and not order_line.shopify_fulfillment_line_item_id:
                            location_id = fulfillment_dict.get('assigned_location_id')
                            shopify_location_id = shopify_location_obj.search(
                                [('shopify_location_id', '=', location_id),
                                 ('instance_id', '=', order.instance_id.id)]) if location_id else False
                            order_line.write(
                                {'shopify_fulfillment_order_id': line_item.get('fulfillment_order_id'),
                                 'shopify_fulfillment_line_item_id': line_item.get('id'),
                                 'shopify_location_id': shopify_location_id and shopify_location_id.id or False})
        return True

    def fetch_shopify_order_response(self, shopify_instance, shopify_order, picking, log_id):
        """
        1) Fetch Order Response Data..If Order is Cancelled Or Refunded Or Already Fulfilled Stop the Process.
        Otherwise Return Order Response Data
        """
        sale_order = picking.sale_id
        try:
            shopify_order_dict = shopify_order.to_dict()
            if shopify_order_dict.get('cancelled_at') and shopify_order_dict.get('cancel_reason'):
                log_message = 'UPDATE ORDER STATUS: Shopify order {} is already cancelled in Shopify.'.format(
                    sale_order.name)
                picking.is_order_cancelled_in_shopify = True
                picking.message_post(body=log_message)
                self.env['shopify.log.line'].generate_shopify_process_line(shopify_operation_name='order_status',
                                                                           shopify_operation_type='export',
                                                                           instance=shopify_instance,
                                                                           process_request_message=False,
                                                                           process_response_message=shopify_order_dict,
                                                                           log_id=log_id,
                                                                           shopify_operation_message=log_message)
                self._cr.commit()
                return True, shopify_order_dict
            if shopify_order_dict.get('fulfillment_status') == 'fulfilled':
                log_message = 'UPDATE ORDER STATUS: Shopify order {} is already Fulfilled in Shopify.'.format(
                    sale_order.name)
                picking.is_shopify_error = True
                picking.message_post(body=log_message)
                self.env['shopify.log.line'].generate_shopify_process_line(shopify_operation_name='order_status',
                                                                           shopify_operation_type='export',
                                                                           instance=shopify_instance,
                                                                           process_request_message=False,
                                                                           process_response_message=shopify_order_dict,
                                                                           log_id=log_id,
                                                                           shopify_operation_message=log_message)
                self._cr.commit()
                return True, shopify_order_dict
            if shopify_order_dict.get('financial_status') == 'refunded':
                log_message = 'UPDATE ORDER STATUS: Order is Refunded in Shopify You cannot fulfill Shopify order {0}'.format(
                    sale_order.name)
                picking.message_post(body=log_message)
                self.env['shopify.log.line'].generate_shopify_process_line(shopify_operation_name='order_status',
                                                                           shopify_operation_type='export',
                                                                           instance=shopify_instance,
                                                                           process_request_message=False,
                                                                           process_response_message=shopify_order_dict,
                                                                           log_id=log_id,
                                                                           shopify_operation_message=log_message)
                picking.is_shopify_error = True
                self._cr.commit()
                return True, shopify_order_dict
            return False, shopify_order_dict
        except Exception as Error:
            _logger.info("Error in Request of shopify order for the fulfilment. Error: %s", Error)
            return True, {}

    # def close_shopify_order(self, shopify_order, odoo_order_id, close_order_after_fulfillment=True):
    #     shopify_order.close()
    #     odoo_order_id.write({'shopify_order_closed_at': fields.Datetime.now()})
    #     return True

    def update_order_status_in_shopify(self, shopify_instance, picking_ids=[], log_id=False):
        if not log_id:
            log_id = self.env['shopify.log'].generate_shopify_logs(shopify_operation_name='order_status',
                                                                   shopify_operation_type='export',
                                                                   instance=shopify_instance,
                                                                   shopify_operation_message='Process Started')
        for picking in picking_ids:
            carrier_name = picking.carrier_id.shopify_delivery_source or picking.carrier_id.shopify_delivery_code \
                           or picking.carrier_id.name or ''
            sale_order = picking.sale_id
            shopify_instance.connect_in_shopify()
            shopify_order = shopify.Order.find(sale_order.shopify_order_reference_id)
            is_error, shopify_order_dict = self.fetch_shopify_order_response(shopify_instance, shopify_order, picking,
                                                                             log_id)
            if is_error:
                continue
            order_lines = sale_order.order_line
            if order_lines and order_lines.filtered(
                    lambda s: s.product_id.type != 'service' and not s.shopify_order_line_id):
                log_message = (_(
                    "Order status could not be updated for order %s.\n- Possible reason can be, user may have done changes in order "
                    "manually, after the order was imported Due to that Shopify order line"
                    "reference is missing, which is used to update Shopify order status at Shopify store. ",
                    sale_order.name))
                self.env['shopify.log.line'].generate_shopify_process_line(shopify_operation_name='order_status',
                                                                           shopify_operation_type='export',
                                                                           instance=shopify_instance,
                                                                           process_request_message=False,
                                                                           process_response_message=shopify_order_dict,
                                                                           log_id=log_id,
                                                                           shopify_operation_message=log_message)
                continue

            self.set_fulfillment_order_data(sale_order, shopify_order_dict)

            tracking_numbers, location_with_line_items = sale_order.prepare_tracking_numbers_and_lines_for_fulfilment(
                picking)

            if not location_with_line_items:
                message = "No Order Line Found for the update order shipping status for order [%s]" \
                          % sale_order.name
                _logger.info(message)
                self.env['shopify.log.line'].generate_shopify_process_line(shopify_operation_name='order_status',
                                                                           shopify_operation_type='export',
                                                                           instance=shopify_instance,
                                                                           process_request_message=location_with_line_items,
                                                                           process_response_message=shopify_order_dict,
                                                                           log_id=log_id,
                                                                           shopify_operation_message=message)
                continue

            fulfillment_vals = self.prepare_vals_for_create_shopify_fulfillment(sale_order, picking, carrier_name,
                                                                                location_with_line_items,
                                                                                shopify_instance.notify_customer)

            _logger.info("FROM MAIN METHOD BEFORE POST SALE ORDER: {0}".format(sale_order.name))

            is_error, fulfillment_result, new_fulfillment = self.create_fulfillment_in_shopify(fulfillment_vals,
                                                                                               sale_order, log_id)

            if is_error:
                self.env['shopify.log.line'].generate_shopify_process_line(shopify_operation_name='order_status',
                                                                           shopify_operation_type='export',
                                                                           instance=shopify_instance,
                                                                           process_request_message=fulfillment_vals,
                                                                           process_response_message=False,
                                                                           log_id=log_id,
                                                                           shopify_operation_message=fulfillment_result)
                continue

            if new_fulfillment:
                shopify_fulfillment_result = xml_to_dict(new_fulfillment.to_xml())
                if shopify_fulfillment_result:
                    fulfillment_id = shopify_fulfillment_result.get('fulfillment').get('id') or ''

                picking.write({'updated_status_in_shopify': True, 'shopify_fulfillment_id': fulfillment_id})
                # if True not in [True if line.get('fulfillment_status') == 'partial' else False for line in
                #                 shopify_fulfillment_result.get('fulfillment').get('line_items')]:
                #     self.close_shopify_order(shopify_order, sale_order)
            self._cr.commit()

        log_id.shopify_operation_message = 'Process Has Been Finished'
        if not log_id.shopify_operation_line_ids:
            log_id.unlink()
        return True

    def _prepare_invoice(self):
        res = super(SaleOrder, self)._prepare_invoice()
        if self.shopify_order_reference_id:
            res.update({'instance_id': self.instance_id.id,
                        'is_shopify_multi_payment': self.is_shopify_multi_payment})
        return res


class SaleOrderGraphQLImport(models.Model):
    _inherit = 'sale.order'

    graphql_shopify_total = fields.Monetary(currency_field='currency_id', help='Original Shopify current total.')
    graphql_review_required = fields.Boolean(help='GraphQL import requires manual financial or fulfillment review.')

    def _graphql_import_order(self, instance, data, client, shipped=False):
        """Create an idempotent order using outstanding fulfillment allocations and safe financial validation."""
        remote = legacy_id(data['id'])
        existing = one(self.search([('instance_id', '=', instance.id),
                                    ('shopify_order_reference_id', '=', remote)]), 'order')
        if existing:
            if shipped:
                existing._graphql_import_tracking(data, client)
            existing._graphql_sync_risk(client)
            current = money(data['currentTotalPriceSet'])
            warnings = []
            if not existing.currency_id.is_zero(existing.amount_total - current):
                warnings.append('Existing order total differs: Odoo %.2f, Shopify %.2f; no change made.'
                                % (existing.amount_total, current))
            if existing.graphql_review_required:
                existing.action_queue_shopify_workflow_retry()
                warnings.append('Existing order retained; pending workflow queued for retry.')
            return existing, warnings
        status = (data.get('displayFulfillmentStatus') or '').lower()
        financial = (data.get('displayFinancialStatus') or '').lower()
        partial = status == 'partially_fulfilled'
        digital = digital_order(data)
        if digital:
            partial = False
        if (data.get('cancelledAt') or (not shipped and data.get('closedAt') and not digital) or status == 'restocked' or (not shipped and status == 'fulfilled' and not digital)
                or financial in {'refunded', 'voided'} or (data.get('test') and not instance.graphql_allow_test_orders)
                or (partial and not instance.graphql_partial_orders)):
            return self.browse(), ['Order excluded by fulfillment, cancellation, financial or test-order policy.']
        if (shipped and status != 'fulfilled') or (not shipped and not digital and status not in {'unfulfilled', 'partially_fulfilled', 'in_progress', 'open'}):
            return self.browse(), ['Order has no eligible fulfillment status.']
        if not instance.warehouse_id or instance.warehouse_id.company_id != instance.company_id:
            raise GraphQLError('Configure a warehouse belonging to the Shopify instance company.')
        if instance.bundle_enabled:
            self.env['shopify.bundle']._check_order_groups(instance,data)
        allocations = defaultdict(list)
        if shipped:
            from ..graphql import outbound
            shipments = outbound.fulfillment_details(client, data['id'])
            for shipment in shipments:
                if shipment['status'] != 'SUCCESS':
                    continue
                location_ref = legacy_id((shipment.get('location') or {}).get('id'))
                location = one(self.env['shopify.location'].search([
                    ('instance_id', '=', instance.id), ('shopify_location_id', '=', location_ref)]), 'shipped fulfillment location')
                if not location or not location.warehouse_id or location.warehouse_id.company_id != instance.company_id:
                    raise GraphQLError('Map each fulfilled Shopify location to an Odoo warehouse.')
                for allocation in shipment['lines']:
                    allocations[allocation['lineItem']['id']].append(
                        ({'id': False, 'origin_fulfillment_id': shipment['id']},
                         {'id': False, 'remainingQuantity': allocation['quantity']}, location))
        else:
            shipments = []
            for fulfillment in data['fulfillmentOrders']:
                if fulfillment['status'] not in {'OPEN', 'IN_PROGRESS'}:
                    continue
                location_ref = legacy_id(((fulfillment.get('assignedLocation') or {}).get('location') or {}).get('id'))
                location = one(self.env['shopify.location'].search([
                    ('instance_id', '=', instance.id), ('shopify_location_id', '=', location_ref)]), 'fulfillment location')
                if (not location or not location.graphql_fulfillment_enabled or not location.warehouse_id
                        or location.warehouse_id.company_id != instance.company_id
                        or (location.warehouse_id != instance.warehouse_id and not location.graphql_route_id)):
                    raise GraphQLError('Map and authorize each fulfillment warehouse and alternate outbound route.')
                for allocation in fulfillment['lineItems']:
                    if allocation['remainingQuantity'] > 0:
                        allocations[allocation['lineItem']['id']].append((fulfillment, allocation, location))
        if not allocations and any(line.get('requiresShipping') for line in data['lineItems']):
            raise GraphQLError('No accessible eligible fulfillment allocations; verify fulfillment scopes and holds.')
        currency = self.env['res.currency'].search([('name', '=', data['currencyCode'])], limit=1)
        pricelist = instance.price_list_id or self.env['product.pricelist'].search(
            company_domain(instance) + [('currency_id', '=', currency.id)], limit=1)
        if not currency or not pricelist or pricelist.currency_id != currency:
            raise GraphQLError('Configure a pricelist in the Shopify order currency.')
        partners = self.env['res.partner']
        if data.get('customer'):
            partner = partners._graphql_import_customer(instance, imports.customer(client, data['customer']['id']))
        else:
            # Guest contacts are order-specific and protected by the order transaction/lock.
            address = data.get('billingAddress') or data.get('shippingAddress') or {}
            partner = partners.create({'name': ' '.join(filter(None, [address.get('firstName'), address.get('lastName')]))
                                               or 'Shopify Guest',
                                       'email': data.get('email'), 'phone': data.get('phone'),
                                       'company_id': instance.company_id.id, 'customer_rank': 1})
        billing = partners._graphql_address(instance, partner, data.get('billingAddress'), 'invoice')
        shipping = partners._graphql_address(instance, partner, data.get('shippingAddress'), 'delivery')
        configs = self.env['shopify.financial.status.configuration']
        for gateway in set(data.get('paymentGatewayNames') or []):
            gateway_record = self.env['shopify.payment.gateway'].search(
                [('instance_id', '=', instance.id), ('code', '=', gateway)], limit=1)
            if not gateway_record:
                gateway_record = self.env['shopify.payment.gateway'].create(
                    {'name': gateway, 'code': gateway, 'instance_id': instance.id, 'company_id': instance.company_id.id})
            configs |= self.env['shopify.financial.status.configuration'].search([
                ('instance_id', '=', instance.id), ('payment_gateway_id', '=', gateway_record.id),
                ('financial_status', '=', financial)])
        workflows = configs.sale_auto_workflow_id
        workflow = workflows.browse()
        if workflows and len(configs) == len(set(data.get('paymentGatewayNames') or [])):
            fields_to_compare = ('confirm_sale_order', 'validate_delivery_order', 'create_invoice',
                                 'graphql_reserve_stock', 'graphql_post_invoice', 'graphql_register_payment',
                                 'graphql_export_fulfillment', 'graphql_export_tracking', 'policy_of_picking')
            signatures = {tuple(rec[key] for key in fields_to_compare) for rec in workflows}
            if len(signatures) == 1 and all(rec.company_id == instance.company_id for rec in workflows):
                # Gateway journals can differ, but the order automation flags must agree.
                workflow = workflows[0]
        date = isoparse(data['createdAt']).astimezone(timezone.utc).replace(tzinfo=None)
        vals = {'name': data['name'], 'partner_id': partner.id, 'partner_invoice_id': billing.id, 'partner_shipping_id': shipping.id,
                'company_id': instance.company_id.id, 'warehouse_id': instance.warehouse_id.id,
                'pricelist_id': pricelist.id, 'date_order': date, 'instance_id': instance.id,
                'shopify_order_reference_id': remote, 'shopify_order_number': data['name'],
                'client_order_ref': data['name'], 'financial_status': financial,
                'fulfillment_status': 'fulfilled' if shipped else 'partial' if partial else 'unfulfilled',
                'graphql_shipped_origin': shipped, 'graphql_managed_order': True,
                'graphql_historical_shipment': shipped and instance.graphql_shipped_mode != 'live',
                'graphql_shopify_total': money(data['currentTotalPriceSet']),
                'sale_auto_workflow_id': workflow.id, 'note': data.get('note') or False}
        if workflow and workflow.policy_of_picking:
            vals['picking_policy'] = workflow.policy_of_picking
        if len(configs.payment_term_id) == 1:
            vals['payment_term_id'] = configs.payment_term_id.id
        order = self.create(vals)
        for line in data['lineItems']:
            allocated = allocations.get(line['id'], [])
            if not allocated:
                if line.get('requiresShipping'):
                    continue
                if partial:
                    continue
                # Non-shipping services have no physical fulfillment allocation.
                qty = line.get('currentQuantity', 0)
                if qty:
                    self._graphql_order_line(order, instance, line, qty, data, client)
                continue
            if sum(item[1]['remainingQuantity'] for item in allocated) > line['currentQuantity']:
                raise GraphQLError('Fulfillment quantities exceed current order line quantity.')
            for fulfillment, allocation, location in allocated:
                self._graphql_order_line(order, instance, line, allocation['remainingQuantity'], data, client,
                                         fulfillment, allocation, location)
        if not order.order_line:
            raise GraphQLError('No eligible sale order lines.')
        # A partial order must not recharge full original shipping; finance reviews the draft.
        if not partial:
            for line in data['shippingLines']:
                amount = money(line.get('discountedPriceSet'))
                if amount:
                    self._graphql_create_line(order, instance, instance.shopify_shipping_product_id,
                                              line['title'], 1, amount, 0, line.get('taxLines', []), data, delivery=True,
                                              extra={'graphql_shipping_line_ref': legacy_id(line.get('id'))})
        warnings = []
        if partial:
            warnings.append('Partial fulfillment: only outstanding quantities imported; review financial totals.')
        if not currency.is_zero(order.amount_total - order.graphql_shopify_total):
            warnings.append('Total mismatch: Odoo %.2f, Shopify %.2f; review discounts, taxes and charges.'
                            % (order.amount_total, order.graphql_shopify_total))
        if not workflow:
            warnings.append('No unique configured payment workflow; order left in draft.')
        if shipped:
            order.graphql_shipment_data = __import__('json').dumps(shipments)
            if instance.graphql_shipped_mode != 'live':
                warnings.append('Historical shipped order imported in draft; no stock or accounting transactions created.')
        if partial:
            order.graphql_review_required = True
        order._graphql_sync_risk(client)
        try:
            order._graphql_check_risk()
        except GraphQLError as error:
            warnings.append(str(error))
        order.graphql_review_required = bool(warnings)
        if workflow and workflow.confirm_sale_order and not warnings:
            try:
                with self.env.cr.savepoint():
                    order._graphql_apply_workflow(data)
                    order.date_order = date
            except Exception as error:
                order.graphql_review_required = True
                outcome(instance, 'invoice', order.shopify_order_reference_id, order, error)
                warnings.append(str(error) if isinstance(error, GraphQLError) else
                                '%s: %s' % (type(error).__name__, sanitize(str(error), (instance.shopify_pwd,instance.shopify_secret_key),key='local_error')))
        return order, warnings

    def _graphql_order_line(self, order, instance, line, quantity, data, client,
                            fulfillment=False, allocation=False, location=False):
        """Resolve variant mapping or import a missing product only when enabled."""
        item_model = self.env['shopify.product.listing.item']
        variant = legacy_id((line.get('variant') or {}).get('id'))
        remote = legacy_id((line.get('product') or {}).get('id'))
        if line.get('isGiftCard'):
            product = instance.shopify_gift_product_id
        elif not variant and not remote:
            product = instance.shopify_custom_storable_product_id if line.get('requiresShipping') else instance.shopify_custom_product_id
        else:
            item = one(item_model.search([('shopify_instance_id', '=', instance.id),
                                          ('shopify_product_variant_id', '=', variant)]), 'order variant') if variant else item_model.browse()
            if not item and remote and (instance.create_product_if_not_found or line.get('sku')):
                self.env['shopify.product.listing']._graphql_import(
                    instance, imports.product(client, remote, instance.is_sync_images),
                    allow_create=instance.create_product_if_not_found)
                item = one(item_model.search([('shopify_instance_id', '=', instance.id),
                                              ('shopify_product_variant_id', '=', variant)]), 'order variant')
            product = item.product_id
        if not product:
            raise GraphQLError('Order product not mapped; import products or enable missing-product creation.')
        original = money(line['originalUnitPriceSet'])
        allocation_total = sum(money(discount['allocatedAmountSet']) for discount in line.get('discountAllocations', []))
        discount = allocation_total * 100 / (original * line['quantity']) if original and line['quantity'] else 0
        if not 0 <= discount <= 100:
            raise GraphQLError('Order discount is outside supported percentage range.')
        vals = {'shopify_order_line_id': legacy_id(line['id']), 'is_gift_card_line': line.get('isGiftCard', False)}
        group = line.get('lineItemGroup')
        if group:
            vals.update({'shopify_bundle_group_ref':group['id'],'shopify_bundle_variant_ref':legacy_id(group.get('variantId')),
                         'shopify_bundle_order_qty':group['quantity'],'shopify_bundle_title':group.get('title'),
                         'shopify_bundle_component_ref':variant})
        if fulfillment:
            vals.update({'shopify_fulfillment_order_id': legacy_id(fulfillment['id']),
                         'shopify_fulfillment_line_item_id': legacy_id(allocation['id']),
                         'shopify_location_id': location.id,
                         'graphql_origin_fulfillment_id': legacy_id(fulfillment.get('origin_fulfillment_id'))})
        self._graphql_create_line(order, instance, product, line.get('title') or line['name'], quantity, original, discount,
                                  line.get('taxLines', []), data, extra=vals)

    def _graphql_create_line(self, order, instance, product, name, quantity, price, discount, taxes, data,
                             delivery=False, extra=None):
        """Create a sale line with the configured tax policy and explicit Shopify discount."""
        if not product or (product.company_id and product.company_id != instance.company_id):
            raise GraphQLError('Required order product is not configured for this company.')
        line_model = self.env['sale.order.line']
        vals = {'order_id': order.id, 'product_id': product.id, 'name': name, 'product_uom_qty': quantity,
                'price_unit': price, 'discount': discount, 'is_delivery': delivery}
        if instance.apply_tax_in_order == 'create_shopify_tax':
            tax_ids = []
            for tax in taxes:
                rate = float(tax['rate']) * 100
                included = bool(data['taxesIncluded'])
                label = '%s (%s%% %s)' % (tax['title'], rate, 'included' if included else 'excluded')
                tax_model = self.env['account.tax'].with_company(instance.company_id)
                tax_record = tax_model.search([('company_id', '=', instance.company_id.id),
                                               ('name', '=', label), ('amount', '=', rate),
                                               ('type_tax_use', '=', 'sale')], limit=1)
                if not tax_record:
                    tax_vals = {'company_id': instance.company_id.id, 'name': label, 'amount': rate,
                                'amount_type': 'percent', 'type_tax_use': 'sale'}
                    if 'price_include_override' in tax_model._fields:
                        tax_vals['price_include_override'] = 'tax_included' if included else 'tax_excluded'
                    else:
                        tax_vals['price_include'] = included
                    tax_record = tax_model.create(tax_vals)
                tax_ids.append(tax_record.id)
            vals['tax_ids' if 'tax_ids' in line_model._fields else 'tax_id'] = [Command.set(tax_ids)]
        vals.update(extra or {})
        return line_model.create(vals)


class SaleOrderGraphQLFulfillment(models.Model):
    _inherit = 'sale.order'

    def update_order_status_in_shopify(self, shopify_instance, picking_ids=None, log_id=False):
        """Route the existing manual shipping action to durable GraphQL jobs."""
        jobs = self.env['shopify.graphql.outbound.job']
        for picking in picking_ids or self.env['stock.picking']:
            if picking.instance_id != shopify_instance:
                raise GraphQLError('Shopify instance mismatch.')
            jobs |= jobs.enqueue(shopify_instance, 'tracking' if picking.shopify_fulfillment_id else 'fulfillment', picking=picking)
        jobs.action_process()
        return True


class SaleOrderGraphQLAccounting(models.Model):
    _inherit = 'sale.order'

    graphql_managed_order = fields.Boolean(copy=False, help='Order created through Phase 2 GraphQL workflow.')
    graphql_historical_shipment = fields.Boolean(copy=False, help='Historical at import time; never auto-post inventory or accounting.')
    graphql_shipped_origin = fields.Boolean(copy=False, help='Imported fulfilled order; never export deliveries back to Shopify.')
    graphql_shipment_data = fields.Text(copy=False, help='Shopify shipment references and tracking metadata.')
    graphql_workflow_complete = fields.Boolean(copy=False, help='Configured GraphQL accounting workflow completed.')

    def _graphql_import_tracking(self, data, client):
        """Retain shipment metadata; update only pickings with exact existing fulfillment IDs."""
        self.ensure_one()
        shipments = outbound.fulfillment_details(client, data['id'])
        self.graphql_shipment_data = json.dumps(shipments)
        for shipment in shipments:
            tracking = [entry['number'] for entry in shipment.get('trackingInfo', []) if entry.get('number')]
            picks = self.picking_ids.filtered(lambda p: p.shopify_fulfillment_id == legacy_id(shipment['id']))
            if len(picks) == 1 and tracking:
                picks.carrier_tracking_ref = ', '.join(tracking)

    def action_queue_shopify_workflow_retry(self):
        """Queue failed workflows without replaying the original order import."""
        failed = self.filtered('graphql_review_required')
        if failed:
            return self.env['shopify.retry.record']._queue_targets(failed)
        return self.action_graphql_resume_workflow()

    def action_graphql_resume_workflow(self):
        """Run safe workflow retry after delivery or manual configuration correction."""
        for order in self:
            instance = order.instance_id
            if not instance or not instance.active or managed(order) or not order.shopify_order_reference_id or not instance._graphql_lock():
                continue
            log = self.env['shopify.log'].with_context(company_id=instance.company_id.id).generate_shopify_logs(
                'order', 'update', instance, 'GraphQL workflow retry')
            failure = False
            try:
                client = instance._graphql_client()
                order._graphql_sync_risk(client)
                with self.env.cr.savepoint():
                    order._graphql_apply_workflow(imports.order(client, order.shopify_order_reference_id))
                message = 'Order workflow processed for %s.' % order.id
                failed = False
            except Exception as error:
                failure = error
                order.graphql_review_required = True
                message = str(error) if isinstance(error, GraphQLError) else 'Workflow failed (%s).' % type(error).__name__
                failed = True
            self.env['shopify.log.line'].create({'shopify_operation_id': log.id, 'instance_id': instance.id,
                'shopify_operation_name': 'order', 'shopify_operation_type': 'update',
                'shopify_operation_message': message, 'fault_operation': failed})
            outcome(instance, 'invoice', order.shopify_order_reference_id, order, failure, log)
        return True

    @api.model
    def _cron_graphql_accounting(self):
        """Resume deferred invoicing after warehouse delivery, excluding orders flagged for manual review."""
        for instance in self.env['shopify.instance.integration'].search([]):
            orders = self.search([('instance_id', '=', instance.id), ('state', '=', 'sale'), ('graphql_managed_order', '=', True),
                                  ('graphql_review_required', '=', False), ('graphql_workflow_complete', '=', False),
                                  ('sale_auto_workflow_id.create_invoice', '=', True),
                                  ('invoice_status', '=', 'to invoice'), ('graphql_shipped_origin', '=', False),
                                  ('graphql_shopify_total', '>', 0)], limit=max(1, min(50, instance.graphql_outbound_batch or 25)))
            orders.action_graphql_resume_workflow()

    def _graphql_apply_workflow(self, data):
        """Confirm, reserve, validate eligible imported shipments and create/account invoices safely."""
        self.ensure_one()
        instance = self.instance_id
        workflow = self.sale_auto_workflow_id
        if not workflow or workflow.company_id != self.company_id:
            raise GraphQLError('Configure a company-specific Shopify sales workflow.')
        if self.graphql_historical_shipment or (self.graphql_shipped_origin and instance.graphql_shipped_mode != 'live'):
            raise GraphQLError('Historical order: stock and accounting automation are blocked.')
        if not self.graphql_managed_order:
            raise GraphQLError('Existing order requires manual accounting reconciliation before Phase 2 automation.')
        if self.fulfillment_status == 'partial':
            raise GraphQLError('Partial financial reconciliation is required before automation.')
        if not self.currency_id.is_zero(self.amount_total - money(data['currentTotalPriceSet'])):
            raise GraphQLError('Shopify/Odoo totals differ; reconcile before accounting.')
        if data.get('cancelledAt') or data.get('displayFinancialStatus') in {'REFUNDED', 'VOIDED', 'PARTIALLY_REFUNDED'}:
            raise GraphQLError('Cancelled or refunded order requires manual reconciliation.')
        if workflow.confirm_sale_order and self.state in ('draft', 'sent'):
            self.action_confirm()
        if self.state != 'sale':
            return
        if workflow.graphql_reserve_stock:
            self.picking_ids.filtered(lambda p: p.state in {'confirmed', 'waiting', 'partially_available'}).action_assign()
        if self.graphql_shipped_origin and workflow.validate_delivery_order:
            self._graphql_validate_imported_delivery()
        if workflow.create_invoice:
            self._graphql_invoice_and_pay(data, workflow)
        complete = not workflow.create_invoice or bool(self.invoice_ids.filtered(lambda inv: inv.state != 'cancel'))
        self.write({'graphql_review_required': False, 'graphql_workflow_complete': complete})

    def _graphql_validate_imported_delivery(self):
        """Validate only reserved, untracked, exact Shopify-origin quantities; use standard Odoo workflow."""
        self.ensure_one()
        for picking in self.picking_ids.filtered(lambda p: p.location_dest_id.usage == 'customer'
                                                 and p.state not in {'done', 'cancel'}):
            if picking.state != 'assigned':
                picking.action_assign()
            if picking.state != 'assigned':
                raise GraphQLError('Shipment stock is not fully reserved; manual validation required.')
            moves = picking.move_ids.filtered(lambda m: m.state != 'cancel')
            if any(m.product_id.tracking != 'none' or m.quantity < m.product_uom_qty
                   or not m.sale_line_id.graphql_origin_fulfillment_id for m in moves):
                raise GraphQLError('Shipment quantity, lot/serial or origin requires manual validation.')
            picking.graphql_imported_shipment = True
            refs = set(moves.sale_line_id.mapped('graphql_origin_fulfillment_id'))
            if len(refs) == 1:
                picking.shopify_fulfillment_id = refs.pop()
            for move in moves:
                move.quantity = move.product_uom_qty
                move.picked = True
            result = picking.button_validate()
            if picking.state != 'done' or isinstance(result, dict):
                raise GraphQLError('Delivery validation requires manual stock wizard or backorder review.')
            picking.updated_status_in_shopify = True

    def _graphql_invoice_and_pay(self, data, workflow):
        """Respect invoiceable quantities; only post/register exact, fully reconciled invoices."""
        self.ensure_one()
        if self.invoice_status == 'to invoice':
            self._create_invoices()
        invoices = self.invoice_ids.filtered(lambda inv: inv.state != 'cancel' and inv.move_type == 'out_invoice')
        if not invoices:
            # Delivered-quantity invoicing is deferred until warehouse processing.
            return
        if not workflow.graphql_post_invoice:
            return
        if len(invoices) != 1 or not self.currency_id.is_zero(invoices.amount_total - money(data['currentTotalPriceSet'])):
            raise GraphQLError('Invoice total or partial invoice requires manual reconciliation.')
        invoice = invoices
        if invoice.state == 'draft':
            invoice.action_post()
        if workflow.graphql_register_payment:
            self._graphql_register_transactions(data, invoice)

    def _graphql_register_transactions(self, data, invoice):
        """Register successful captures/sales once by remote ID, using mapped clearing journals."""
        self.ensure_one()
        instance = self.instance_id
        transactions = self.env['shopify.order.payment.transactions']
        if len(data.get('transactions', [])) >= 100:
            raise GraphQLError('Transaction list may be truncated; reconcile manually.')
        eligible = [txn for txn in data.get('transactions', []) if txn['status'] == 'SUCCESS'
                    and txn['kind'] in {'SALE', 'CAPTURE'}]
        if data.get('displayFinancialStatus') not in {'PAID', 'PARTIALLY_PAID'}:
            return
        # Refunds, gift cards and other nonstandard tenders need explicit accounting review.
        if any(t['kind'] == 'REFUND' and t['status'] == 'SUCCESS' for t in data.get('transactions', [])):
            raise GraphQLError('Refund transactions require manual reconciliation.')
        for txn in eligible:
            ref = legacy_id(txn['id'])
            mapping = one(transactions.search([('sale_order_id.instance_id', '=', instance.id),
                                                ('payment_transaction_id', '=', ref)]), 'payment transaction')
            if mapping and mapping.sale_order_id != self:
                raise GraphQLError('Transaction reference belongs to another sales order.')
            if mapping and mapping.graphql_payment_id:
                continue
            if mapping and not mapping.graphql_payment_id:
                raise GraphQLError('Legacy payment transaction must be reconciled manually before registration.')
            amount = money(txn['amountSet'])
            code = txn['amountSet']['shopMoney']['currencyCode']
            if code != invoice.currency_id.name or amount <= 0:
                raise GraphQLError('Payment currency or amount requires reconciliation.')
            gateway = one(self.env['shopify.payment.gateway'].search([('instance_id', '=', instance.id),
                            ('code', '=', txn['gateway'])]), 'payment gateway')
            config = one(self.env['shopify.financial.status.configuration'].search([
                ('instance_id', '=', instance.id), ('payment_gateway_id', '=', gateway.id),
                ('financial_status', '=', data['displayFinancialStatus'].lower())]), 'financial workflow')
            workflow = config.sale_auto_workflow_id
            journal = workflow.journal_id
            if not gateway or not workflow.graphql_register_payment or not journal or journal.company_id != self.company_id:
                raise GraphQLError('Map each payment gateway to an authorized clearing journal.')
            if 'gift' in txn['gateway'].lower() or 'store_credit' in txn['gateway'].lower():
                raise GraphQLError('Gift card/store credit requires separate liability reconciliation.')
            methods = journal.inbound_payment_method_line_ids
            if len(methods) != 1:
                raise GraphQLError('Configure a single inbound payment method on the clearing journal.')
            if invoice.currency_id.compare_amounts(amount, invoice.amount_residual) > 0:
                raise GraphQLError('Payment exceeds outstanding amount; reconcile existing payments.')
            date = isoparse(txn['processedAt']).astimezone(timezone.utc).date() if txn.get('processedAt') else fields.Date.context_today(self)
            payment_wizard = self.env['account.payment.register'].with_context(active_model='account.move', active_ids=invoice.ids).create({
                'journal_id': journal.id, 'payment_method_line_id': methods.id, 'amount': amount, 'payment_date': date,
                'currency_id': invoice.currency_id.id})
            payment = payment_wizard._create_payments()
            if len(payment) != 1:
                raise GraphQLError('Payment wizard did not create exactly one payment.')
            transactions.create({'sale_order_id': self.id, 'payment_transaction_id': ref,
                'payment_gateway_id': gateway.id, 'auto_workflow_id': workflow.id, 'amount': amount,
                'graphql_payment_id': payment.id, 'graphql_transaction_state': 'registered',
                'graphql_currency_id': invoice.currency_id.id, 'graphql_transaction_kind': txn['kind'],
                'graphql_processed_at': isoparse(txn['processedAt']).astimezone(timezone.utc).replace(tzinfo=None) if txn.get('processedAt') else False})


class SaleOrderGraphQLPayments(models.Model):
    _inherit = 'sale.order'

    def _graphql_import_transactions(self, data):
        """Upsert observed transactions, preserving old payment mappings and pending statuses."""
        self.ensure_one()
        records = self.env['shopify.order.payment.transactions']
        if len(data.get('transactions', [])) >= 100:
            raise GraphQLError('Shopify transaction list might be truncated; review before accounting.')
        for txn in data.get('transactions', []):
            ref = legacy_id(txn['id'])
            existing = one(records.search([('sale_order_id.instance_id', '=', self.instance_id.id),
                                           ('payment_transaction_id', '=', ref)]), 'payment transaction')
            if existing and existing.sale_order_id != self:
                raise GraphQLError('Transaction belongs to another order.')
            gateway_name = txn.get('gateway') or 'no_payment_gateway'
            gateway, _ = self.env['shopify.payment.gateway'].search_or_create_payment_gateway(self.instance_id, gateway_name)
            try:
                amount = phase3.payment_amount(txn, self.currency_id.name)
                currency = self.currency_id
            except GraphQLError:
                source = (txn.get('amountSet') or {}).get('presentmentMoney') or (txn.get('amountSet') or {}).get('shopMoney') or {}
                amount = float(validation.decimal_amount(source.get('amount') or 0))
                currency = self.env['res.currency'].with_context(active_test=False).search([('name', '=', source.get('currencyCode'))], limit=1)
            vals = {'sale_order_id': self.id, 'payment_transaction_id': ref, 'payment_gateway_id': gateway.id,
                    'amount': amount, 'graphql_currency_id': currency.id, 'graphql_transaction_kind': txn['kind'],
                    'graphql_remote_status': txn['status'], 'graphql_parent_ref': legacy_id((txn.get('parentTransaction') or {}).get('id')),
                    'graphql_processed_at': remote_date(txn.get('processedAt'))}
            if existing:
                if existing.graphql_payment_id and (not self.currency_id.is_zero(existing.amount - amount) or existing.graphql_currency_id != currency):
                    raise GraphQLError('Previously registered transaction amount/currency differs; manual review required.')
                existing.write(vals)
            else:
                existing = records.create(dict(vals, graphql_phase3_imported=True))
            records |= existing
        self.is_shopify_multi_payment = bool(records)
        return records

    def _graphql_reconcile_transactions(self, data, register=True):
        """Import and allocate successful customer payments without counting authorizations twice."""
        self.ensure_one()
        self._graphql_check_risk()
        if self.graphql_cancel_state != 'none' or self.graphql_historical_cancelled:
            raise GraphQLError('Cancelled orders require separate refund reconciliation.')
        if not self.currency_id.is_zero(self.amount_total - money(data['currentTotalPriceSet'])):
            raise GraphQLError('Order total has changed; reconcile sale and refunds before receiving payments.')
        records = self._graphql_import_transactions(data)
        invoices = self.invoice_ids.filtered(lambda inv: inv.move_type == 'out_invoice' and inv.state == 'posted')
        warnings = []
        captures = records.filtered(lambda rec: rec.graphql_transaction_kind in ('SALE', 'CAPTURE') and rec.graphql_remote_status == 'SUCCESS')
        if any(rec.graphql_currency_id != self.currency_id for rec in captures) or self.currency_id.compare_amounts(sum(captures.mapped('amount')), self.amount_total) > 0:
            raise GraphQLError('Successful captured amounts/currencies exceed or conflict with order total.')
        for record in records.filtered(lambda rec: rec.graphql_transaction_kind in ('SALE', 'CAPTURE') and rec.graphql_remote_status == 'SUCCESS'):
            try:
                with self.env.cr.savepoint():
                    if record.graphql_currency_id != self.currency_id:
                        raise GraphQLError('Transaction currency differs from order; manual currency review.')
                    if record.amount <= 0:
                        raise GraphQLError('Invalid payment amount.')
                    if register:
                        record._graphql_post_payment(invoices)
                    elif record.graphql_payment_id:
                        record._graphql_reconcile_payment(invoices)
            except Exception as error:
                message = str(error) if isinstance(error, GraphQLError) else 'Payment processing failed (%s).' % type(error).__name__
                record.graphql_accounting_message = message
                warnings.append(message)
                report(self.instance_id, 'payment' if register else 'reconcile', record.payment_transaction_id, message)
            else:
                report(self.instance_id, 'payment' if register else 'reconcile', record.payment_transaction_id)
        return warnings

    def _graphql_invoice_and_pay(self, data, workflow):
        """Create only invoiceable quantities, post within sale total, and allocate captured payments oldest first."""
        self.ensure_one()
        if self.invoice_status == 'to invoice':
            self._create_invoices()
        invoices = self.invoice_ids.filtered(lambda inv: inv.state != 'cancel' and inv.move_type == 'out_invoice')
        if self.currency_id.compare_amounts(sum(invoices.mapped('amount_total')), self.amount_total) > 0:
            raise GraphQLError('Cumulative invoices exceed Shopify order total.')
        if any(inv.company_id != self.company_id or inv.currency_id != self.currency_id or inv.commercial_partner_id != self.partner_id.commercial_partner_id for inv in invoices):
            raise GraphQLError('Invoice company, currency or customer differs from order.')
        if workflow.graphql_post_invoice:
            invoices.filtered(lambda inv: inv.state == 'draft').action_post()
        if workflow.graphql_register_payment:
            warnings = self._graphql_reconcile_transactions(data)
            if warnings:
                self.graphql_review_required = True
                self.message_post(body='Shopify accounting requires review; see transaction mappings.')
        return True


class SaleOrderGraphQLRiskCancellation(models.Model):
    _inherit = 'sale.order'

    graphql_cancel_state = fields.Selection([('none', 'Not cancelled'), ('review', 'Cancellation review'),
                                             ('cancelled', 'Shopify cancellation processed')],
                                            default='none', copy=False)
    graphql_cancelled_at = fields.Datetime(copy=False)
    graphql_cancel_reason = fields.Char(copy=False)
    graphql_historical_cancelled = fields.Boolean(copy=False, help='Historical cancelled order: no accounting or stock automation.')
    graphql_risk_level = fields.Char(copy=False)
    graphql_risk_recommendation = fields.Char(copy=False)
    graphql_risk_state = fields.Selection([('unknown', 'Unavailable'), ('clear', 'Policy clear'), ('review', 'Review required'),
                                          ('approved', 'Approved'), ('rejected', 'Rejected')], default='unknown', copy=False)
    graphql_risk_fingerprint = fields.Char(copy=False)
    graphql_risk_reviewed_by = fields.Many2one('res.users', copy=False)
    graphql_risk_reviewed_at = fields.Datetime(copy=False)
    graphql_risk_synced_at = fields.Datetime(copy=False)

    def _graphql_sync_risk(self, client):
        """Persist actual Shopify recommendations and retain approval only for unchanged assessments."""
        self.ensure_one()
        try:
            risk = phase3.risk(client, self.shopify_order_reference_id)
        except GraphQLError as error:
            report(self.instance_id, 'risk', self.shopify_order_reference_id, str(error))
            risk = None
        else:
            report(self.instance_id, 'risk', self.shopify_order_reference_id)
        fingerprint = hashlib.sha256(json.dumps(risk, sort_keys=True).encode()).hexdigest()
        assessments = (risk or {}).get('assessments') or []
        levels = [entry.get('riskLevel') for entry in assessments]
        priority = {'HIGH': 3, 'MEDIUM': 2, 'LOW': 1}
        level = max((entry for entry in levels if entry), key=lambda item: priority.get(item, 0), default='UNKNOWN')
        recommendation = (risk or {}).get('recommendation') or 'UNKNOWN'
        hold = phase3.risk_requires_review(risk, self.instance_id.graphql_risk_policy)
        state = 'review' if hold else 'clear' if risk and recommendation != 'UNKNOWN' else 'unknown'
        if self.graphql_risk_fingerprint == fingerprint and self.graphql_risk_state in ('approved', 'rejected'):
            state = self.graphql_risk_state
        values = {'graphql_risk_level': level, 'graphql_risk_recommendation': recommendation,
                  'graphql_risk_state': state, 'graphql_risk_fingerprint': fingerprint,
                  'graphql_risk_synced_at': fields.Datetime.now(), 'is_order_risky': state in ('review', 'rejected')}
        if self.graphql_risk_fingerprint != fingerprint:
            values.update({'graphql_risk_reviewed_by': False, 'graphql_risk_reviewed_at': False})
        super(SaleOrderGraphQLRiskCancellation, self).write(values)
        model = self.env['shopify.risk.order']
        for assessment in assessments:
            provider = (assessment.get('provider') or {}).get('title') or 'Shopify'
            key = hashlib.sha256(json.dumps(assessment, sort_keys=True).encode()).hexdigest()
            record = model.search([('odoo_order_id', '=', self.id), ('graphql_assessment_key', '=', key)], limit=1)
            if not record:
                model.create({'name': self.shopify_order_reference_id, 'odoo_order_id': self.id,
                              'graphql_assessment_key': key, 'graphql_risk_level': assessment.get('riskLevel'),
                              'graphql_recommendation': recommendation, 'source': provider,
                              'message': '\n'.join(fact.get('description') or '' for fact in assessment.get('facts', [])),
                              'recommendation': {'ACCEPT': 'accept', 'INVESTIGATE': 'investigate',
                                                 'CANCEL': 'cancel'}.get(recommendation, 'investigate')})
        return state

    def _graphql_check_risk(self):
        """Block automated operations in a risk hold, unless authorized review approved the assessment."""
        self.ensure_one()
        policy = self.instance_id.graphql_risk_policy
        if self.graphql_risk_state == 'rejected' or (policy != 'disabled' and self.graphql_risk_state == 'review'):
            raise GraphQLError('Shopify order risk review required.')
        if policy in ('high_unknown', 'medium_unknown') and self.graphql_risk_state == 'unknown':
            raise GraphQLError('Shopify risk unavailable; review required.')

    def write(self, vals):
        """Protect approval audit fields from direct nonmanager RPC edits."""
        protected = {'graphql_risk_state', 'graphql_risk_reviewed_by', 'graphql_risk_reviewed_at',
                     'graphql_risk_fingerprint', 'graphql_risk_synced_at', 'graphql_risk_recommendation', 'graphql_risk_level'}
        if protected.intersection(vals) and not self.env.user.has_group('sales_team.group_sale_manager'):
            raise AccessError('Risk assessment and approval fields can only be updated by the authorized workflow.')
        return super().write(vals)

    def _graphql_risk_review(self, state):
        """Record authorized approval/rejection with current fingerprint and audit chatter."""
        if not self.env.user.has_group('sales_team.group_sale_manager'):
            raise AccessError('Sales manager permission is required for risk review.')
        for order in self.filtered('instance_id'):
            if not order.instance_id._graphql_lock():
                raise UserError('Shopify instance is busy; retry the risk review.')
            if not order.graphql_risk_fingerprint:
                raise UserError('Synchronize the current Shopify risk assessment before approval.')
            order.write({'graphql_risk_state': state, 'graphql_risk_reviewed_by': self.env.user.id,
                         'graphql_risk_reviewed_at': fields.Datetime.now(), 'is_order_risky': state == 'rejected'})
            order.message_post(body='Shopify order risk review: %s.' % state)
        return True

    def action_graphql_approve_risk(self):
        """Approve the current risk assessment; resume workflow separately."""
        return self._graphql_risk_review('approved')

    def action_graphql_reject_risk(self):
        """Reject further automatic processing, without issuing refunds or cancellation."""
        return self._graphql_risk_review('rejected')

    def _graphql_apply_workflow(self, data):
        """Refresh risk before Phase 2's native stock and accounting workflow."""
        self.ensure_one()
        if self.graphql_historical_cancelled or self.graphql_cancel_state != 'none' or data.get('cancelledAt'):
            raise GraphQLError('Shopify cancellation requires separate handling.')
        if not self.graphql_risk_synced_at:
            self._graphql_sync_risk(self.instance_id._graphql_client())
        self._graphql_check_risk()
        result = super()._graphql_apply_workflow(data)
        if self.shopify_payment_transactions_ids.filtered(lambda rec: rec.graphql_accounting_message and
                rec.graphql_remote_status == 'SUCCESS' and not rec.graphql_payment_id):
            self.graphql_review_required = True
        # Revisit remaining invoiceable deliveries rather than marking first invoice as final.
        if self.sale_auto_workflow_id.create_invoice and self.invoice_status != 'invoiced':
            self.graphql_workflow_complete = False
        return result

    def _graphql_historical_cancel(self, instance, data, client):
        """Record an absent cancelled order as a nonconfirmed historical document."""
        currency = self.env['res.currency'].search([('name', '=', data['currencyCode'])], limit=1)
        pricelist = instance.price_list_id
        if not currency or not pricelist or pricelist.currency_id != currency or not instance.warehouse_id:
            raise GraphQLError('Historical cancellation requires matching pricelist and warehouse.')
        partners = self.env['res.partner']
        if data.get('customer'):
            partner = partners._graphql_import_customer(instance, imports.customer(client, data['customer']['id']))
        else:
            address = data.get('billingAddress') or data.get('shippingAddress') or {}
            partner = partners.create({'name': ' '.join(filter(None, [address.get('firstName'), address.get('lastName')])) or 'Shopify Guest',
                                       'company_id': instance.company_id.id, 'email': data.get('email')})
        order = self.create({'partner_id': partner.id, 'company_id': instance.company_id.id,
            'warehouse_id': instance.warehouse_id.id, 'pricelist_id': pricelist.id, 'instance_id': instance.id,
            'shopify_order_reference_id': legacy_id(data['id']), 'shopify_order_number': data['name'],
            'client_order_ref': data['name'], 'date_order': remote_date(data['createdAt']),
            'financial_status': (data.get('displayFinancialStatus') or '').lower(),
            'fulfillment_status': (data.get('displayFulfillmentStatus') or '').lower(),
            'graphql_historical_cancelled': True, 'graphql_managed_order': True, 'graphql_shopify_total': money(data['currentTotalPriceSet'])})
        for line in data['lineItems']:
            if line['quantity'] > 0:
                self._graphql_order_line(order, instance, line, line['quantity'], data, client)
        order.action_cancel()
        if order.state != 'cancel':
            raise GraphQLError('Historical cancellation could not be completed in Odoo.')
        return order

    def _graphql_cancel_order(self, instance, data, client):
        """Preserve completed deliveries and posted accounting; cancel only configured eligible records."""
        ref = legacy_id(data['id'])
        if not data.get('cancelledAt'):
            return self.browse(), ['Order is not cancelled in Shopify.']
        order = one(self.search([('instance_id', '=', instance.id), ('shopify_order_reference_id', '=', ref)]), 'cancelled order')
        if not order:
            if not instance.graphql_historical_cancel:
                return self.browse(), ['Unmapped cancelled Shopify order ignored by policy.']
            order = self._graphql_historical_cancel(instance, imports.order(client, ref), client)
        order.write({'graphql_cancel_state': 'review', 'graphql_cancelled_at': remote_date(data['cancelledAt']),
                     'graphql_cancel_reason': data.get('cancelReason'), 'graphql_review_required': True,
                     'graphql_workflow_complete': False})
        warnings = []
        done = order.picking_ids.filtered(lambda p: p.state == 'done' and p.location_dest_id.usage == 'customer')
        posted = order.invoice_ids.filtered(lambda inv: inv.state == 'posted')
        # Cancel only sales outbound operations, not independent customer returns.
        pending = order.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel') and p.location_id.usage != 'customer')
        if pending and instance.graphql_cancel_pending_delivery:
            pending.action_cancel()
        elif pending:
            warnings.append('Pending shipments require manual cancellation.')
        if done or posted:
            warnings.append('Completed deliveries or posted invoices preserved; review remaining sales quantities and actual refunds separately.')
        elif instance.graphql_cancel_orders or order.graphql_historical_cancelled:
            drafts = order.invoice_ids.filtered(lambda inv: inv.state == 'draft')
            if drafts and instance.graphql_cancel_draft_invoice:
                drafts.button_cancel()
            elif drafts:
                warnings.append('Draft invoices require review before sales order cancellation.')
            if not warnings and order.state != 'cancel':
                order.action_cancel()
                if order.state != 'cancel':
                    warnings.append('Odoo requires manual sales order cancellation confirmation.')
        elif order.state != 'cancel':
            warnings.append('Automatic sales order cancellation is disabled.')
        order.graphql_cancel_state = 'review' if warnings else 'cancelled'
        if instance.graphql_cancel_refunds and not order.graphql_historical_cancelled:
            # Queue the separate refund operation; never issue a refund based on cancellation alone.
            self.env['shopify.graphql.inbound.job'].enqueue(instance, 'refund', ref)
        return order, warnings
