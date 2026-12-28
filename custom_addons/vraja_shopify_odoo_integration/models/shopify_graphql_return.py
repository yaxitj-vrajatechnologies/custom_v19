"""Odoo model: shopify.graphql.return. All connector implementations are maintained here."""
import json
from collections import defaultdict
from odoo import fields, models
from odoo.exceptions import AccessError
from ..graphql.alerts import report
from ..graphql import inbound as phase3, outbound, validation
from ..graphql.client import GraphQLError, legacy_id
from ..graphql.model_helpers import one

class Return(models.Model):
    _name = 'shopify.graphql.return'
    _description = 'Shopify GraphQL Return'
    _rec_name = 'return_ref'

    instance_id = fields.Many2one('shopify.instance.integration', required=True, index=True, ondelete='restrict')
    company_id = fields.Many2one(related='instance_id.company_id', store=True, index=True)
    order_id = fields.Many2one('sale.order', required=True, ondelete='restrict')
    return_ref = fields.Char(required=True, index=True)
    name = fields.Char()
    remote_status = fields.Char()
    snapshot = fields.Text(readonly=True)
    prepared_move_quantities = fields.Text(readonly=True, copy=False, help="Original stock move IDs and authorized return quantities.")
    prepared_snapshot = fields.Text(readonly=True, copy=False, help="Return line quantities at receipt preparation, used to detect later changes.")
    state = fields.Selection([('recorded', 'Recorded'), ('draft', 'Receipt Prepared'), ('received', 'Received'),
                              ('cancelled', 'Cancelled'), ('review', 'Review')], default='recorded', required=True)
    picking_ids = fields.One2many('stock.picking', 'graphql_return_id')
    error = fields.Text()
    refund_id = fields.Many2one('shopify.graphql.refund', copy=False, ondelete='restrict')
    approved = fields.Boolean(copy=False, readonly=True)
    validation_stage = fields.Selection([('pending','Pending'),('done','Completed'),('failed','Failed')], default='pending')
    receipt_evidence = fields.Boolean(copy=False, readonly=True)
    target_location_id = fields.Many2one('stock.location', copy=False)
    _unique_ref = models.Constraint('UNIQUE(instance_id, return_ref)', 'Return already mapped for this store.')

    def sync_order(self, order, client):
        """Import remote status without treating remote closure as warehouse receipt."""
        warnings = []
        for data in phase3.returns(client, order.shopify_order_reference_id):
            ref = legacy_id(data['id'])
            record = one(self.search([('instance_id', '=', order.instance_id.id), ('return_ref', '=', ref)]), 'return')
            if record and record.order_id != order:
                raise GraphQLError('Return belongs to a different order.')
            vals = {'instance_id': order.instance_id.id, 'order_id': order.id, 'return_ref': ref, 'name': data.get('name'),
                    'remote_status': data['status'], 'snapshot': json.dumps(data)}
            if record:
                record.write(vals)
            else:
                record = self.create(vals)
            try:
                with self.env.cr.savepoint():
                    if data['status'] in ('CANCELED', 'CANCELLED', 'DECLINED'):
                        if record.picking_ids.filtered(lambda p: p.state == 'done'):
                            raise GraphQLError('Remote return cancelled after receipt; completed stock preserved.')
                        record.picking_ids.filtered(lambda p: p.state != 'cancel').action_cancel()
                        record.state = 'cancelled'
                    elif data['status'] in ('OPEN', 'CLOSED') and order.instance_id.graphql_prepare_returns:
                        record._check_cross_source(data['lines'])
                        if order.instance_id.graphql_validate_returns and order.instance_id.graphql_restock_returns:
                            destination = phase3.return_receipt_destination(client, data)
                            if destination:
                                mapping = one(self.env['shopify.location'].search([('instance_id', '=', order.instance_id.id),
                                    ('shopify_location_id', '=', legacy_id(destination))]), 'return destination')
                                if not mapping or mapping.graphql_sync_direction != 'export':
                                    raise GraphQLError('Return destination missing or Shopify owns its physical inventory.')
                                target = mapping._graphql_stock_source()
                                mapping._graphql_check_ownership(target)
                                if any(line.get('returnReason') in ('DAMAGED', 'DEFECTIVE') for line in data['lines']):
                                    target = order.instance_id.graphql_damaged_location_id
                                    if not target:
                                        raise GraphQLError('Configure damaged product inspection destination.')
                                if record.picking_ids and any(p.location_dest_id != target for p in record.picking_ids):
                                    raise GraphQLError('Actual return destination differs from prepared receipt; review manually.')
                                record.write({'receipt_evidence': True, 'target_location_id': target.id})
                        record._prepare(data, client)
                        record.action_refresh()
                    else:
                        record.action_refresh()
                    if record.state != 'review':
                        record.error = False
                    elif record.error:
                        warnings.append('Return %s: %s' % (ref, record.error))
            except Exception as exc:
                msg = str(exc) if isinstance(exc, GraphQLError) else 'Return processing failed (%s).' % type(exc).__name__
                record.write({'state': 'review', 'error': msg})
                warnings.append('Return %s: %s' % (ref, msg))
            store = order.instance_id
            if record.state == 'draft' and record.receipt_evidence and store.graphql_validate_returns and store.graphql_restock_returns and (not store.graphql_return_approval or record.approved):
                try:
                    with self.env.cr.savepoint():
                        record._validate_confirmed()
                except Exception as exc:
                    msg = str(exc) if isinstance(exc, GraphQLError) else 'Return validation failed (%s).' % type(exc).__name__
                    record.write({'state': 'review', 'validation_stage': 'failed', 'error': msg})
                    warnings.append('Return %s: %s' % (ref, msg))
            report(order.instance_id, 'return', 'return:' + ref, record.error if record.state == 'review' else False)
        return warnings

    def _prepare(self, data, client):
        """Prepare one reverse transfer per original picking using exact mapped quantities."""
        self.ensure_one()
        signature = json.dumps(sorted([(entry.get('id'), entry.get('quantity'), (entry.get('fulfillmentLineItem') or {}).get('id'))
                                       for entry in data['lines']], key=lambda line: str(line[0])), sort_keys=True)
        if self.picking_ids:
            if not self.prepared_snapshot or self.prepared_snapshot != signature:
                raise GraphQLError('Return line allocations changed or were not recorded; review existing receipts before proceeding.')
            if any(p.state == 'cancel' for p in self.picking_ids):
                raise GraphQLError('Linked return picking cancelled; review manually.')
            return
        order = self.order_id
        order._graphql_check_risk()
        if not order.graphql_managed_order or order.graphql_historical_shipment:
            raise GraphQLError('No verified original Odoo delivery; review return manually.')
        allocation = defaultdict(dict)
        delivered = order.picking_ids.filtered(lambda p: p.state == 'done' and p.location_dest_id.usage == 'customer')
        fulfillment_mapping = {} if self.refund_id else validation.select_return_fulfillments(outbound.fulfillment_details(client, order.shopify_order_reference_id))
        for entry in data['lines']:
            ref = legacy_id((entry.get('fulfillmentLineItem') or {}).get('lineItem', {}).get('id'))
            candidates = delivered.move_ids.filtered(lambda m: m.state == 'done' and m.sale_line_id.shopify_order_line_id == ref)
            remote_fulfillment = legacy_id(fulfillment_mapping.get((entry.get('fulfillmentLineItem') or {}).get('id')))
            if remote_fulfillment:
                exact = candidates.filtered(lambda m: m.picking_id.shopify_fulfillment_id == remote_fulfillment or m.sale_line_id.graphql_origin_fulfillment_id == remote_fulfillment)
                if exact:
                    candidates = exact
                elif candidates.filtered(lambda m: m.picking_id.shopify_fulfillment_id or m.sale_line_id.graphql_origin_fulfillment_id):
                    raise GraphQLError('Return fulfillment does not match original Odoo shipment.')
            if not ref or len(candidates) != 1:
                raise GraphQLError('Return delivery/line is missing or ambiguous; match original shipment manually.')
            move = candidates
            if move.product_uom != (move.sale_line_id.product_uom_id if 'product_uom_id' in move.sale_line_id._fields else move.sale_line_id.product_uom):
                raise GraphQLError('Return UoM mapping requires manual review.')
            qty = entry['quantity']
            previous = move.returned_move_ids.filtered(lambda m: m.state != 'cancel')
            reserved = sum(m.quantity if m.state == 'done' else m.product_uom_qty for m in previous)
            requested = allocation[move.picking_id.id].get(move.id, 0) + qty
            validation.refund_line_quantity(requested, move.quantity, reserved, move.product_uom.rounding)
            allocation[move.picking_id.id][move.id] = requested
        if not allocation:
            raise GraphQLError('No supported return lines.')
        for picking in delivered.filtered(lambda p: p.id in allocation):
            wizard = self.env['stock.return.picking'].with_company(order.company_id).with_context(
                active_model='stock.picking', active_id=picking.id, active_ids=picking.ids).create({'picking_id': picking.id})
            damaged = any(entry.get('returnReason') in ('DAMAGED', 'DEFECTIVE') for entry in data['lines'])
            if damaged and not self.instance_id.graphql_damaged_location_id:
                raise GraphQLError('Configure an inspection destination for damaged products.')
            target = self.instance_id.graphql_damaged_location_id if damaged else (self.target_location_id or self.instance_id.graphql_return_location_id or picking.location_id)
            if target.usage != 'internal' or target.company_id != order.company_id:
                raise GraphQLError('Return destination must be an internal same-company location.')
            if 'location_id' in wizard._fields:
                wizard.location_id = target
            for line in wizard.product_return_moves:
                line.quantity = allocation[picking.id].get(line.move_id.id, 0)
            if hasattr(wizard, 'action_create_returns'):
                action = wizard.action_create_returns()
            elif hasattr(wizard, 'create_returns'):
                action = wizard.create_returns()
            else:
                raise GraphQLError('Standard Odoo return action unavailable.')
            result = self.env['stock.picking'].browse(action.get('res_id')).exists() if isinstance(action, dict) else self.env['stock.picking']
            if len(result) == 1 and result.location_dest_id != target and result.state != 'done' and (self.target_location_id or damaged or self.instance_id.graphql_return_location_id):
                result.do_unreserve()
                result.location_dest_id = target
                result.move_ids.write({'location_dest_id': target.id})
                result.move_line_ids.write({'location_dest_id': target.id})
            if len(result) != 1 or result.location_dest_id != target or result.state == 'done':
                raise GraphQLError('Created return picking does not match configured receiving location.')
            result.graphql_return_id = self.id
        self.prepared_snapshot = signature
        self.prepared_move_quantities = json.dumps({str(move): qty for values in allocation.values() for move, qty in values.items()}, sort_keys=True)

    def action_refresh(self):
        """Reflect physical receipt only after standard Odoo stock validation."""
        for rec in self:
            if not rec.picking_ids:
                continue
            # Native partial receipts can create backorders. Include descendants before declaring receipt.
            frontier = rec.picking_ids
            seen = frontier
            while frontier:
                frontier = self.env['stock.picking'].search([('backorder_id', 'in', frontier.ids), ('company_id', '=', rec.company_id.id)]) - seen
                if frontier:
                    if frontier.filtered(lambda p: p.graphql_return_id and p.graphql_return_id != rec):
                        raise GraphQLError('Return backorder is assigned to another Shopify return.')
                    frontier.write({'graphql_return_id': rec.id})
                    seen |= frontier
            if seen.filtered(lambda p: p.state not in ('done', 'cancel')):
                rec.state = 'draft'
                continue
            expected = json.loads(rec.prepared_move_quantities or '{}')
            if not expected:
                rec.write({'state': 'review', 'error': 'Original expected receipt quantities were not recorded; verify manually.'})
                continue
            received = defaultdict(float)
            for move in seen.filtered(lambda p: p.state == 'done').move_ids.filtered(lambda m: m.state == 'done'):
                received[str(move.origin_returned_move_id.id)] += move.quantity
            if set(received) != set(expected) or any(abs(received[key] - expected[key]) > 1e-8 for key in expected):
                rec.write({'state': 'review', 'error': 'Actual received quantities differ from the authorized return.'})
                continue
            rec.write({'state': 'received', 'error': False, 'validation_stage': 'done'})
        return True

    def action_retry(self):
        """Queue a fresh remote snapshot for this return."""
        for rec in self:
            job = self.env['shopify.graphql.inbound.job'].enqueue(rec.instance_id, 'refund' if rec.refund_id else 'return', rec.order_id.shopify_order_reference_id)
            if job.state in ('failed', 'review'):
                job.action_retry()
        return True


    def _check_cross_source(self, lines):
        """Reject ambiguous overlap between remote returns and refund-derived receipts."""
        refs = {legacy_id((entry.get('fulfillmentLineItem') or {}).get('lineItem', {}).get('id')) for entry in lines}
        others = self.search([('order_id', '=', self.order_id.id), ('id', '!=', self.id), ('refund_id', '!=', False)])
        for other in others.filtered(lambda r: r.picking_ids):
            if refs.intersection({legacy_id((entry.get('fulfillmentLineItem') or {}).get('lineItem', {}).get('id')) for entry in json.loads(other.snapshot or '{}').get('lines', [])}):
                raise GraphQLError('Return overlaps a refund-derived receipt; link manually to prevent duplicate stock.')

    def _sync_refund_restock(self, refund, data, client):
        """Prepare one receipt per confirmed RETURN restock location, without inferring physical returns."""
        store = refund.instance_id
        lines = [line for line in data['lines'] if line.get('restockType') == 'RETURN']
        if not lines:
            return
        order = refund.order_id
        remote_returns = list(phase3.returns(client, order.shopify_order_reference_id))
        refs = {legacy_id(line['lineItem']['id']) for line in lines}
        for remote in remote_returns:
            if remote['status'] in ('CANCELED', 'CANCELLED', 'DECLINED'):
                continue
            remote_refs = {legacy_id((entry.get('fulfillmentLineItem') or {}).get('lineItem', {}).get('id')) for entry in remote['lines']}
            if refs & remote_refs:
                raise GraphQLError('Refund restock overlaps Shopify return data; review linked receipt to avoid duplicate stock.')
        if self.search_count([('order_id', '=', order.id), ('refund_id', '=', False), ('picking_ids', '!=', False)]):
            raise GraphQLError('Existing Shopify physical return requires overlap review.')
        grouped = defaultdict(list)
        issues = []
        for line in lines:
            location = legacy_id((line.get('location') or {}).get('id'))
            if not location:
                raise GraphQLError('Confirmed Shopify restock location is missing.')
            grouped[location].append({'id': line['id'], 'quantity': line['quantity'],
                'fulfillmentLineItem': {'id': line['id'], 'lineItem': line['lineItem']}})
        for location, entries in grouped.items():
            mapping = one(self.env['shopify.location'].search([('instance_id', '=', store.id), ('shopify_location_id', '=', location)]), 'return location')
            if not mapping:
                raise GraphQLError('Return location mapping missing.')
            target = mapping._graphql_stock_source()
            mapping._graphql_check_ownership(target)
            if not target or target.usage != 'internal' or target.company_id != order.company_id:
                raise GraphQLError('Mapped return destination is not an internal company location.')
            if mapping.graphql_sync_direction != 'export':
                raise GraphQLError('Shopify-owned stock requires inventory count review rather than a second restock.')
            ref = 'refund:%s:%s' % (refund.refund_ref, location)
            snapshot = {'lines': entries}
            rec = self.search([('instance_id', '=', store.id), ('return_ref', '=', ref)], limit=1)
            if not rec:
                rec = self.create({'instance_id': store.id, 'order_id': order.id, 'refund_id': refund.id,
                    'return_ref': ref, 'remote_status': 'REFUND_RESTOCK_RETURN', 'receipt_evidence': True,
                    'target_location_id': target.id, 'snapshot': json.dumps(snapshot)})
            if rec.target_location_id != target:
                raise GraphQLError('Restock location changed after receipt mapping.')
            rec._prepare(snapshot, client)
            rec.action_refresh()
            if store.graphql_validate_returns and store.graphql_restock_returns and (not store.graphql_return_approval or rec.approved):
                # Preserve the prepared picking even if validation fails, by reporting outside its own savepoint.
                try:
                    with self.env.cr.savepoint():
                        rec._validate_confirmed()
                except Exception as exc:
                    rec.write({'validation_stage': 'failed', 'state': 'review', 'error': str(exc) if isinstance(exc, GraphQLError) else 'Receipt validation failed (%s).' % type(exc).__name__})
                    issues.append(rec.error)
                    report(store, 'return', rec.return_ref, rec.error)
                else:
                    report(store, 'return', rec.return_ref)
        return issues

    def _validate_confirmed(self):
        """Validate native stock receipts only for explicit receipt evidence and untracked products."""
        self.ensure_one()
        if self.state == 'received':
            return
        if not self.receipt_evidence or not self.picking_ids:
            raise GraphQLError('Physical receipt evidence is required.')
        for picking in self.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel')):
            if any(m.product_id.tracking != 'none' for m in picking.move_ids):
                raise GraphQLError('Lot/serial-controlled receipt requires manual tracking verification.')
            if picking.location_dest_id != self.target_location_id:
                raise GraphQLError('Receipt destination changed.')
            for move in picking.move_ids.filtered(lambda m: m.state not in ('done', 'cancel')):
                move.quantity = move.product_uom_qty
                if 'picked' in move._fields:
                    move.picked = True
            picking.button_validate()
            if picking.state != 'done':
                raise GraphQLError('Odoo receipt requires manual validation.')
        self.action_refresh()
        if self.state != 'received':
            raise GraphQLError('Verified receipt quantities differ from Shopify restock.')

    def write(self, vals):
        """Restrict direct approval changes to authorized warehouse managers."""
        if 'approved' in vals and not self.env.user.has_group('stock.group_stock_manager'):
            raise AccessError('Only a stock manager may approve a Shopify return.')
        return super().write(vals)

    def action_approve(self):
        """Approve a prepared receipt; approval alone is not evidence of physical return."""
        if not self.env.user.has_group('stock.group_stock_manager'):
            raise AccessError('Only a stock manager may approve a Shopify return.')
        self.write({'approved': True})
        return self.action_retry()
