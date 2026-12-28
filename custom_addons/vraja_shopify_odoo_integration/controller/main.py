import base64
import logging
import hmac
import hashlib
import json
from ..graphql.queue_helpers import CONFIG
from ..graphql.client import gid, legacy_id
from ..graphql.client import shop_host, GraphQLError
from odoo import http
from odoo.http import request

_logger = logging.getLogger("Shopify Controller")


class MarketplaceProductImage(http.Controller):

    @http.route(['/shopify/product/image/<string:encodedimage>'], type='http', auth='public')
    def retrive_shopify_product_image_from_url(self, encodedimage=''):
        if encodedimage:
            try:
                decode_data = base64.urlsafe_b64decode(encodedimage)
                res_id = str(decode_data, "utf-8")
                status, headers, content = request.env['ir.http'].sudo().binary_content(
                    model='shopify.product.image', id=res_id,
                    field='image')
                content_base64 = base64.b64decode(content) if content else ''
                headers.append(('Content-Length', len(content_base64)))
                return request.make_response(content_base64, headers)
            except Exception:
                return request.not_found()
        return request.not_found()



class Main(http.Controller):
    """Accept authentic Shopify events; queue references only and acknowledge promptly."""

    @http.route(['/shopify_odoo_webhook_for_customer_create', '/shopify_odoo_webhook_for_orders_create',
                 '/shopify_odoo_webhook_for_products_create', '/shopify/graphql/webhook/<string:key>'],
                type='http', auth='public', csrf=False, methods=['POST'])
    def shopify_webhook(self, key=None):
        """Verify raw-body signatures, instance/topic subscription and event identity."""
        headers = request.httprequest.headers
        raw = request.httprequest.get_data()
        if len(raw) > 5 * 1024 * 1024:
            return request.make_response('Payload too large', status=413)
        topic = headers.get('X-Shopify-Topic', '')
        path = request.httprequest.path
        routes = {'/shopify_odoo_webhook_for_customer_create': 'customers/create',
                  '/shopify_odoo_webhook_for_orders_create': 'orders/create',
                  '/shopify_odoo_webhook_for_products_create': 'products/create'}
        expected_topic = routes.get(path) if not key else key.replace('_', '/', 1)
        # Inventory topic includes an underscore; map its URL explicitly.
        if key == 'inventory_levels_update':
            expected_topic = 'inventory_levels/update'
        if expected_topic != topic:
            return request.make_response('Topic mismatch', status=403)
        candidates = request.env['shopify.instance.integration'].sudo().search([('active', '=', True)])
        instance = candidates.browse()
        for candidate in candidates:
            try:
                if shop_host(candidate.shopify_url) == headers.get('X-Shopify-Shop-Domain', '').lower():
                    instance |= candidate
            except GraphQLError:
                continue
        if len(instance) != 1 or not instance.shopify_secret_key:
            return request.make_response('Unauthorized', status=401)
        expected = base64.b64encode(hmac.new(instance.shopify_secret_key.encode(), raw, hashlib.sha256).digest()).decode()
        if not hmac.compare_digest(headers.get('X-Shopify-Hmac-Sha256', ''), expected):
            return request.make_response('Unauthorized', status=401)
        if not request.env['shopify.webhook'].sudo().search_count([('instance_id', '=', instance.id),
               ('state', '=', 'active'), ('webhook_action', '=', topic)]):
            return request.make_response('Subscription not active', status=403)
        event_id = headers.get('X-Shopify-Event-Id') or headers.get('X-Shopify-Webhook-Id')
        if not event_id:
            return request.make_response('Missing event identifier', status=400)
        try:
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise ValueError()
        except (ValueError, TypeError):
            return request.make_response('Invalid JSON', status=400)
        if not instance._graphql_lock():
            return request.make_response('Store busy; retry', status=503)
        events = request.env['shopify.graphql.webhook.event'].sudo().with_company(instance.company_id)
        if events.search_count([('instance_id', '=', instance.id), ('event_ref', '=', event_id), ('topic', '=', topic)]):
            return request.make_response('Already accepted', status=200)
        try:
            with request.env.cr.savepoint():
                remote = self._queue_event(instance, topic, payload)
                events.create({'instance_id': instance.id, 'event_ref': event_id, 'topic': topic, 'remote_ref': remote})
        except (GraphQLError, ValueError, KeyError, TypeError):
            return request.make_response('Invalid event reference', status=400)
        except Exception as error:
            _logger.warning('Shopify webhook enqueue failed: %s', type(error).__name__)
            return request.make_response('Retry later', status=503)
        return request.make_response('Accepted', status=200)

    def _queue_event(self, instance, topic, payload):
        """Persist references only; stock and accounting remain in scheduled/native workflows."""
        env = request.env
        if topic in ('customers/create', 'orders/create', 'products/create'):
            kind = {'customers/create':'customer','orders/create':'order','products/create':'product'}[topic]
            ref = legacy_id(gid(kind.capitalize(), payload.get('id')))
            model, lines, ref_field, data_field, parent_field, _ = CONFIG[kind]
            queue_model = env[model].sudo().with_company(instance.company_id)
            line_model = env[queue_model._fields[lines].comodel_name].sudo().with_company(instance.company_id)
            if not line_model.search_count([('instance_id','=',instance.id),(ref_field,'=',ref),('state','in',['draft','partially_completed'])]):
                values = {'instance_id':instance.id}
                if kind == 'order':
                    values['order_queue_type'] = 'shipped' if payload.get('fulfillment_status') == 'fulfilled' else 'unshipped'
                queue = queue_model.create(values)
                line_model.create({'name':ref,'instance_id':instance.id,ref_field:ref,parent_field:queue.id,
                                   data_field:json.dumps({'graphql_ref':ref})})
            return ref
        if topic == 'inventory_levels/update':
            # Event history is retained; scheduled location snapshots provide the authoritative count.
            return str(payload.get('inventory_item_id') or '')
        ref = payload.get('order_id') or (payload.get('order') or {}).get('id')
        if topic.startswith('orders/'):
            ref = payload.get('id')
        ref = legacy_id(gid('Order', ref))
        jobs = env['shopify.graphql.inbound.job'].sudo().with_company(instance.company_id)
        ops = {'orders/cancelled':['cancel'], 'refunds/create':['refund'], 'returns/request':['return'],
               'returns/approve':['return'], 'returns/update':['return'], 'orders/updated':['risk','payment','reconcile']}
        for operation in ops.get(topic, []):
            jobs.enqueue(instance, operation, ref)
        return ref
