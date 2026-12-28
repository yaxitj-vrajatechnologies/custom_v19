"""Native Shopify fixed bundle definition and optional Odoo phantom BoM validation."""
from collections import Counter
from odoo import api, fields, models, Command
from odoo.exceptions import AccessError, UserError
from ..graphql.client import GraphQLError, legacy_id
from ..graphql.settlements import bundle_variants, complete_kits, validate_group
from ..graphql.model_helpers import one


class ShopifyBundle(models.Model):
    _name = 'shopify.bundle'
    _description = 'Shopify Native Bundle'
    _rec_name = 'variant_ref'
    _check_company_auto = True

    instance_id = fields.Many2one('shopify.instance.integration', required=True, index=True,ondelete='restrict')
    company_id = fields.Many2one(related='instance_id.company_id',store=True,index=True)
    product_ref = fields.Char(required=True)
    variant_ref = fields.Char(required=True,index=True)
    sku = fields.Char()
    listing_item_id = fields.Many2one('shopify.product.listing.item',ondelete='restrict')
    product_id = fields.Many2one(related='listing_item_id.product_id',store=True)
    component_ids = fields.One2many('shopify.bundle.component','bundle_id')
    state = fields.Selection([('review','Review'),('approved','Approved')],default='review',index=True)
    bom_reference = fields.Integer(help='Optional existing mrp.bom ID; Manufacturing is not required for component-line orders.')
    synced_at = fields.Datetime()
    error = fields.Char()
    location_id = fields.Many2one('shopify.location',ondelete='restrict')
    available_kits = fields.Integer(copy=False,readonly=True)
    _key = models.Constraint('UNIQUE(instance_id,variant_ref)', 'Bundle variant already exists.')

    def write(self, vals):
        """Allow inventory managers to choose a location, not mutate remote source snapshots."""
        if not self.env.su and set(vals) - {'location_id'}:
            raise AccessError('Bundle source fields are managed by synchronization and approval actions.')
        return super().write(vals)

    @api.model
    def _listing(self, store, variant):
        """Return the exact existing variant mapping, never infer from name or SKU."""
        return one(self.env['shopify.product.listing.item'].search([
            ('shopify_instance_id','=',store.id),('shopify_product_variant_id','=',variant)]),'bundle variant')

    @api.model
    def _import_bundles(self, store, product_refs=False):
        """Fetch bundle relationships from existing catalog listings; stage changed definitions for approval."""
        if not store.active or not store.bundle_enabled or store.company_id not in self.env.companies:
            raise GraphQLError('Enable native bundles for an active allowed company.')
        if not store._graphql_lock():
            raise GraphQLError('Store busy.', 'contention')
        refs = product_refs or self.env['shopify.product.listing'].search([
            ('shopify_instance_id','=',store.id),('shopify_product_id','!=',False)]).mapped('shopify_product_id')
        client = store._graphql_client()
        records = self.browse()
        for ref in set(refs):
            seen = set()
            for variant in bundle_variants(client,ref):
                variant_ref = legacy_id(variant['id'])
                seen.add(variant_ref)
                bundle = self.search([('instance_id','=',store.id),('variant_ref','=',variant_ref)],limit=1)
                parent = self._listing(store,variant_ref)
                if parent:
                    parent.shopify_virtual_bundle = True
                components = Counter()
                payload = {}
                for component in variant['components']:
                    remote = component['productVariant']
                    key = legacy_id(remote['id'])
                    quantity = component['quantity']
                    if quantity <= 0 or key == variant_ref:
                        raise GraphQLError('Invalid native bundle component quantity/identity.')
                    components[key] += quantity
                    payload[key] = remote
                vals = {'instance_id':store.id,'product_ref':str(ref),'variant_ref':variant_ref,'sku':variant.get('sku'),
                        'listing_item_id':parent.id,'synced_at':fields.Datetime.now()}
                old = {c.variant_ref:c.quantity for c in bundle.component_ids}
                mappings = {key:self._listing(store,key) for key in components}
                mapping_changed = any(c.listing_item_id != mappings.get(c.variant_ref) for c in bundle.component_ids)
                if not bundle or old != dict(components) or bundle.listing_item_id != parent or mapping_changed:
                    vals.update(state='review',error='New or changed bundle definition; approve exact mapping.',
                                component_ids=[Command.clear()] + [Command.create({'variant_ref':key,
                                    'product_ref':legacy_id(payload[key]['product']['id']),'sku':payload[key].get('sku'),
                                    'quantity':quantity,'listing_item_id':mappings[key].id}) for key,quantity in components.items()])
                if bundle:
                    bundle.write(vals)
                else:
                    bundle = self.create(vals)
                records |= bundle
            obsolete = self.search([('instance_id','=',store.id),('product_ref','=',str(ref)),('variant_ref','not in',list(seen))])
            obsolete.write({'state':'review','error':'Remote bundle definition no longer present.'})
        return records

    def _check_approval(self):
        """Ensure manager permissions and exact compatible component mappings."""
        self.ensure_one()
        if not self.env.su and not self.env.user.has_group('stock.group_stock_manager'):
            raise AccessError('Inventory manager rights required.')
        if not self.instance_id.active:
            raise UserError('Activate the Shopify instance before using bundle actions.')
        if self.company_id not in self.env.companies:
            raise UserError('Select the bundle company in the company selector.')
        if not self.instance_id.bundle_enabled:
            raise UserError('Enable Native Bundles in Instance > Bundle & Kit Configuration, then retry.')
        if not self.instance_id._graphql_lock():
            raise UserError('Another Shopify operation is processing this store. Please retry after it finishes.')
        if not self.product_id or not self.component_ids or any(not c.product_id or c.quantity <= 0 or
                c.product_id == self.product_id or c.listing_item_id.shopify_virtual_bundle or c.listing_item_id.shopify_instance_id != self.instance_id or
                (c.product_id.company_id and c.product_id.company_id != self.company_id) for c in self.component_ids):
            raise UserError('Complete and validate parent/component product mappings first.')
        if self.listing_item_id.shopify_instance_id != self.instance_id:
            raise UserError('Parent bundle mapping belongs to another store.')
        if 'mrp.bom' in self.env.registry.models:
            for component in self.component_ids:
                if self.env['mrp.bom'].search_count([('product_tmpl_id','=',component.product_id.product_tmpl_id.id),
                    ('type','=','phantom'),('active','=',True),'|',('product_id','=',False),('product_id','=',component.product_id.id),
                    '|',('company_id','=',False),('company_id','=',self.company_id.id)]):
                    raise UserError('Nested kit components are not supported in component-line order mode.')

    def _compatible_bom(self, create=False):
        """Validate exact phantom BoM; never overwrite existing or shared definitions."""
        self.ensure_one()
        if 'mrp.bom' not in self.env.registry.models:
            if create or self.bom_reference:
                raise UserError('Install Manufacturing to use optional kit BoMs.')
            return
        bom_model = self.env['mrp.bom'].with_company(self.company_id)
        boms = bom_model.search([('type','=','phantom'),('product_tmpl_id','=',self.product_id.product_tmpl_id.id),
                                 ('active','=',True),'|',('product_id','=',False),('product_id','=',self.product_id.id),
                                 '|',('company_id','=',False),('company_id','=',self.company_id.id)])
        expected = Counter()
        for comp in self.component_ids:
            expected[comp.product_id.id] += comp.quantity
        if boms:
            if len(boms)!=1:
                raise UserError('Multiple applicable kit BoMs; review manually.')
            bom = boms
            actual = Counter()
            for line in bom.bom_line_ids:
                actual[line.product_id.id] += line.product_uom_id._compute_quantity(line.product_qty,line.product_id.uom_id)
            if bom.product_uom_id._compute_quantity(bom.product_qty,self.product_id.uom_id)!=1 or actual != expected:
                raise UserError('Existing kit BoM differs from approved component definition.')
            self.sudo().bom_reference = bom.id
        elif create:
            if not self.instance_id.bundle_auto_bom:
                raise UserError('Enable explicit kit BoM creation.')
            if not self.env.su and not self.env.user.has_group('mrp.group_mrp_manager'):
                raise AccessError('Manufacturing manager rights required.')
            bom = bom_model.create({'type':'phantom','product_tmpl_id':self.product_id.product_tmpl_id.id,
                'product_id':self.product_id.id,'company_id':self.company_id.id,'product_qty':1,
                'product_uom_id':self.product_id.uom_id.id,
                'bom_line_ids':[Command.create({'product_id':c.product_id.id,'product_qty':c.quantity,
                                                'product_uom_id':c.product_id.uom_id.id}) for c in self.component_ids]})
            self.sudo().bom_reference = bom.id

    def action_approve(self):
        """Approve a verified mapping, leaving all historical component order lines unchanged."""
        for rec in self:
            rec._check_approval()
            rec._compatible_bom()
            rec.sudo().write({'state':'approved','error':False})

    def action_create_bom(self):
        """Explicitly create only a missing exact kit BoM, then approve."""
        for rec in self:
            rec._check_approval()
            rec._compatible_bom(create=True)
            rec.sudo().write({'state':'approved','error':False})

    def action_availability(self):
        """Calculate free component quantities in one mapped location; never export parent stock."""
        for rec in self:
            rec._check_approval()
            location = rec.location_id
            if rec.state != 'approved' or location.instance_id != rec.instance_id:
                raise UserError('Approve the bundle and select a mapped location.')
            source = location._graphql_stock_source()
            quantities = []
            for comp in rec.component_ids:
                product = comp.product_id.with_company(rec.company_id).with_context(location=source.id)
                quantities.append((max(0,product.free_qty-location.graphql_safety_stock),comp.quantity))
            rec.sudo().available_kits = complete_kits(quantities)

    @api.model
    def _check_order_groups(self, store, data):
        """Validate exact native group composition before the existing component-line importer."""
        grouped = {}
        for line in data['lineItems']:
            group = line.get('lineItemGroup')
            if group:
                grouped.setdefault(group['id'],[]).append(line)
        for lines in grouped.values():
            group = lines[0]['lineItemGroup']
            variant = legacy_id(group.get('variantId'))
            bundle = self.search([('instance_id','=',store.id),('variant_ref','=',variant),('state','=','approved')],limit=1)
            if not bundle:
                raise GraphQLError('Native bundle definition is missing or unapproved.')
            actual = Counter()
            for line in lines:
                key = legacy_id((line.get('variant') or {}).get('id'))
                actual[key] += line['quantity']
                mapping = bundle.component_ids.filtered(lambda c:c.variant_ref==key)
                if len(mapping)!=1 or mapping.listing_item_id != self._listing(store,key) or mapping.listing_item_id.shopify_virtual_bundle:
                    raise GraphQLError('Bundle component variant mapping changed.')
                if 'mrp.bom' in self.env.registry.models and self.env['mrp.bom'].sudo().search_count([('product_tmpl_id','=',mapping.product_id.product_tmpl_id.id),('type','=','phantom'),('active','=',True),'|',('product_id','=',False),('product_id','=',mapping.product_id.id),'|',('company_id','=',False),('company_id','=',store.company_id.id)]):
                    raise GraphQLError('Nested kit component requires manual review.')
            validate_group({c.variant_ref:c.quantity for c in bundle.component_ids},actual,group['quantity'])
