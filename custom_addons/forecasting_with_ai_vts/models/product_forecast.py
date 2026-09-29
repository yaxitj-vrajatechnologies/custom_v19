# -*- coding: utf-8 -*-
import logging

from odoo import api, fields, models

_logger = logging.getLogger(__name__)


class AIProductForecastVTS(models.Model):
    _name = 'ai.product.forecast.vts'
    _description = 'AI Product Forecast'
    _order = 'id asc'
    _rec_name = 'product_sku'

    card_id = fields.Many2one(
        comodel_name='vraja.ai.card',
        string='Forecast Card',
        required=True,
        ondelete='cascade',
        readonly=True,
    )
    queue_id = fields.Many2one(
        comodel_name='forecasting.ai.queue',
        string='Forecast Queue',
        ondelete='cascade',
        readonly=True,
    )
    product_sku = fields.Char(readonly=True)
    selected_vendor_name = fields.Char(readonly=True)
    total_sold_quantity = fields.Float(readonly=True)
    average_daily_demand = fields.Float(readonly=True)
    seasonality_factor = fields.Float(readonly=True)
    base_forecast_quantity = fields.Float(readonly=True)
    holiday_adjustment_factor = fields.Float(readonly=True)
    adjusted_base_forecast_quantity = fields.Float(readonly=True)
    lead_time_days = fields.Float(readonly=True)
    lead_time_demand = fields.Float(readonly=True)
    order_cycle_days = fields.Float(readonly=True)
    order_cycle_demand = fields.Float(readonly=True)
    forecast_quantity = fields.Float(readonly=True)
    net_quantity = fields.Float(readonly=True)
    shortage_quantity = fields.Float(readonly=True)
    shortage_status = fields.Selection(
        selection=[
            ('shortage', 'Shortage'),
            ('in_stock', 'In Stock'),
        ],
        string='Shortage Status',
        compute='_compute_shortage_status',
        store=True,
        readonly=True,
    )
    forecast_confidence = fields.Char(readonly=True)
    forecast_calculation = fields.Text(readonly=True)
    holiday_season_context = fields.Text(readonly=True)
    holiday_adjustment_reason = fields.Text(readonly=True)
    forecast_reason = fields.Text(readonly=True)
    state = fields.Selection(
        selection=[
            ('unprocessed', 'Unprocessed'),
            ('processed', 'Processed'),
        ],
        default='unprocessed',
        required=True,
        copy=False,
        readonly=True,
    )
    purchase_order_id = fields.Many2one(
        comodel_name='purchase.order',
        string='Purchase Order',
        readonly=True,
        copy=False,
    )

    @api.depends('shortage_quantity')
    def _compute_shortage_status(self):
        """Group forecast lines by whether forecast demand exceeds free quantity."""
        for forecast in self:
            forecast.shortage_status = 'shortage' if forecast.shortage_quantity > 0 else 'in_stock'

    def action_create_or_update_purchase_order(self):
        """Manual action to create/update purchase orders for selected forecast lines."""
        result = self._create_or_update_purchase_orders(log_errors=False)
        if result['errors']:
            return self._forecast_notification(
                'Forecast Purchase Orders',
                '%s forecast lines processed. Errors: %s' % (
                    result['processed_count'],
                    '; '.join(result['errors']),
                ),
                'warning' if result['processed_count'] else 'danger',
                sticky=True,
            )
        return {'type': 'ir.actions.client', 'tag': 'reload'}

    @api.model
    def cron_create_or_update_purchase_orders(self):
        """Scheduled action to process all unprocessed shortage forecast lines."""
        forecasts = self.sudo().search([
            ('state', '=', 'unprocessed'),
            ('shortage_quantity', '>', 0),
        ])
        forecasts._create_or_update_purchase_orders(log_errors=True)

    def _create_or_update_purchase_orders(self, log_errors=False):
        """Create or update draft purchase orders for forecast shortages."""
        processed_count = 0
        errors = []
        for forecast in self.sudo():
            error = forecast._validate_purchase_order_processing()
            if error:
                errors.append(error)
                if log_errors:
                    _logger.warning(error)
                continue

            vendor = forecast._get_forecast_vendor()
            product = forecast._get_forecast_product()
            purchase_order = forecast._get_or_create_draft_purchase_order(vendor)
            forecast._create_purchase_order_line(purchase_order, product)
            forecast.write({
                'state': 'processed',
                'purchase_order_id': purchase_order.id,
            })
            processed_count += 1
        return {
            'processed_count': processed_count,
            'errors': errors,
        }

    def _validate_purchase_order_processing(self):
        """Return an error message when this forecast line cannot be processed."""
        self.ensure_one()
        if self.state == 'processed':
            return 'Forecast %s is already processed.' % (self.product_sku or self.id)
        if self.shortage_quantity <= 0:
            return 'Forecast %s does not have a shortage quantity.' % (self.product_sku or self.id)
        if not self.selected_vendor_name:
            return 'Forecast %s does not have a selected vendor.' % (self.product_sku or self.id)
        if not self.product_sku:
            return 'Forecast line %s does not have a product SKU.' % self.id
        if not self._get_forecast_vendor():
            return 'Vendor "%s" was not found for forecast %s.' % (
                self.selected_vendor_name,
                self.product_sku,
            )
        if not self._get_forecast_product():
            return 'Product with SKU "%s" was not found.' % self.product_sku
        return False

    def _get_forecast_vendor(self):
        """Find the purchase vendor by forecast vendor name."""
        self.ensure_one()
        if not self.selected_vendor_name:
            return self.env['res.partner']
        return self.env['res.partner'].sudo().search([
            ('name', '=', self.selected_vendor_name),
        ], limit=1)

    def _get_forecast_product(self):
        """Find the product variant by forecast SKU."""
        self.ensure_one()
        if not self.product_sku:
            return self.env['product.product']
        return self.env['product.product'].sudo().search([
            ('default_code', '=', self.product_sku),
        ], limit=1)

    def _get_or_create_draft_purchase_order(self, vendor):
        """Return an existing draft PO for the vendor or create a new one."""
        self.ensure_one()
        purchase_order = self.env['purchase.order'].sudo().search([
            ('partner_id', '=', vendor.id),
            ('state', '=', 'draft'),
        ], order='id asc', limit=1)
        if purchase_order:
            return purchase_order
        return self.env['purchase.order'].sudo().create({
            'partner_id': vendor.id,
        })

    def _create_purchase_order_line(self, purchase_order, product):
        """Create a PO line for this forecast shortage."""
        self.ensure_one()
        seller = product._select_seller(
            partner_id=purchase_order.partner_id,
            quantity=self.shortage_quantity,
            date=fields.Date.context_today(self),
            uom_id=product.uom_po_id,
        )
        price_unit = seller.price if seller else product.standard_price
        self.env['purchase.order.line'].sudo().create({
            'order_id': purchase_order.id,
            'product_id': product.id,
            'name': product.display_name,
            'product_qty': self.shortage_quantity,
            'product_uom': product.uom_po_id.id,
            'price_unit': price_unit,
            'date_planned': fields.Datetime.now(),
        })

    def _forecast_notification(self, title, message, notification_type='info', sticky=False):
        """Build a standard Odoo client notification action."""
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': title,
                'message': message,
                'type': notification_type,
                'sticky': sticky,
            },
        }
