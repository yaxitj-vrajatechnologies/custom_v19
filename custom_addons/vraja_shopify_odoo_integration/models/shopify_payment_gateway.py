"""Odoo model: shopify.payment.gateway. All connector implementations are maintained here."""
import json
import time
from datetime import datetime, timedelta
from odoo import models, fields
from .. import shopify
from ..shopify.pyactiveresource.connection import ClientError
from ..graphql import inbound as phase3
from ..graphql.client import GraphQLError
from ..graphql.model_helpers import one

class ShopifyPaymentGateway(models.Model):
    _name = 'shopify.payment.gateway'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Payment Gateway'

    name = fields.Char(string='Name', help='Enter Name', copy=False, tracking=True)
    code = fields.Char(string='Code', help='Enter Code', copy=False, tracking=True)
    instance_id = fields.Many2one('shopify.instance.integration', string='Instance', copy=False, tracking=True)
    company_id = fields.Many2one('res.company', string='Company', help='Select company', copy=False, tracking=True,
                                 default=lambda self: self.env.user.company_id)

    def import_payment_gateway(self, instance):
        """
        This method import payment gateway through Order API.
        """
        log_id = self.env['shopify.log'].generate_shopify_logs('gateway', 'import', instance, 'Process Started')
        results = []
        try:
            results = shopify.Order().find(status="open", updated_at_min=datetime.now() - timedelta(7),
                                           updated_at_max=datetime.now(), fields=['payment_gateway_names'], limit=250)
        except (ClientError, Exception) as error:
            message = "Error occurred while importing gateways"
            if isinstance(error, ClientError) and hasattr(error, "response"):
                if error.response.code == 429 and error.response.msg == "Too Many Requests":
                    time.sleep(int(float(error.response.headers.get('Retry-After', 5))))
                    results = shopify.Order().find(status="open", updated_at_min=datetime.now() - timedelta(7),
                                                   updated_at_max=datetime.now(), fields=['payment_gateway_names'],
                                                   limit=250)
                else:
                    error = str(error.code) + "\n" + json.loads(error.response.body.decode()).get("errors")
                    self.env['shopify.log.line'].generate_shopify_process_line('gateway', 'import', instance,
                                                                               message, False, error, log_id, True)
            else:
                self.env['shopify.log.line'].generate_shopify_process_line('gateway', 'import', instance,
                                                                           message, False, error, log_id, True)

        for result in results:
            result = result.to_dict()
            gateway = result.get('payment_gateway_names')[0] if result.get('payment_gateway_names') else 'no_payment_gateway'
            shopify_payment_gateway, existing_or_not = self.search_or_create_payment_gateway(instance, gateway)
            msg = "Gateway {} {}".format("Already exist" if existing_or_not else "Successfully Created",
                                         shopify_payment_gateway and shopify_payment_gateway.name)
            self.env['shopify.log.line'].generate_shopify_process_line('gateway', 'import', instance, msg,
                                                                       False, result, log_id, False)

        shopify_payment_gateway = self.search([('instance_id', '=', instance.id)], limit=1)
        if not shopify_payment_gateway:
            shopify_payment_gateway = self.create({'name': 'no_payment_gateway',
                                                   'code': 'no_payment_gateway',
                                                   'instance_id': instance.id,
                                                   'company_id': instance.company_id.id})
            msg = "Gateway Successfully Created {}".format(shopify_payment_gateway and shopify_payment_gateway.name)
            self.env['shopify.log.line'].generate_shopify_process_line('gateway', 'import', instance, msg,
                                                                       False, False, log_id, False)
        log_id.shopify_operation_message = 'Process Has Been Finished'
        if not log_id.shopify_operation_line_ids:
            log_id.unlink()
        return True

    def search_or_create_payment_gateway(self, instance, gateway_name):
        """
        This method searches for payment gateway and create it, if not found.
        """
        shopify_payment_gateway = self.search([('code', '=', gateway_name), ('instance_id', '=', instance.id)], limit=1)
        existing_or_not = bool(shopify_payment_gateway)
        if not existing_or_not:
            shopify_payment_gateway = self.create({'name': gateway_name, 'code': gateway_name,
                                                   'instance_id': instance.id, 'company_id': instance.company_id.id})
        return shopify_payment_gateway, existing_or_not


class ShopifyPaymentGatewayGraphQLPayments(models.Model):
    _inherit = 'shopify.payment.gateway'

    graphql_active = fields.Boolean(default=True, help='Allow automatic processing for this gateway.')
    graphql_auto_receive = fields.Boolean(help='Explicitly authorize registering successful captured payments.')
    graphql_auto_refund = fields.Boolean(help='Explicitly authorize confirmed refund payments.')
    graphql_journal_id = fields.Many2one('account.journal', help='Store/gateway specific clearing journal.')
    graphql_inbound_method_id = fields.Many2one('account.payment.method.line', help='Inbound clearing payment method.')
    graphql_outbound_method_id = fields.Many2one('account.payment.method.line', help='Outbound clearing refund method.')

    def import_payment_gateway(self, instance, from_date=False, to_date=False):
        """Discover all gateways observed on orders and transactions in the chosen interval."""
        from datetime import timedelta
        client = instance._graphql_client()
        if not instance._graphql_lock():
            raise GraphQLError('Store is busy.')
        end = fields.Datetime.to_datetime(to_date or fields.Datetime.now())
        start = fields.Datetime.to_datetime(from_date or end - timedelta(days=30))
        if start > end:
            raise GraphQLError('Invalid date range.')
        search = 'updated_at:>="%s" updated_at:<="%s"' % (start.isoformat() + 'Z', end.isoformat() + 'Z')
        records = self.browse()
        for name in set(phase3.order_gateways(client, search)):
            if name:
                record, _ = self.search_or_create_payment_gateway(instance, name)
                records |= record
        log = self.env['shopify.log'].with_context(company_id=instance.company_id.id).generate_shopify_logs('gateway', 'import', instance, 'GraphQL payment gateway discovery')
        self.env['shopify.log.line'].create({'shopify_operation_id': log.id, 'instance_id': instance.id, 'shopify_operation_name': 'gateway',
            'shopify_operation_type': 'import', 'shopify_operation_message': '%s gateways observed.' % len(records), 'fault_operation': False})
        return records

    def search_or_create_payment_gateway(self, instance, gateway_name):
        """Resolve a unique gateway within the selected instance and company."""
        gateway = one(self.search([('instance_id', '=', instance.id), ('code', '=', gateway_name)]), 'payment gateway')
        if gateway:
            if gateway.company_id != instance.company_id:
                raise GraphQLError('Payment gateway belongs to another company.')
            return gateway, True
        return self.create({'name': gateway_name, 'code': gateway_name, 'instance_id': instance.id,
                            'company_id': instance.company_id.id}), False

    def _graphql_payment_settings(self, order, outbound=False):
        """Resolve explicit gateway journal and payment method, honoring company and workflow."""
        self.ensure_one()
        if not self.graphql_active or not (self.graphql_auto_refund if outbound else self.graphql_auto_receive):
            raise GraphQLError('Enable the gateway-specific payment/refund authorization.')
        if self.instance_id != order.instance_id or self.company_id != order.company_id:
            raise GraphQLError('Gateway company/store mismatch.')
        config = one(self.env['shopify.financial.status.configuration'].search([
            ('instance_id', '=', order.instance_id.id), ('payment_gateway_id', '=', self.id),
            ('financial_status', '=', order.financial_status)]), 'gateway workflow')
        workflow = config.sale_auto_workflow_id or order.sale_auto_workflow_id
        if not workflow or workflow.company_id != order.company_id:
            raise GraphQLError('Configure the gateway workflow for this company.')
        if not outbound and not workflow.graphql_register_payment:
            raise GraphQLError('Payment registration is disabled in workflow.')
        journal = self.graphql_journal_id or workflow.journal_id
        method = self.graphql_outbound_method_id if outbound else self.graphql_inbound_method_id
        methods = journal.outbound_payment_method_line_ids if outbound else journal.inbound_payment_method_line_ids
        if not method and len(methods) == 1:
            method = methods
        if not journal or journal.company_id != order.company_id or method not in methods:
            raise GraphQLError('Configure an appropriate company clearing journal and payment method.')
        if journal.currency_id and journal.currency_id != order.currency_id:
            raise GraphQLError('Journal currency differs from order currency; review manually.')
        if not getattr(method, 'payment_account_id', False):
            raise GraphQLError('Configure outstanding receipts/payments account on the payment method.')
        if any(term in (self.code or '').lower() for term in ('gift', 'store_credit', 'store credit')):
            raise GraphQLError('Gift card or store credit liability requires manual accounting configuration.')
        return journal, method, workflow
