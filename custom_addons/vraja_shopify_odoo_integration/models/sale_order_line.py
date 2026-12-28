"""Odoo model: sale.order.line. All connector implementations are maintained here."""
from odoo import models, fields
from ..graphql.client import GraphQLError

class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    is_gift_card_line = fields.Boolean(copy=False, default=False)
    shopify_order_line_id = fields.Char(string='Shopify Order Line ID')
    shopify_fulfillment_line_item_id = fields.Char(string='Shopify Fulfillment Line ID')
    shopify_fulfillment_order_id = fields.Char(string='Shopify Fulfilment Order ID')
    shopify_location_id = fields.Many2one('shopify.location', string='Shopify Location')
    is_service_line_fulfilled = fields.Boolean(string='Service Line Fulfilled.', default=False)


class SaleOrderLineGraphQLFulfillment(models.Model):
    _inherit = 'sale.order.line'

    graphql_shipping_line_ref = fields.Char(copy=False, index=True, help='Exact Shopify shipping charge reference.')
    graphql_origin_fulfillment_id = fields.Char(copy=False, help='Shopify fulfillment ID for a historical or imported shipment.')

    def _prepare_procurement_values(self, *args, **kwargs):
        """Use explicitly mapped location warehouse and route for Shopify line procurement."""
        values = super()._prepare_procurement_values(*args, **kwargs)
        self.ensure_one()
        location = self.shopify_location_id
        if self.order_id.instance_id and location:
            if not location.graphql_fulfillment_enabled or location.instance_id != self.order_id.instance_id:
                raise GraphQLError('Shopify fulfillment location is not authorized.')
            warehouse = location.warehouse_id
            if not warehouse or warehouse.company_id != self.order_id.company_id:
                raise GraphQLError('Shopify fulfillment warehouse is not mapped to the order company.')
            values['warehouse_id'] = warehouse
            if location.graphql_route_id:
                route = location.graphql_route_id
                if route.company_id and route.company_id != self.order_id.company_id:
                    raise GraphQLError('Fulfillment route belongs to a different company.')
                if 'warehouse_ids' in route._fields and route.warehouse_ids and warehouse not in route.warehouse_ids:
                    raise GraphQLError('Fulfillment route is not enabled for the mapped warehouse.')
                values['route_ids'] = route
            elif warehouse != self.order_id.warehouse_id:
                raise GraphQLError('Configure an explicit outbound route for the alternate warehouse.')
        return values


class SaleOrderLineShopifyBundle(models.Model):
    _inherit = 'sale.order.line'

    shopify_bundle_group_ref = fields.Char(copy=False,index=True)
    shopify_bundle_variant_ref = fields.Char(copy=False)
    shopify_bundle_order_qty = fields.Integer(copy=False)
    shopify_bundle_title = fields.Char(copy=False)
    shopify_bundle_component_ref = fields.Char(copy=False)
