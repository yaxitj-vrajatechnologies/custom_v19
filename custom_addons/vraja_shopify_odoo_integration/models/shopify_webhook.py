"""Odoo model: shopify.webhook. All connector implementations are maintained here."""
import logging
from odoo import models, fields, api, _
from odoo.exceptions import UserError
from .. import shopify
from ..graphql.client import GraphQLError, legacy_id

_logger = logging.getLogger("Shopify Webhook")

TOPICS = [('orders/cancelled', 'Order Cancelled'), ('refunds/create', 'Refund Created'),
          ('returns/request', 'Return Requested'), ('returns/approve', 'Return Approved'),
          ('returns/update', 'Return Updated'), ('orders/updated', 'Order Updated'),
          ('inventory_levels/update', 'Inventory Level Updated')]


class ShopifyWebhook(models.Model):
    _name = "shopify.webhook"
    _description = 'Shopify Webhook'

    webhook_name = fields.Char(string='Name')
    state = fields.Selection([('active', 'Active'), ('inactive', 'Inactive')], default='inactive')
    webhook_id = fields.Char('Webhook Id in Shopify')
    delivery_url = fields.Text("Delivery URL")
    webhook_action = fields.Selection([('customers/create', 'Upon the creation of a customer.'),
                                       ('orders/create', 'When Order is Created'),
                                       ('products/create','When product is created.')])
    instance_id = fields.Many2one("shopify.instance.integration",
                                  string="This Shopify instance has generated a webhook.",
                                  ondelete="cascade")

    @api.model_create_multi
    def create(self, values):
        """
        This method is used to create a webhook.
        """
        for val in values:
            available_webhook = self.search(
                [('instance_id', '=', val.get('instance_id')), ('webhook_action', '=', val.get('webhook_action'))],
                limit=1)
            if available_webhook:
                raise UserError(_('Webhook is already created with the same ID.'))

            result = super(ShopifyWebhook, self).create(val)
            result.get_webhook()
            _logger.info("CREATE WEBHOOK : %s", result)
        return result

    def get_webhook(self):
        """
        Creates webhook in Shopify Store for webhook in Odoo if no webhook is
        there, otherwise updates status of the webhook, if it exists in Shopify store.
        """
        instance_obj = self.instance_id
        instance_obj.connect_in_shopify()
        route = self.get_route()
        current_url = instance_obj.get_base_url()
        url = current_url + route
        _logger.info("Webhook URL : %s", url)
        if url[:url.find(":")] == 'http':
            raise UserError(_("Address protocol http:// is not supported for creating the webhooks."))

        webhook_vals = {"topic": self.webhook_action, "address": url, "format": "json"}
        response = shopify.Webhook().create(webhook_vals)
        _logger.info("Creates webhook in Shopify Store : %s", response)
        if response.id:
            new_webhook = response.to_dict()
            _logger.info("Creates webhook in Shopify Store : %s", new_webhook)
            self.write({"webhook_id": new_webhook.get("id"), 'delivery_url': url, 'state': 'active'})
        return True

    def get_route(self):
        """
        Gives delivery URL for the webhook as per the Webhook Action.
        """
        webhook_action = self.webhook_action
        if webhook_action == 'customers/create':
            route = "/shopify_odoo_webhook_for_customer_create"
        elif webhook_action == 'orders/create':
            route = "/shopify_odoo_webhook_for_orders_create"
        elif webhook_action == 'products/create':
            route = "/shopify_odoo_webhook_for_products_create"
        return route


class ShopifyWebhookGraphQLWebhook(models.Model):
    _inherit = 'shopify.webhook'

    webhook_action = fields.Selection(selection_add=TOPICS, ondelete={key: 'set null' for key, _ in TOPICS})

    def get_route(self):
        """Reuse deployed URLs for existing events and use explicit paths for Phase 3."""
        self.ensure_one()
        if self.webhook_action in dict(TOPICS):
            return '/shopify/graphql/webhook/' + self.webhook_action.replace('/', '_')
        return super().get_route()

    def get_webhook(self):
        """Find or create the exact matching GraphQL subscription; never retry ambiguous writes."""
        self.ensure_one()
        instance = self.instance_id
        try:
            if not instance._graphql_lock():
                raise GraphQLError('Shopify store busy.')
            client = instance._graphql_client()
            uri = instance.get_base_url().rstrip('/') + self.get_route()
            if not uri.startswith('https://'):
                raise GraphQLError('Shopify webhook callback must use HTTPS.')
            topic = self.webhook_action.upper().replace('/', '_')
            query = ('query($first:Int!, $after:String, $topics:[WebhookSubscriptionTopic!]) { '
                     'webhookSubscriptions(first:$first,after:$after,topics:$topics) { nodes { id topic uri } '
                     'pageInfo { hasNextPage endCursor } } }')
            matches = [sub for sub in client.pages(query, ('webhookSubscriptions',), {'topics': [topic]}) if sub.get('uri') == uri]
            if len(matches) > 1:
                raise GraphQLError('Duplicate matching Shopify subscriptions require manual review.')
            if matches:
                remote = matches[0]
            else:
                data = client.execute('mutation($topic:WebhookSubscriptionTopic!, $subscription:WebhookSubscriptionInput!) { '
                    'webhookSubscriptionCreate(topic:$topic,webhookSubscription:$subscription) { '
                    'webhookSubscription { id topic uri } userErrors { field message } } }',
                    {'topic': topic, 'subscription': {'uri': uri, 'format': 'JSON'}}, mutation=True)
                remote = data['webhookSubscriptionCreate']['webhookSubscription']
            self.write({'webhook_id': legacy_id(remote['id']), 'delivery_url': uri, 'state': 'active'})
        except GraphQLError as error:
            raise UserError(str(error)) from None
        return True
