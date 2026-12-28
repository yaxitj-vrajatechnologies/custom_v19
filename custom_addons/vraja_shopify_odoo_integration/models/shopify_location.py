"""Odoo model: shopify.location. All connector implementations are maintained here."""
import time
import math
from odoo import models, fields
from .. import shopify
from ..shopify.pyactiveresource.connection import ClientError
from ..graphql.client import GraphQLError, legacy_id
from ..graphql.model_helpers import one

class ShopifyLocations(models.Model):
    _name = 'shopify.location'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Shopify Locations'

    name = fields.Char(string='Name', help='Enter Name', copy=False, tracking=True)
    active = fields.Boolean(default=True)
    shopify_location_id = fields.Char(string='Shopify Location', help='Location ID', copy=False, tracking=True)
    instance_id = fields.Many2one('shopify.instance.integration', string='Instance',
                                  help='Select Instance Id', copy=False, tracking=True)
    company_id = fields.Many2one('res.company', string='Company', help='Select Company',
                                 copy=False, tracking=True, default=lambda self: self.env.user.company_id)
    warehouse_id = fields.Many2one('stock.warehouse', string='Warehouse', help='Select Warehouse',
                                   copy=False, tracking=True)
    export_stock_warehouse_ids = fields.Many2many('stock.warehouse', string='Warehouses')
    is_primary_location = fields.Boolean(string='Is Primary Location', copy=False,
                                         help='From shopify shop if any location found '
                                              'then set that location as primary location', tracking=True,
                                         default=False)
    legacy = fields.Boolean('Is Legacy Location',
                            help="If true, then the location is a fulfillment service location. "
                                 "If false, then the location was created by the merchant and isn't "
                                 "tied to a fulfillment service.", default=False)
    is_import_stock = fields.Boolean(string='Stock',
                                     help='If you enable then stock for this location will be use for import.',
                                     copy=False, tracking=True, default=True)
    location_id = fields.Many2one('stock.location', string='Location', copy=False, tracking=True)

    def import_shopify_locations(self, instance):
        """
        Retrieve all the locations from the Shopify instance after confirming the connection from Odoo.
        """
        log_id = self.env['shopify.log'].generate_shopify_logs('location', 'import', instance, 'Process Started')
        # self._cr.commit()
        instance_id = instance.id
        shopify_location_list = []
        locations = []
        try:
            locations = shopify.Location.find()
        except ClientError as error:
            if hasattr(error, "response") and error.response.code == 429 and error.response.msg == "Too Many Requests":
                time.sleep(int(float(error.response.headers.get('Retry-After', 5))))
                locations = shopify.Location.find()
        except Exception as error:
            error_msg = 'Getting Some Error When Try To Import Location From Shopify To Odoo'
            self.env['shopify.log.line'].generate_shopify_process_line('location', 'import', instance, error_msg,
                                                                       False, error, log_id, True)
        for location in locations:
            location = location.to_dict()
            vals = self.prepare_vals_for_location(location, instance)
            shopify_location = self.search(
                [('shopify_location_id', '=', location.get('id')), ('instance_id', '=', instance_id)])
            if shopify_location:
                shopify_location.write(vals)
                msg = "Location Already Exist {}".format(shopify_location and shopify_location.name)
                self.env['shopify.log.line'].generate_shopify_process_line('location', 'import', instance, msg,
                                                                           False, location, log_id, False)
            else:
                shopify_location = self.create(vals)
                msg = "Location Successfully Created {}".format(shopify_location and shopify_location.name)
                self.env['shopify.log.line'].generate_shopify_process_line('location', 'import', instance, msg,
                                                                           False, location, log_id, False)
            shopify_location_list.append(shopify_location.id)
        log_id.shopify_operation_message = 'Process Has Been Finished'
        if not log_id.shopify_operation_line_ids:
            log_id.unlink()
        return shopify_location_list

    def prepare_vals_for_location(self, location, instance):
        """
        This method is used to prepare a location vals.
        """
        values = {
            'name': location.get('name'),
            'shopify_location_id': location.get('id'),
            'instance_id': instance and instance.id,
            'company_id': instance and instance.company_id.id,
            'warehouse_id': instance and instance.warehouse_id.id,
            'location_id': instance and instance.warehouse_id.lot_stock_id.id,
            'legacy': location.get('legacy')
        }
        return values


class ShopifyLocationGraphQLStockExport(models.Model):
    _inherit = 'shopify.location'

    graphql_activate_inventory = fields.Boolean(default=False, help='Explicitly authorize activation of mapped inventory items at this Shopify location during export.')
    graphql_export_enabled = fields.Boolean(help='Opt in to GraphQL stock export for this mapped location.')
    graphql_inventory_source = fields.Selection([('free_qty', 'Free stock'), ('qty_available', 'On hand'),
                                                 ('virtual_available', 'Forecast')], default='free_qty', required=True)
    graphql_safety_stock = fields.Float(default=0, help='Quantity to subtract from available stock.')
    graphql_fulfillment_enabled = fields.Boolean(help='Odoo is authorized to manage this Shopify fulfillment location.')

    def import_shopify_locations(self, instance):
        """Update store locations without replacing existing warehouse mappings."""
        client = instance._graphql_client()
        query = ('query($first: Int!, $after: String) { locations(first: $first, after: $after) '
                 '{ nodes { id name } pageInfo { hasNextPage endCursor } } }')
        result = []
        for node in client.pages(query, ('locations',)):
            ref = legacy_id(node['id'])
            rec = one(self.with_context(active_test=False).search([('instance_id', '=', instance.id),
                      ('shopify_location_id', '=', ref)]), 'location')
            if rec:
                rec.name = node['name']
            else:
                rec = self.create({'instance_id': instance.id, 'company_id': instance.company_id.id,
                                   'shopify_location_id': ref, 'name': node['name']})
            result.append(rec.id)
        return result

    def _graphql_quantity(self, item):
        """Calculate stock from only the explicitly mapped Odoo warehouse or location."""
        self.ensure_one()
        instance = self.instance_id
        warehouse = self.warehouse_id
        if self.export_stock_warehouse_ids:
            warehouse = self.export_stock_warehouse_ids
        if len(warehouse) != 1 or warehouse.company_id != instance.company_id:
            raise GraphQLError('Stock export requires exactly one mapped warehouse in the instance company.')
        source = self.location_id or warehouse.lot_stock_id
        if source.usage != 'internal' or source.company_id != instance.company_id:
            raise GraphQLError('Map an internal stock location of the correct company.')
        if not source.parent_path.startswith(warehouse.view_location_id.parent_path):
            raise GraphQLError('Stock source is outside the mapped warehouse.')
        peers = self.search([('id', '!=', self.id), ('graphql_export_enabled', '=', True),
                             ('company_id', '=', instance.company_id.id)])
        if not instance.graphql_share_stock:
            for peer in peers:
                peer_warehouse = peer.export_stock_warehouse_ids or peer.warehouse_id
                peer_source = peer.location_id or (peer_warehouse.lot_stock_id if len(peer_warehouse) == 1 else False)
                if peer_source and (source.parent_path.startswith(peer_source.parent_path)
                                    or peer_source.parent_path.startswith(source.parent_path)):
                    raise GraphQLError('Mapped inventory overlaps another export location; configure explicit stock sharing.')
        product = item.product_id.with_company(instance.company_id).with_context(location=source.id,
                                                                                    warehouse=warehouse.id)
        available = getattr(product, self.graphql_inventory_source)
        quantity = instance.calculate_qty_for_export_stock(max(0, available - self.graphql_safety_stock), item)
        return max(0, math.floor(quantity))


class ShopifyLocationGraphQLFulfillment(models.Model):
    _inherit = 'shopify.location'

    graphql_route_id = fields.Many2one('stock.route', help='Explicit Odoo outbound route for this fulfillment warehouse.')


class ShopifyLocationGraphQLStockImport(models.Model):
    _inherit = 'shopify.location'

    graphql_sync_direction = fields.Selection([('export', 'Odoo owns stock'), ('import', 'Shopify owns stock'),
        ('controlled', 'Shopify snapshot / manual approval'), ('disabled', 'Disabled')], default='export', required=True)
    graphql_auto_apply_import = fields.Boolean(help='Apply fresh, unambiguous physical stock counts automatically.')

    def _graphql_stock_source(self):
        """Verify exact company warehouse/location and exclusive import ownership."""
        self.ensure_one()
        warehouse = self.export_stock_warehouse_ids or self.warehouse_id
        source = self.location_id or (warehouse.lot_stock_id if len(warehouse) == 1 else False)
        if len(warehouse) != 1 or warehouse.company_id != self.instance_id.company_id or not source or source.usage != 'internal' or source.company_id != self.instance_id.company_id or not source.parent_path.startswith(warehouse.view_location_id.parent_path):
            raise GraphQLError('Map one internal location within the company warehouse.')
        return source

    def _graphql_check_ownership(self, source):
        """Prevent import/export loops, including overlapping mappings from other stores."""
        self.ensure_one()
        peers = self.sudo().search([('id', '!=', self.id), ('company_id', '=', self.company_id.id), ('active', '=', True)])
        for peer in peers:
            if peer.graphql_sync_direction == 'disabled':
                continue
            if peer.graphql_sync_direction == 'export' and not peer.graphql_export_enabled:
                continue
            if self.graphql_sync_direction == peer.graphql_sync_direction == 'export':
                continue
            warehouse = peer.export_stock_warehouse_ids or peer.warehouse_id
            peer_source = peer.location_id or (warehouse.lot_stock_id if len(warehouse) == 1 else False)
            if peer_source and (source.parent_path.startswith(peer_source.parent_path) or peer_source.parent_path.startswith(source.parent_path)):
                raise GraphQLError('Inventory source overlaps another Shopify import/export mapping.')

    def _graphql_quantity(self, item):
        """Block export to Shopify-owned stock and conflicting paths."""
        self.ensure_one()
        self.env.cr.execute('SELECT pg_advisory_xact_lock(%s, %s)', (190621, self.instance_id.company_id.id))
        if self.graphql_sync_direction != 'export':
            raise GraphQLError('Location is not Odoo-owned for inventory export.')
        self._graphql_check_ownership(self._graphql_stock_source())
        if item.shopify_virtual_bundle or self.env['shopify.bundle'].search_count([('instance_id','=',self.instance_id.id),('variant_ref','=',item.shopify_product_variant_id)]):
            raise GraphQLError('Native virtual bundle parent inventory must be derived by Shopify from components.')
        return super()._graphql_quantity(item)
