"""Odoo model: stock.picking. All connector implementations are maintained here."""
import hashlib
import json
import logging
from odoo import models, fields
from collections import defaultdict
from ..graphql.client import GraphQLError, gid, legacy_id
from ..graphql import imports, outbound

_logger = logging.getLogger(__name__)


class StockPicking(models.Model):
    _inherit = "stock.picking"

    updated_status_in_shopify = fields.Boolean(default=False,copy=False)
    is_shopify_delivery_order = fields.Boolean("Shopify Delivery Order", default=False)
    instance_id = fields.Many2one("shopify.instance.integration", "Shopify Instance")
    shopify_fulfillment_id = fields.Char(string='Shopify Fulfillment Id',copy=False)
    is_order_cancelled_in_shopify = fields.Boolean(string='Cancelled in Shopify?', default=False)
    is_shopify_error = fields.Boolean(string='Error/Exception in Shopify', default=False)

    def manually_update_shipment(self):
        self.env['sale.order'].update_order_status_in_shopify(self.instance_id, picking_ids=self)
        return True


class StockPickingGraphQLFulfillment(models.Model):
    _inherit = 'stock.picking'

    graphql_imported_shipment = fields.Boolean(copy=False, help='Shopify-origin shipment; never export it again.')

    graphql_tracking_signature = fields.Char(copy=False, help='Hash of the last successfully exported tracking information.')

    def _action_done(self, *args, **kwargs):
        """Queue completed authorized shipments after standard Odoo stock processing."""
        result = super()._action_done(*args, **kwargs)
        jobs = self.env['shopify.graphql.outbound.job']
        for picking in self:
            order = picking.sale_id
            if (picking.instance_id and order and order.graphql_managed_order and not order.graphql_shipped_origin
                    and not picking.graphql_imported_shipment and picking.state == 'done'
                    and picking.location_dest_id.usage == 'customer' and order.sale_auto_workflow_id.graphql_export_fulfillment):
                try:
                    with self.env.cr.savepoint():
                        jobs.enqueue(picking.instance_id, 'fulfillment', picking=picking)
                except Exception as error:
                    _logger.warning('Unable to queue Shopify picking %s: %s', picking.id, type(error).__name__)
        return result

    def _graphql_tracking_signature(self):
        """Hash tracking values so scheduled synchronization can detect exact changes."""
        return hashlib.sha256(json.dumps(self._graphql_tracking(), sort_keys=True).encode()).hexdigest()

    def _graphql_tracking(self):
        """Build available tracking info without leaking customer data."""
        self.ensure_one()
        tracking = {}
        if self.carrier_tracking_ref:
            tracking['number'] = self.carrier_tracking_ref
        if self.carrier_id:
            tracking['company'] = self.carrier_id.name
        return tracking

    def _graphql_send_shipment(self, tracking_only=False):
        """Send actual done quantities only, with exact mapped fulfillment order lines and remote state checks."""
        self.ensure_one()
        instance = self.instance_id
        order = self.sale_id
        if not order or order.instance_id != instance or self.company_id != instance.company_id:
            raise GraphQLError('Delivery is not linked to this Shopify instance and company.')
        if self.graphql_imported_shipment or order.graphql_shipped_origin:
            raise GraphQLError('Shopify-origin shipment must not be exported back.')
        if self.state != 'done' or self.location_dest_id.usage != 'customer':
            raise GraphQLError('Only completed customer deliveries may be exported.')
        order._graphql_check_risk()
        if order.graphql_cancel_state != 'none':
            raise GraphQLError('Shopify order is cancelled or awaiting cancellation review.')
        workflow = order.sale_auto_workflow_id
        if not workflow.graphql_export_fulfillment and not tracking_only:
            raise GraphQLError('Enable fulfillment export in the configured sales workflow.')
        if tracking_only and not workflow.graphql_export_tracking:
            raise GraphQLError('Tracking export is not enabled in the sales workflow.')
        if not tracking_only and not self.shopify_fulfillment_id and not instance.bundle_partial:
            from collections import defaultdict
            groups = defaultdict(list)
            for move in self.move_ids.filtered(lambda m:m.state=='done' and m.location_dest_usage != 'inventory' and m.sale_line_id.shopify_bundle_group_ref):
                groups[move.sale_line_id.shopify_bundle_group_ref].append(move)
            for group_ref,moves in groups.items():
                expected = defaultdict(float)
                actual = defaultdict(float)
                for line in order.order_line.filtered(lambda l:l.shopify_bundle_group_ref==group_ref):
                    expected[line.shopify_bundle_component_ref] += line.product_uom_qty / line.shopify_bundle_order_qty
                for move in moves:
                    line = move.sale_line_id
                    actual[line.shopify_bundle_component_ref] += move.product_uom._compute_quantity(move.quantity,line.product_uom_id if 'product_uom_id' in line._fields else line.product_uom)
                ratios = [actual[key]/value for key,value in expected.items() if value]
                if len(set(round(r,8) for r in ratios))!=1 or not ratios or ratios[0]<=0 or abs(ratios[0]-round(ratios[0]))>1e-8:
                    raise GraphQLError('Incomplete kit component shipment; review bundle fulfillment policy.')
        client = instance._graphql_client()
        tracking = self._graphql_tracking()
        if self.shopify_fulfillment_id:
            if tracking and workflow.graphql_export_tracking:
                outbound.mutate(client, 'fulfillmentTrackingInfoUpdate', '$id: ID!, $tracking: FulfillmentTrackingInput!',
                                'fulfillmentId: $id, trackingInfoInput: $tracking, notifyCustomer: false',
                                'fulfillment { id }', {'id': gid('Fulfillment', self.shopify_fulfillment_id),
                                                       'tracking': tracking})
                self.graphql_tracking_signature = self._graphql_tracking_signature()
            self.updated_status_in_shopify = True
            return
        if tracking_only:
            raise GraphQLError('No Shopify fulfillment ID; reconcile or export fulfillment first.')
        remote = imports.order(client, order.shopify_order_reference_id)
        allocations = {}
        for fulfillment in remote['fulfillmentOrders']:
            if fulfillment['status'] not in {'OPEN', 'IN_PROGRESS'}:
                continue
            for line in fulfillment['lineItems']:
                allocations[legacy_id(line['id'])] = (fulfillment, line)
        grouped = defaultdict(list)
        locations = set()
        quantities = defaultdict(float)
        for move in self.move_ids.filtered(lambda m: m.state == 'done' and m.location_dest_usage != 'inventory'):
            line = move.sale_line_id
            if not line or not line.shopify_fulfillment_line_item_id:
                raise GraphQLError('Delivery move lacks Shopify fulfillment line mapping.')
            quantity = move.product_uom._compute_quantity(move.quantity, (line.product_uom_id if 'product_uom_id' in line._fields else line.product_uom))
            quantities[line.id] += quantity
        for line_id, quantity in quantities.items():
            line = self.env['sale.order.line'].browse(line_id)
            key = line.shopify_fulfillment_line_item_id
            match = allocations.get(key)
            if not match or not quantity or int(quantity) != quantity:
                raise GraphQLError('Remote fulfillment allocation unavailable or non-integer quantity; reconcile first.')
            fulfillment, allocation = match
            location = line.shopify_location_id
            remote_location = legacy_id(fulfillment['assignedLocation']['location']['id'])
            if (not location.graphql_fulfillment_enabled or location.shopify_location_id != remote_location
                    or legacy_id(fulfillment['id']) != line.shopify_fulfillment_order_id
                    or self.picking_type_id.warehouse_id != location.warehouse_id
                    or allocation['lineItem']['id'] != gid('LineItem', line.shopify_order_line_id)):
                raise GraphQLError('Shopify fulfillment warehouse or line assignment changed; reconcile first.')
            # A lost response must not cause a second partial fulfillment: compare expected outstanding quantity
            # against the remote quantity, accounting only for locally recorded previous successful shipments.
            previous = line.move_ids.filtered(lambda m: m.state == 'done' and m.picking_id != self
                                               and m.picking_id.updated_status_in_shopify
                                               and m.picking_id.location_dest_id.usage == 'customer')
            previously_sent = sum(m.product_uom._compute_quantity(m.quantity, (line.product_uom_id if 'product_uom_id' in line._fields else line.product_uom)) for m in previous)
            expected = line.product_uom_qty - previously_sent
            if allocation['remainingQuantity'] != expected or quantity > expected:
                raise GraphQLError('Remote remaining quantity differs from expected shipment balance; verify Shopify manually.')
            locations.add(remote_location)
            grouped[fulfillment['id']].append({'id': allocation['id'], 'quantity': int(quantity)})
        if len(locations) != 1 or not grouped:
            raise GraphQLError('Shipment must represent exactly one mapped Shopify location.')
        payload = {'lineItemsByFulfillmentOrder': [{'fulfillmentOrderId': key, 'fulfillmentOrderLineItems': lines}
                                                  for key, lines in grouped.items()],
                   'notifyCustomer': instance.notify_customer}
        if tracking and workflow.graphql_export_tracking:
            payload['trackingInfo'] = tracking
        result = outbound.mutate(client, 'fulfillmentCreate', '$fulfillment: FulfillmentInput!',
                                 'fulfillment: $fulfillment', 'fulfillment { id status }', {'fulfillment': payload})
        self.write({'shopify_fulfillment_id': legacy_id(result['fulfillment']['id']),
                    'updated_status_in_shopify': True, 'is_shopify_error': False,
                    'graphql_tracking_signature': self._graphql_tracking_signature() if tracking and workflow.graphql_export_tracking else False})


class StockPickingGraphQLReturn(models.Model):
    _inherit = 'stock.picking'

    graphql_return_id = fields.Many2one('shopify.graphql.return', copy=False, ondelete='restrict')
