# -*- coding: utf-8 -*-
from odoo import fields, models, api
import base64
import io
import json
import logging
import math
from collections import defaultdict
from datetime import date, datetime

_logger = logging.getLogger("------- Forecast Agent VTS -------")

OPENAI_API_KEY = ''
OPENAI_MODEL = 'gpt-5'
OPENAI_API_BASE_URL = 'https://api.openai.com/v1'
AI_FORECAST_PRODUCTS_PER_QUEUE = 50


class VrajaAICard(models.Model):
    _inherit = 'vraja.ai.card'
    _rec_name = 'vraja_common_card_name'

    vraja_common_store = fields.Selection(
        selection_add=[('ai_forecast', 'Forecast')]
    )
    ai_forecast_attachment_id = fields.Many2one(
        comodel_name='ir.attachment',
        string='Forecast Data Generated File',
        readonly=True
    )
    ai_forecast_analysis_input_attachment_id = fields.Many2one(
        comodel_name='ir.attachment',
        string='Forecast Analysis Input File',
        readonly=True
    )
    ai_forecast_analysis_input_generated_on = fields.Datetime(
        string='Forecast Analysis Input Generated On',
        readonly=True
    )
    ai_forecast_result_attachment_id = fields.Many2one(
        comodel_name='ir.attachment',
        string='Forecast Result File',
        readonly=True
    )
    ai_forecast_result_file_generated_on = fields.Datetime(
        string='Forecast Result File Generated On',
        readonly=True
    )
    ai_forecast_file_generated_on = fields.Datetime(
        string='Forecast Data Generated On',
        readonly=True
    )
    ai_forecast_analysis_result = fields.Text(
        string='Forecast AI Analysis Result',
        readonly=True
    )
    ai_forecast_analysis_error = fields.Text(
        string='Forecast AI Analysis Error',
        readonly=True
    )
    ai_forecast_analyzed_on = fields.Datetime(
        string='Forecast AI Analyzed On',
        readonly=True
    )
    ai_forecast_openai_file_id = fields.Char(
        string='Forecast OpenAI File ID',
        readonly=True
    )
    ai_forecast_openai_response_id = fields.Char(
        string='Forecast OpenAI Response ID',
        readonly=True
    )
    ai_forecast_precomputed_analysis = fields.Text(
        string='Pre-computed Analysis (JSON)',
        readonly=True,
        help="Stores the pre-computed sales + purchase analysis as JSON."
    )
    ai_forecast_company_information = fields.Text(
        string='Forecast Company Information',
        help="Business context used by AI while generating forecast predictions."
    )
    ai_forecast_config_selection = fields.Selection(
        selection=[
            ('template', 'Product Templates'),
            ('category', 'Product Categories'),
            ('vendor', 'Vendors'),
        ],
        string='Forecast Product Selection',
        default='category',
        help="Controls which products are included when forecast batches are prepared."
    )
    ai_forecast_product_template_ids = fields.Many2many(
        comodel_name='product.template',
        relation='vraja_ai_forecast_product_template_rel',
        column1='card_id',
        column2='product_tmpl_id',
        string='Forecast Product Templates',
    )
    ai_forecast_product_category_ids = fields.Many2many(
        comodel_name='product.category',
        relation='vraja_ai_forecast_product_category_rel',
        column1='card_id',
        column2='category_id',
        string='Forecast Product Categories',
    )
    ai_forecast_vendor_ids = fields.Many2many(
        comodel_name='res.partner',
        relation='vraja_ai_forecast_vendor_rel',
        column1='card_id',
        column2='partner_id',
        string='Forecast Vendors',
    )
    ai_forecast_days = fields.Integer(
        string='Forecast Days',
        default=30,
        help="Number of future days to forecast in each AI batch."
    )
    ai_forecast_history_days = fields.Integer(
        string='History Days',
        default=365,
        help="Saved configuration for how much history the user wants considered."
    )

    @api.model
    def cron_generate_order_export_xlsx(self):
        """Cron entrypoint to sync order data and refresh precomputed analysis JSON."""
        self.sudo().generate_order_export_xlsx()

    @api.model
    def cron_prepare_ai_forecast_batches(self):
        """Cron entrypoint to rebuild current forecast queues from precomputed JSON."""
        card = self.sudo()._get_or_create_export_record()
        try:
            card._prepare_ai_forecast_batches()
        except ValueError as error:
            _logger.warning('Forecast batch preparation skipped: %s', error)

    @api.model
    def cron_process_next_ai_forecast_queue(self):
        """Cron entrypoint to process one draft forecast queue per scheduled run."""
        card = self.sudo()._get_or_create_export_record()
        card._process_next_ai_forecast_queue()

    @api.model
    def generate_order_export_xlsx(self):
        """Append new confirmed orders to the export XLSX and update analysis JSON."""
        export_record = self._get_or_create_export_record()
        workbook = self._get_or_create_workbook(export_record)
        sales_sheet = self._get_or_create_sheet(workbook, 'Sales Orders', self._sales_headers(), datetime_cols={2})
        purchase_sheet = self._get_or_create_sheet(
            workbook,
            'Purchase Orders',
            self._purchase_headers(),
            datetime_cols={2, 12, 13},
        )

        create_mode = not export_record.ai_forecast_attachment_id or not export_record.ai_forecast_attachment_id.datas
        sales_orders = self._get_sales_orders_to_append(create_mode=create_mode)
        purchase_orders = self._get_purchase_orders_to_append(create_mode=create_mode)

        # -----------------------------------------------------------------
        # STEP 1: Pre-compute sales + purchase analysis from Odoo records.
        #
        # On first run (create_mode=True):  we fetch ALL confirmed orders
        #   and build the analysis from scratch.
        #
        # On subsequent runs (create_mode=False): we fetch only NEW (not yet
        #   exported) orders, compute their analysis, then MERGE the result
        #   into the existing ai_forecast_precomputed_analysis stored on the record.
        #
        # Merging rules:
        #   - Sales: totals and month/city dicts are summed per SKU.
        #     earliest/latest dates are min/max across both datasets.
        #   - Purchase: vendor order-date lists and lead-time rows are
        #     combined, then cycle days and lead times are re-averaged.
        #
        # GPT only receives the final merged JSON and is asked to calculate
        #   seasonality factors (sales) and forecasts (both).
        # -----------------------------------------------------------------
        new_sales_analysis = export_record._compute_sales_analysis(sales_orders)
        new_purchase_analysis = export_record._compute_purchase_analysis(purchase_orders)

        if create_mode or not export_record.ai_forecast_precomputed_analysis:
            # First run — store as-is.
            merged = {
                'sales_analysis': new_sales_analysis,
                'purchase_analysis': new_purchase_analysis,
            }
        else:
            # Subsequent run — merge new data into existing stored analysis.
            existing = json.loads(export_record.ai_forecast_precomputed_analysis)
            merged = {
                'sales_analysis': export_record._merge_sales_analysis(
                    existing.get('sales_analysis', {}),
                    new_sales_analysis,
                ),
                'purchase_analysis': export_record._merge_purchase_analysis(
                    existing.get('purchase_analysis', {}),
                    new_purchase_analysis,
                ),
            }

        self._append_sales_orders(sales_sheet, sales_orders)
        self._append_purchase_orders(purchase_sheet, purchase_orders)

        output = io.BytesIO()
        workbook.save(output)
        output.seek(0)

        filename = self._get_export_filename()
        attachment_values = {
            'name': filename,
            'type': 'binary',
            'datas': base64.b64encode(output.read()),
            'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            'res_model': export_record._name,
            'res_id': export_record.id,
        }
        if export_record.ai_forecast_attachment_id:
            export_record.ai_forecast_attachment_id.write(attachment_values)
            attachment = export_record.ai_forecast_attachment_id
        else:
            attachment = self.env['ir.attachment'].create(attachment_values)

        exported_on = fields.Datetime.now()
        export_record.write({
            'ai_forecast_attachment_id': attachment.id,
            'ai_forecast_file_generated_on': exported_on,
            'ai_forecast_precomputed_analysis': json.dumps(merged),   # <-- save merged JSON
        })
        export_record._generate_ai_forecast_analysis_input_xlsx()
        self._mark_exported(sales_orders, purchase_orders, exported_on)
        return attachment

    # =========================================================================
    # PRE-COMPUTATION: SALES ANALYSIS
    # =========================================================================
    def _compute_sales_analysis(self, sales_orders):
        """
        Compute sales analysis purely from Odoo sale.order records.

        Returns a dict with:
          - earliest_order_date / latest_order_date  (strings YYYY-MM-DD or None)
          - products: list of dicts, one per SKU, each containing:
              product_sku
              total_quantity_sold
              month_wise_quantity_sold        { "YYYY-MM": qty }
              city_wise_quantity_sold         { "City":    qty }
              month_wise_average_unit_price   { "YYYY-MM": avg_price }

        month_wise_average_unit_price:
          - Simple average of price_unit across all order lines for that
            SKU in that month (zeros included).
          - Rounded to 2 decimal places.
          - Useful for spotting months where discounts were applied
            (average price dips below the normal range).

        NOTE: month_wise_seasonality_factor is intentionally NOT computed here.
        It requires the full date range (earliest → latest) to derive average
        monthly demand, so we leave that calculation to GPT which receives
        this dict along with earliest/latest dates.
        """
        all_dates = []
        # SKU -> accumulated data
        products = defaultdict(lambda: {
            'total_quantity_sold': 0.0,
            'month_wise_quantity_sold': defaultdict(float),
            'city_wise_quantity_sold': defaultdict(float),
            'month_wise_unit_prices': defaultdict(list),  # { "YYYY-MM": [price, ...] }
        })

        for order in sales_orders:
            # Convert UTC datetime to the user's timezone for correct month grouping
            order_date = (
                fields.Datetime.context_timestamp(self, order.date_order).date()
                if order.date_order else None
            )
            if order_date:
                all_dates.append(order_date)
            month_key = order_date.strftime('%Y-%m') if order_date else None

            # City priority: Delivery → Customer → Invoice → "Unknown"
            delivery = order.partner_shipping_id
            customer = order.partner_id
            invoice = order.partner_invoice_id
            city = delivery.city or customer.city or invoice.city or 'Unknown'

            for line in order.order_line.filtered(lambda l: not l.display_type):
                sku = line.product_id.default_code
                if not sku:
                    continue
                qty = line.product_uom_qty or 0.0
                products[sku]['total_quantity_sold'] += qty
                if month_key:
                    products[sku]['month_wise_quantity_sold'][month_key] += qty
                    # Collect price_unit for average calculation (zeros included)
                    products[sku]['month_wise_unit_prices'][month_key].append(
                        line.price_unit or 0.0
                    )
                products[sku]['city_wise_quantity_sold'][city] += qty

        earliest = min(all_dates).strftime('%Y-%m-%d') if all_dates else None
        latest = max(all_dates).strftime('%Y-%m-%d') if all_dates else None

        products_list = []
        for sku, data in sorted(products.items()):
            # Compute simple average unit price per month from collected price lists
            month_wise_avg_price = {}
            for month, prices in sorted(data['month_wise_unit_prices'].items()):
                if prices:
                    month_wise_avg_price[month] = round(sum(prices) / len(prices), 2)

            products_list.append({
                'product_sku': sku,
                'total_quantity_sold': data['total_quantity_sold'],
                'month_wise_quantity_sold': dict(sorted(data['month_wise_quantity_sold'].items())),
                'city_wise_quantity_sold': dict(sorted(data['city_wise_quantity_sold'].items())),
                'month_wise_average_unit_price': month_wise_avg_price,
            })

        return {
            'earliest_order_date': earliest,
            'latest_order_date': latest,
            'products': products_list,
        }

    def _merge_sales_analysis(self, existing, new):
        """
        Merge a newly-computed sales_analysis dict into the existing one.

        - earliest_order_date: take the minimum of both
        - latest_order_date:   take the maximum of both
        - Per SKU: sum total_quantity_sold, sum month/city dicts
        - New SKUs not in existing are simply appended
        """
        # Resolve date range
        dates = [
            d for d in [
                existing.get('earliest_order_date'),
                new.get('earliest_order_date'),
            ] if d
        ]
        earliest = min(dates) if dates else None

        dates = [
            d for d in [
                existing.get('latest_order_date'),
                new.get('latest_order_date'),
            ] if d
        ]
        latest = max(dates) if dates else None

        # Index existing products by SKU for easy lookup
        existing_by_sku = {p['product_sku']: p for p in existing.get('products', [])}

        for new_product in new.get('products', []):
            sku = new_product['product_sku']
            if sku not in existing_by_sku:
                # Brand new SKU — just add it
                existing_by_sku[sku] = new_product
            else:
                ex = existing_by_sku[sku]
                # Sum total quantity
                ex['total_quantity_sold'] += new_product['total_quantity_sold']

                # Sum month_wise_quantity_sold
                for month, qty in new_product['month_wise_quantity_sold'].items():
                    ex['month_wise_quantity_sold'][month] = (
                        ex['month_wise_quantity_sold'].get(month, 0.0) + qty
                    )
                ex['month_wise_quantity_sold'] = dict(
                    sorted(ex['month_wise_quantity_sold'].items())
                )

                # Sum city_wise_quantity_sold
                for city, qty in new_product['city_wise_quantity_sold'].items():
                    ex['city_wise_quantity_sold'][city] = (
                        ex['city_wise_quantity_sold'].get(city, 0.0) + qty
                    )

                # Merge month_wise_average_unit_price.
                # We cannot recover the original price lists from stored averages,
                # so we re-average the two stored averages (simple average of averages).
                # This is an approximation — accurate when batch sizes are similar.
                existing_prices = ex.get('month_wise_average_unit_price', {})
                new_prices = new_product.get('month_wise_average_unit_price', {})
                all_months = set(existing_prices) | set(new_prices)
                merged_prices = {}
                for month in sorted(all_months):
                    old_price = existing_prices.get(month)
                    new_price = new_prices.get(month)
                    if old_price is not None and new_price is not None:
                        # Both batches have data for this month — average them
                        merged_prices[month] = round((old_price + new_price) / 2, 2)
                    elif old_price is not None:
                        merged_prices[month] = old_price
                    else:
                        merged_prices[month] = new_price
                ex['month_wise_average_unit_price'] = merged_prices

        return {
            'earliest_order_date': earliest,
            'latest_order_date': latest,
            'products': list(existing_by_sku.values()),
        }

    # =========================================================================
    # PRE-COMPUTATION: PURCHASE ANALYSIS
    # =========================================================================
    def _compute_purchase_analysis(self, purchase_orders):
        """
        Compute purchase analysis purely from Odoo purchase.order records.

        Returns a dict with:
          vendors: list of dicts, one per vendor, each containing:
            vendor_name
            average_order_cycle_days   (float rounded to 2dp, or None)
            products: list of dicts, one per SKU, each containing:
              product_sku
              average_lead_time_days   (float rounded to 2dp)

        How cycle days are calculated:
          - Collect all distinct order dates for the vendor (one per Order Name)
          - Sort chronologically
          - Calculate gaps between consecutive dates in days
          - average_order_cycle_days = mean of those gaps
          - If fewer than 2 distinct order dates → None

        How lead time is calculated:
          - lead_time_days = Done Date - Order Date  (actual receipt time)
          - Rows missing Order Date or Done Date are skipped
          - average_lead_time_days = mean of lead_time_days for that vendor+SKU
        """
        # vendor_name -> { order_dates: set of (order_name, date),
        #                  products: { sku -> [lead_time_days, ...] } }
        vendors = defaultdict(lambda: {
            'order_name_dates': {},  # order_name -> date  (dedup by order name)
            'products': defaultdict(list),
        })

        for order in purchase_orders:
            vendor_name = order.partner_id.name
            if not vendor_name:
                continue

            order_date = (
                fields.Datetime.context_timestamp(self, order.date_order).date()
                if order.date_order else None
            )

            # Track one date per Order Name for cycle-days calculation
            if order_date and order.name not in vendors[vendor_name]['order_name_dates']:
                vendors[vendor_name]['order_name_dates'][order.name] = order_date

            for line in order.order_line.filtered(lambda l: not l.display_type):
                sku = line.product_id.default_code
                if not sku:
                    continue

                done_date = self._get_done_date(line)

                # Skip if either Order Date or Done Date is missing
                if not order_date or not done_date:
                    continue

                # Convert done_date (datetime) to date if needed
                if isinstance(done_date, datetime):
                    done_date = fields.Datetime.context_timestamp(self, done_date).date()

                lead_time_days = (done_date - order_date).days
                vendors[vendor_name]['products'][sku].append(lead_time_days)

        # Build the final structure
        result_vendors = []
        for vendor_name, data in sorted(vendors.items()):
            # --- Average order cycle days ---
            sorted_dates = sorted(data['order_name_dates'].values())
            if len(sorted_dates) >= 2:
                gaps = [
                    (sorted_dates[i + 1] - sorted_dates[i]).days
                    for i in range(len(sorted_dates) - 1)
                ]
                avg_cycle = round(sum(gaps) / len(gaps), 2)
            else:
                avg_cycle = None

            # --- Average lead time per SKU ---
            products_list = []
            for sku, lead_times in sorted(data['products'].items()):
                if lead_times:
                    avg_lead = round(sum(lead_times) / len(lead_times), 2)
                    products_list.append({
                        'product_sku': sku,
                        'average_lead_time_days': avg_lead,
                    })

            result_vendors.append({
                'vendor_name': vendor_name,
                'average_order_cycle_days': avg_cycle,
                'products': products_list,
            })

        return {'vendors': result_vendors}

    def _merge_purchase_analysis(self, existing, new):
        """
        Merge newly-computed purchase_analysis into the existing one.

        For each vendor:
          - Merge order_name_dates dicts (union, no duplicates by order name)
          - Re-compute average_order_cycle_days from the merged date set
          - Per SKU: combine lead_time_days lists and re-average

        Because we store raw date lists and lead time lists during merge,
        we need a slightly richer intermediate format.  The stored
        ai_forecast_precomputed_analysis only holds the final averaged numbers, so
        we reconstruct them from the averaged values by treating each
        average as a single observation — this is an approximation.

        For a precise merge we would need to store raw lists in
        ai_forecast_precomputed_analysis.  For now, the approximation is acceptable
        because incremental batches are typically small relative to the
        full dataset.
        """
        existing_by_vendor = {v['vendor_name']: v for v in existing.get('vendors', [])}

        for new_vendor in new.get('vendors', []):
            vname = new_vendor['vendor_name']
            if vname not in existing_by_vendor:
                existing_by_vendor[vname] = new_vendor
            else:
                ex = existing_by_vendor[vname]

                # Cycle days: re-average using existing avg as one observation
                # and new avg as another (weighted equally — approximation)
                old_cycle = ex.get('average_order_cycle_days')
                new_cycle = new_vendor.get('average_order_cycle_days')
                if old_cycle is not None and new_cycle is not None:
                    ex['average_order_cycle_days'] = round((old_cycle + new_cycle) / 2, 2)
                elif new_cycle is not None:
                    ex['average_order_cycle_days'] = new_cycle
                # else keep old value

                # Lead times per SKU
                existing_products = {p['product_sku']: p for p in ex.get('products', [])}
                for new_product in new_vendor.get('products', []):
                    sku = new_product['product_sku']
                    if sku not in existing_products:
                        existing_products[sku] = new_product
                    else:
                        # Re-average (approximation: treat each avg as one observation)
                        old_lead = existing_products[sku]['average_lead_time_days']
                        new_lead = new_product['average_lead_time_days']
                        existing_products[sku]['average_lead_time_days'] = round(
                            (old_lead + new_lead) / 2, 2
                        )
                ex['products'] = list(existing_products.values())

        return {'vendors': list(existing_by_vendor.values())}

    # =========================================================================
    # ANALYSIS XLSX INPUT
    # =========================================================================
    def _generate_ai_forecast_analysis_input_xlsx(self):
        """Create the downloadable analysis-input XLSX from precomputed JSON."""
        self.ensure_one()
        precomputed = json.loads(self.ai_forecast_precomputed_analysis or '{}')

        from openpyxl import Workbook
        from openpyxl.styles import Font
        from openpyxl.utils import get_column_letter

        workbook = Workbook()
        sales_sheet = workbook.active
        sales_sheet.title = 'Sales Analysis'
        purchase_sheet = workbook.create_sheet('Purchase Analysis')

        sales_headers = [
            'product_sku',
            'total_quantity_sold',
            'analysis_type',
            'year_month',
            'month_wise_quantity_sold',
            'month_wise_average_unit_price',
            'city',
            'city_wise_quantity_sold',
        ]
        purchase_headers = [
            'vendor_name',
            'average_order_cycle_days',
            'product_sku',
            'average_lead_time_days',
        ]

        self._write_analysis_headers(sales_sheet, sales_headers, Font)
        self._write_analysis_headers(purchase_sheet, purchase_headers, Font)
        self._append_sales_analysis_rows(sales_sheet, precomputed.get('sales_analysis') or {})
        self._append_purchase_analysis_rows(purchase_sheet, precomputed.get('purchase_analysis') or {})
        self._fit_analysis_columns(sales_sheet, sales_headers, get_column_letter)
        self._fit_analysis_columns(purchase_sheet, purchase_headers, get_column_letter)

        output = io.BytesIO()
        workbook.save(output)
        output.seek(0)

        filename = self._get_analysis_input_filename()
        attachment_values = {
            'name': filename,
            'type': 'binary',
            'datas': base64.b64encode(output.read()),
            'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            'res_model': self._name,
            'res_id': self.id,
        }
        if self.ai_forecast_analysis_input_attachment_id:
            self.ai_forecast_analysis_input_attachment_id.write(attachment_values)
            attachment = self.ai_forecast_analysis_input_attachment_id
        else:
            attachment = self.env['ir.attachment'].sudo().create(attachment_values)

        self.write({
            'ai_forecast_analysis_input_attachment_id': attachment.id,
            'ai_forecast_analysis_input_generated_on': fields.Datetime.now(),
        })
        return attachment

    def _write_analysis_headers(self, sheet, headers, font_class):
        """Write bold headers and freeze panes for an analysis worksheet."""
        sheet.append(headers)
        for cell in sheet[1]:
            cell.font = font_class(bold=True)
        sheet.freeze_panes = 'A2'

    def _append_sales_analysis_rows(self, sheet, sales_analysis):
        """Flatten product sales analysis into month and city worksheet rows."""
        for product in sales_analysis.get('products', []):
            sku = product.get('product_sku') or ''
            total_qty = product.get('total_quantity_sold') or 0.0
            month_quantities = product.get('month_wise_quantity_sold') or {}
            month_prices = product.get('month_wise_average_unit_price') or {}
            cities = product.get('city_wise_quantity_sold') or {}

            for month in sorted(set(month_quantities) | set(month_prices)):
                sheet.append([
                    sku,
                    total_qty,
                    'month',
                    month,
                    month_quantities.get(month, 0.0),
                    month_prices.get(month, ''),
                    '',
                    '',
                ])

            for city, city_qty in sorted(cities.items()):
                sheet.append([
                    sku,
                    total_qty,
                    'city',
                    '',
                    '',
                    '',
                    city,
                    city_qty,
                ])

    def _append_purchase_analysis_rows(self, sheet, purchase_analysis):
        """Flatten vendor purchase analysis into worksheet rows."""
        for vendor in purchase_analysis.get('vendors', []):
            vendor_name = vendor.get('vendor_name') or ''
            avg_cycle = vendor.get('average_order_cycle_days')
            for product in vendor.get('products') or []:
                sheet.append([
                    vendor_name,
                    avg_cycle if avg_cycle is not None else '',
                    product.get('product_sku') or '',
                    product.get('average_lead_time_days') if product.get('average_lead_time_days') is not None else '',
                ])

    def _fit_analysis_columns(self, sheet, headers, get_column_letter):
        """Resize analysis worksheet columns with a conservative max width."""
        for col, header in enumerate(headers, start=1):
            max_length = len(header)
            for cell in sheet[get_column_letter(col)]:
                max_length = max(max_length, len(str(cell.value or '')))
            sheet.column_dimensions[get_column_letter(col)].width = min(max(max_length + 2, 12), 34)

    @api.model
    def _get_analysis_input_filename(self):
        """Return the generated analysis-input XLSX filename for today."""
        return 'Forecast_Analysis_Input_%s.xlsx' % fields.Date.context_today(self).strftime('%Y%m%d')

    # =========================================================================
    # GPT ANALYSIS  (forecasts only — seasonality + forecast calculations)
    # =========================================================================
    @api.model
    def action_ai_forecast_get_default_card_id(self):
        """Return the forecast card id so the dashboard can recover after refresh."""
        return self.sudo()._get_or_create_export_record().id

    def action_ai_forecast_generate_and_run(self):
        """Sync source data and prepare fresh forecast queues from the dashboard."""
        self.ensure_one()
        try:
            self.sudo().generate_order_export_xlsx()
            queue_count = self.sudo()._prepare_ai_forecast_batches()
        except ValueError as error:
            return self._ai_forecast_notification(
                'Forecast Batches',
                str(error),
                'danger',
            )
        return self._ai_forecast_notification(
            'Forecast Analysis',
            'Forecast data generated and %s forecast batches prepared.' % queue_count,
            'success',
        )

    def action_ai_forecast_sync_data(self):
        """Dashboard action to sync order data without preparing or processing queues."""
        self.ensure_one()
        self.sudo().generate_order_export_xlsx()
        return self._ai_forecast_notification(
            'Forecast Data',
            'Forecast data file and precomputed JSON updated.',
            'success',
        )

    def action_ai_forecast_prepare_batches(self):
        """Dashboard action to clear old queues and create current product batches."""
        self.ensure_one()
        try:
            queue_count = self.sudo()._prepare_ai_forecast_batches()
        except ValueError as error:
            return self._ai_forecast_notification(
                'Forecast Batches',
                str(error),
                'danger',
            )
        return self._ai_forecast_notification(
            'Forecast Batches',
            '%s forecast batches prepared.' % queue_count,
            'success',
        )

    def action_ai_forecast_process_next_queue(self):
        """Dashboard action to process one draft forecast queue immediately."""
        self.ensure_one()
        queue = self.sudo()._process_next_ai_forecast_queue()
        if not queue:
            return self._ai_forecast_notification(
                'Forecast Queue',
                'No draft forecast batch is available.',
                'warning',
            )
        if queue.state == 'done':
            return self._ai_forecast_notification(
                'Forecast Queue',
                '%s processed successfully.' % queue.name,
                'success',
            )
        return self._ai_forecast_notification(
            'Forecast Queue',
            '%s failed. Check the queue error.' % queue.name,
            'danger',
        )

    def action_ai_forecast_open_batches(self):
        """Open the current card's forecast batch records in list/form views."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Forecast Batches',
            'res_model': 'forecasting.ai.queue',
            'view_mode': 'list,form',
            'views': [(False, 'list'), (False, 'form')],
            'domain': [('card_id', '=', self.id)],
            'context': {
                'default_card_id': self.id,
                'search_default_card_id': self.id,
            },
            'target': 'current',
        }

    def action_ai_forecast_open_product_forecasts(self):
        """Open persisted product forecast records without dashboard filtering."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Product Forecasts',
            'res_model': 'ai.product.forecast.vts',
            'view_mode': 'list,form',
            'views': [(False, 'list'), (False, 'form')],
            'domain': [],
            'context': {
                'search_default_group_by_shortage_status': 1,
                'search_default_group_by_state': 1,
            },
            'target': 'current',
        }

    def _prepare_ai_forecast_batches(self):
        """Build 50-product forecast queues from the current precomputed JSON."""
        self.ensure_one()
        self._validate_ai_forecast_batch_configuration()
        precomputed = json.loads(self.ai_forecast_precomputed_analysis or '{}')
        sales_analysis = precomputed.get('sales_analysis') or {}
        purchase_analysis = precomputed.get('purchase_analysis') or {}
        products = self._filter_ai_forecast_products_for_batches(
            sales_analysis.get('products') or []
        )
        if not products:
            raise ValueError(
                'No matching products were found in the precomputed forecast data for the selected configuration.'
            )

        queue_model = self.env['forecasting.ai.queue'].sudo()
        # A new batch preparation starts a fresh forecast cycle; old queues
        # and their aggregated dashboard result must not mix with new output.
        self.env['ai.product.forecast.vts'].sudo().search([]).unlink()
        queue_model.search([('card_id', '=', self.id)]).unlink()
        self._clear_ai_forecast_queue_results()

        queue_count = 0
        for batch_index, product_batch in enumerate(
            self._ai_forecast_product_batches(products),
            start=1,
        ):
            batch_json = self._build_ai_forecast_batch_json(
                sales_analysis,
                purchase_analysis,
                product_batch,
            )
            product_skus = [
                product.get('product_sku')
                for product in product_batch
                if product.get('product_sku')
            ]
            queue_count += 1
            queue_model.create({
                'name': 'Forecast Batch %s' % batch_index,
                'card_id': self.id,
                'batch_index': batch_index,
                'product_skus': ', '.join(product_skus),
                'batch_json': json.dumps(batch_json, separators=(',', ':')),
            })
        return queue_count

    @api.model
    def action_ai_forecast_prepare_batches_from_products(self, products):
        """Server-action entrypoint to prepare forecast batches for selected variants."""
        card = self.sudo()._get_or_create_export_record()
        try:
            queue_count = card._prepare_ai_forecast_batches_for_products(products.sudo())
        except ValueError as error:
            return card._ai_forecast_notification(
                'Forecast Batches',
                str(error),
                'danger',
            )
        return card._ai_forecast_notification(
            'Forecast Batches',
            '%s forecast batches prepared for selected products.' % queue_count,
            'success',
        )

    def _prepare_ai_forecast_batches_for_products(self, products):
        """Build forecast queues from explicitly selected product variants."""
        self.ensure_one()
        products = products.exists()
        if not products:
            raise ValueError('Please select at least one product before preparing forecast batches.')

        selected_skus = set(
            sku
            for sku in products.mapped('default_code')
            if sku
        )
        if not selected_skus:
            raise ValueError('Selected products must have an internal reference before preparing forecast batches.')

        precomputed = json.loads(self.ai_forecast_precomputed_analysis or '{}')
        sales_analysis = precomputed.get('sales_analysis') or {}
        purchase_analysis = precomputed.get('purchase_analysis') or {}
        product_rows = [
            product
            for product in (sales_analysis.get('products') or [])
            if product.get('product_sku') in selected_skus
        ]
        if not product_rows:
            raise ValueError(
                'No selected products were found in the precomputed forecast data.'
            )

        matched_skus = {
            product.get('product_sku')
            for product in product_rows
            if product.get('product_sku')
        }
        queue_model = self.env['forecasting.ai.queue'].sudo()
        self.env['ai.product.forecast.vts'].sudo().search([
            ('card_id', '=', self.id),
            ('product_sku', 'in', list(matched_skus)),
        ]).unlink()
        queue_model.search([
            ('card_id', '=', self.id),
            ('state', '=', 'done'),
        ]).unlink()
        self._rebuild_ai_forecast_analysis_result_from_queues()

        last_queue = queue_model.search([
            ('card_id', '=', self.id),
        ], order='batch_index desc, id desc', limit=1)
        next_batch_index = (last_queue.batch_index or 0) + 1 if last_queue else 1
        queue_count = 0
        for product_batch in self._ai_forecast_product_batches(product_rows):
            batch_json = self._build_ai_forecast_batch_json(
                sales_analysis,
                purchase_analysis,
                product_batch,
            )
            product_skus = [
                product.get('product_sku')
                for product in product_batch
                if product.get('product_sku')
            ]
            queue_model.create({
                'name': 'Selected Product Forecast Batch %s' % next_batch_index,
                'card_id': self.id,
                'batch_index': next_batch_index,
                'product_skus': ', '.join(product_skus),
                'batch_json': json.dumps(batch_json, separators=(',', ':')),
            })
            queue_count += 1
            next_batch_index += 1
        return queue_count

    def _validate_ai_forecast_batch_configuration(self):
        """Ensure product-scope configuration exists before replacing queues."""
        self.ensure_one()
        selection = self.ai_forecast_config_selection or 'category'
        if selection == 'template' and not self.ai_forecast_product_template_ids:
            raise ValueError('Please configure at least one product template before preparing forecast batches.')
        if selection == 'vendor' and not self.ai_forecast_vendor_ids:
            raise ValueError('Please configure at least one vendor before preparing forecast batches.')
        if selection == 'category' and not self.ai_forecast_product_category_ids:
            raise ValueError('Please configure at least one product category before preparing forecast batches.')

    def _filter_ai_forecast_products_for_batches(self, products):
        """Return only precomputed product rows matching the saved forecast config."""
        configured_skus = self._get_ai_forecast_config_product_skus()
        if not configured_skus:
            return []
        return [
            product
            for product in products
            if product.get('product_sku') in configured_skus
        ]

    def _get_ai_forecast_config_product_skus(self):
        """Resolve configured templates/categories/vendors into product default codes."""
        self.ensure_one()
        products = self._get_ai_forecast_config_products()
        return set(
            sku
            for sku in products.mapped('default_code')
            if sku
        )

    def _get_ai_forecast_config_products(self):
        """Resolve the dashboard product-scope configuration into product variants."""
        self.ensure_one()
        product_model = self.env['product.product'].sudo()
        selection = self.ai_forecast_config_selection or 'category'

        if selection == 'template':
            return self.ai_forecast_product_template_ids.sudo().mapped('product_variant_ids')

        if selection == 'category':
            if not self.ai_forecast_product_category_ids:
                return product_model
            return product_model.search([
                ('categ_id', 'child_of', self.ai_forecast_product_category_ids.ids),
            ])

        if not self.ai_forecast_vendor_ids:
            return product_model

        supplierinfo_model = self.env['product.supplierinfo'].sudo()
        vendor_related_product_records = supplierinfo_model.search([
            ('partner_id', 'in', self.ai_forecast_vendor_ids.ids),
        ])
        direct_products = vendor_related_product_records.mapped('product_id')
        templates_with_supplier = vendor_related_product_records.mapped('product_tmpl_id')
        variants_from_templates = product_model.search([
            ('product_tmpl_id', 'in', templates_with_supplier.ids),
        ])
        return direct_products | variants_from_templates

    def _clear_ai_forecast_queue_results(self):
        """Clear aggregated AI output before creating a new forecast queue cycle."""
        self.write({
            'ai_forecast_analysis_result': False,
            'ai_forecast_analysis_error': False,
            'ai_forecast_analyzed_on': False,
            'ai_forecast_openai_file_id': False,
            'ai_forecast_openai_response_id': False,
            'ai_forecast_result_attachment_id': False,
            'ai_forecast_result_file_generated_on': False,
        })

    def _ai_forecast_product_batches(self, products):
        """Yield product chunks sized for one GPT queue request."""
        for index in range(0, len(products), AI_FORECAST_PRODUCTS_PER_QUEUE):
            yield products[index:index + AI_FORECAST_PRODUCTS_PER_QUEUE]

    def _build_ai_forecast_batch_json(self, sales_analysis, purchase_analysis, product_batch):
        """Create a queue JSON payload with sales products and matching vendors only."""
        product_skus = {
            product.get('product_sku')
            for product in product_batch
            if product.get('product_sku')
        }
        vendors = []
        for vendor in purchase_analysis.get('vendors') or []:
            # Include all vendors that supply any product in this batch, but
            # keep only the matching product rows to control prompt size.
            matched_products = [
                product
                for product in (vendor.get('products') or [])
                if product.get('product_sku') in product_skus
            ]
            if not matched_products:
                continue
            vendors.append({
                'vendor_name': vendor.get('vendor_name'),
                'average_order_cycle_days': vendor.get('average_order_cycle_days'),
                'products': matched_products,
            })

        return {
            'sales_analysis': {
                'earliest_order_date': sales_analysis.get('earliest_order_date'),
                'latest_order_date': sales_analysis.get('latest_order_date'),
                'products': product_batch,
            },
            'purchase_analysis': {
                'vendors': vendors,
            },
        }

    def _process_next_ai_forecast_queue(self):
        """Process the oldest draft queue and refresh the aggregate result."""
        self.ensure_one()
        queue = self.env['forecasting.ai.queue'].sudo().search([
            ('card_id', '=', self.id),
            ('state', '=', 'draft'),
        ], order='id asc', limit=1)
        if not queue:
            return False

        try:
            response = self._request_openai_forecast_queue(queue)
            _logger.info('OpenAI forecast analysis usage: %s', response.get('usage'))
            result = self._extract_openai_output_text(response)
            if not result:
                result = json.dumps(response, indent=2)
            result = self._expand_compact_openai_analysis_result(result)
            queue.write({
                'state': 'done',
                'gpt_result_json': result,
                'error_message': False,
                'openai_response_id': response.get('id'),
                'processed_on': fields.Datetime.now(),
            })
            self._create_ai_product_forecast_records(queue, result)
            self._rebuild_ai_forecast_analysis_result_from_queues()
        except Exception as error:
            _logger.exception('Failed to process forecast queue batch.')
            queue.write({
                'state': 'failed',
                'error_message': str(error),
                'processed_on': fields.Datetime.now(),
            })
            self.write({
                'ai_forecast_analysis_error': str(error),
                'ai_forecast_analyzed_on': fields.Datetime.now(),
            })
        return queue

    def _request_openai_forecast_queue(self, queue):
        """Send one queue's JSON batch to OpenAI and return the raw response."""
        import requests

        api_key = self._get_ai_forecast_openai_api_key()
        if not api_key:
            raise ValueError('Please configure GPT key.')

        response = requests.post(
            '%s/responses' % OPENAI_API_BASE_URL,
            headers={
                'Authorization': 'Bearer %s' % api_key,
                'Content-Type': 'application/json',
            },
            json={
                'model': OPENAI_MODEL,
                'instructions': self._openai_analysis_instructions(),
                'input': [{
                    'role': 'user',
                    'content': [{
                        'type': 'input_text',
                        'text': self._openai_queue_analysis_prompt(queue),
                    }],
                }],
            },
            timeout=800,
        )
        self._raise_openai_for_status(response)
        return response.json()

    def _create_ai_product_forecast_records(self, queue, result):
        """Create product forecast records from one completed queue result."""
        forecast_model = self.env['ai.product.forecast.vts'].sudo()
        forecast_model.search([('queue_id', '=', queue.id)]).unlink()
        try:
            payload = json.loads(result or '{}')
        except Exception:
            return self.env['ai.product.forecast.vts']

        values_list = []
        for row in self._ai_forecast_result_rows(payload):
            forecast_quantity = row.get('forecast_quantity') or 0.0
            net_quantity = self._get_ai_forecast_product_net_quantity(row.get('product_sku'))
            shortage_quantity = max(math.ceil(forecast_quantity) - net_quantity, 0.0)
            values_list.append({
                'card_id': self.id,
                'queue_id': queue.id,
                'product_sku': row.get('product_sku'),
                'selected_vendor_name': row.get('selected_vendor_name'),
                'total_sold_quantity': row.get('total_sold_quantity') or 0.0,
                'average_daily_demand': row.get('average_daily_demand') or 0.0,
                'seasonality_factor': row.get('seasonality_factor') or 0.0,
                'base_forecast_quantity': row.get('base_forecast_quantity') or 0.0,
                'holiday_adjustment_factor': row.get('holiday_adjustment_factor') or 0.0,
                'adjusted_base_forecast_quantity': row.get('adjusted_base_forecast_quantity') or 0.0,
                'lead_time_days': row.get('lead_time_days') or 0.0,
                'lead_time_demand': row.get('lead_time_demand') or 0.0,
                'order_cycle_days': row.get('order_cycle_days') or 0.0,
                'order_cycle_demand': row.get('order_cycle_demand') or 0.0,
                'forecast_quantity': forecast_quantity,
                'net_quantity': net_quantity,
                'shortage_quantity': shortage_quantity,
                'forecast_confidence': row.get('forecast_confidence'),
                'forecast_calculation': row.get('forecast_calculation'),
                'holiday_season_context': row.get('holiday_season_context'),
                'holiday_adjustment_reason': row.get('holiday_adjustment_reason'),
                'forecast_reason': row.get('forecast_reason'),
            })
        return forecast_model.create(values_list) if values_list else forecast_model

    def _get_ai_forecast_product_net_quantity(self, product_sku):
        """Return current free quantity for the product matching a forecast SKU."""
        if not product_sku:
            return 0.0
        product = self.env['product.product'].sudo().search([
            ('default_code', '=', product_sku),
        ], limit=1)
        return product.free_qty if product else 0.0

    def _openai_queue_analysis_prompt(self, queue):
        """Build the JSON-batch prompt used for one forecast queue request."""
        company_information = self.ai_forecast_company_information or 'Not provided.'
        forecast_start_date = fields.Date.context_today(self).strftime('%Y-%m-%d')
        forecast_days = self.ai_forecast_days or 30
        history_days = self.ai_forecast_history_days or 365
        batch_payload = json.loads(queue.batch_json or '{}')
        sales_analysis = batch_payload.get('sales_analysis') or {}
        earliest_order_date = sales_analysis.get('earliest_order_date') or 'Not available'
        latest_order_date = sales_analysis.get('latest_order_date') or 'Not available'
        batch_json = json.dumps(batch_payload, separators=(',', ':'))

        return """
COMPANY INFORMATION:
%s

FORECAST START DATE:
%s

FORECAST DAYS:
%s

REQUESTED HISTORY DAYS:
%s

EARLIEST ORDER DATE:
%s

LATEST ORDER DATE:
%s

You will receive a compact JSON batch containing pre-computed sales and purchase analysis.
Use the provided data exactly as given. Do not recalculate values already present.

BATCH JSON:
%s

JSON STRUCTURE:
- sales_analysis.products contains up to 50 products for this batch.
- purchase_analysis.vendors contains only vendors that supplied at least one product in this batch.
- Each vendor.products list contains only products from this batch.

YOUR TASKS:

1. For each product in sales_analysis.products, calculate month-wise seasonality:
   - Build the product's monthly series across ALL months between earliest_order_date and latest_order_date inclusive.
   - Months with no sales count as 0.
   - Average monthly quantity = total_quantity_sold / number of months in that range.
   - seasonality_factor for a month = month quantity / average monthly quantity.
   - If average is 0, use 0 as the factor.
   - Round to 2 decimal places.

2. Create a FORECAST DAYS quantity forecast for each Product SKU:
   - sales_date_range_days = calendar days from earliest_order_date to latest_order_date inclusive. Use 1 if both dates are the same.
     Use 0 average_daily_demand if either date is missing.
   - average_daily_demand = total_quantity_sold / sales_date_range_days, rounded to 2 decimal places.
   - Forecast period = next FORECAST DAYS starting from FORECAST START DATE.
   - seasonality_factor: use the product's month_wise_seasonality_factor for the forecast period.
     If it spans multiple months, use a day-weighted average. Use 1.0 for any month without a factor.
   - base_forecast_quantity = average_daily_demand * forecast_days * seasonality_factor.
   - Use company information only as conservative business context for relevant holidays, festivals, or seasonal buying periods.
   - Vendor selection:
     For each vendor that supplied the product, sum average_lead_time_days + average_order_cycle_days, treating blank as 0.
     Choose the vendor with the lowest combined value.
     Tie-break: lowest average_lead_time_days, then most purchase rows for that product.
     No purchase data means selected_vendor_name null, lead_time_days 0, order_cycle_days 0.
   - lead_time_demand = average_daily_demand * lead_time_days.
   - order_cycle_demand = average_daily_demand * order_cycle_days.
   - adjusted_base_forecast_quantity = base_forecast_quantity * holiday_adjustment_factor.
   - forecast_quantity = adjusted_base_forecast_quantity + order_cycle_demand + lead_time_demand.
   - Round base_forecast_quantity, adjusted_base_forecast_quantity, holiday_adjustment_factor,
     lead_time_demand, order_cycle_demand, and forecast_quantity to 2 decimal places.
   - forecast_calculation format:
     "adjusted_base_forecast_quantity + order_cycle_demand + lead_time_demand = forecast_quantity"

Return this exact compact JSON shape:
{
  "fd": %s,
  "fm": "avg_daily_sales",
  "pf": [
    {
      "sku": "string",
      "vn": "string or null",
      "qty": number,
      "ad": number,
      "sf": number,
      "base": number,
      "hctx": "string",
      "haf": number,
      "hr": "string",
      "adj": number,
      "lt": number,
      "ltd": number,
      "cy": number,
      "cyd": number,
      "fq": number,
      "calc": "number + number + number = number",
      "conf": "high, medium, or low",
      "r": "string"
    }
  ]
}

OUTPUT KEY MAP:
fd=forecast_days; fm=forecast_method; pf=product_forecasts;
sku=product_sku; vn=selected_vendor_name; qty=total_sold_quantity;
ad=average_daily_demand; sf=seasonality_factor; base=base_forecast_quantity;
hctx=holiday_season_context; haf=holiday_adjustment_factor;
hr=holiday_adjustment_reason; adj=adjusted_base_forecast_quantity;
lt=lead_time_days; ltd=lead_time_demand; cy=order_cycle_days;
cyd=order_cycle_demand; fq=forecast_quantity; calc=forecast_calculation;
conf=forecast_confidence; r=forecast_reason.

Return only valid compact JSON. Do not wrap the JSON in markdown.
""".strip() % (
            company_information,
            forecast_start_date,
            forecast_days,
            history_days,
            earliest_order_date,
            latest_order_date,
            batch_json,
            forecast_days,
        )

    def _rebuild_ai_forecast_analysis_result_from_queues(self):
        """Aggregate completed queue outputs into the dashboard result JSON."""
        self.ensure_one()
        product_forecasts = []
        forecast_days = 30
        forecast_method = 'avg_daily_sales'
        response_id = False

        queues = self.env['forecasting.ai.queue'].sudo().search([
            ('card_id', '=', self.id),
            ('state', '=', 'done'),
        ], order='id asc')
        for queue in queues:
            try:
                payload = json.loads(queue.gpt_result_json or '{}')
            except Exception:
                # Keep the dashboard usable even if one historical queue output
                # was manually corrupted or returned non-JSON content.
                continue
            forecast_days = payload.get('forecast_days') or forecast_days
            forecast_method = payload.get('forecast_method') or forecast_method
            product_forecasts.extend(payload.get('product_forecasts') or [])
            response_id = queue.openai_response_id or response_id

        result = json.dumps({
            'forecast_days': forecast_days,
            'forecast_method': forecast_method,
            'product_forecasts': product_forecasts,
        }, separators=(',', ':'))
        self.write({
            'ai_forecast_analysis_result': result,
            'ai_forecast_analysis_error': False,
            'ai_forecast_analyzed_on': fields.Datetime.now(),
            'ai_forecast_openai_file_id': False,
            'ai_forecast_openai_response_id': response_id,
        })
        self._generate_ai_forecast_result_xlsx(result)
        return result

    def action_ai_forecast_get_dashboard_data(self):
        """Return all forecast dashboard data in one RPC-friendly payload."""
        self.ensure_one()
        raw_json = self.ai_forecast_precomputed_analysis or ''
        precomputed = {}
        raw_json_pretty = ''
        parse_error = False

        if raw_json:
            try:
                precomputed = json.loads(raw_json)
                raw_json_pretty = json.dumps(precomputed, indent=2, sort_keys=True)
            except Exception as error:
                parse_error = str(error)
                raw_json_pretty = raw_json

        sales_analysis = precomputed.get('sales_analysis', {})
        purchase_analysis = precomputed.get('purchase_analysis', {})
        sales_products = []
        total_quantity_sold = 0.0

        for product in sales_analysis.get('products', []):
            total_qty = product.get('total_quantity_sold') or 0.0
            total_quantity_sold += total_qty
            sales_products.append({
                'product_sku': product.get('product_sku') or '',
                'total_quantity_sold': total_qty,
                'month_wise_quantity_sold': self._ai_forecast_dict_to_lines(
                    product.get('month_wise_quantity_sold')
                ),
                'city_wise_quantity_sold': self._ai_forecast_dict_to_lines(
                    product.get('city_wise_quantity_sold')
                ),
                'month_wise_average_unit_price': self._ai_forecast_dict_to_lines(
                    product.get('month_wise_average_unit_price')
                ),
            })

        purchase_rows = []
        # Keep vendor data grouped for the dashboard. The Purchase tab shows one
        # row per vendor, while product lead times are opened in a detail modal.
        purchase_vendors = []
        vendors = purchase_analysis.get('vendors', [])
        for vendor in vendors:
            products = vendor.get('products') or []
            purchase_vendors.append({
                'vendor_name': vendor.get('vendor_name') or '',
                'average_order_cycle_days': vendor.get('average_order_cycle_days'),
                'products': [
                    {
                        'product_sku': product.get('product_sku') or '',
                        'average_lead_time_days': product.get('average_lead_time_days'),
                    }
                    for product in products
                ],
            })
            if products:
                for product in products:
                    purchase_rows.append({
                        'vendor_name': vendor.get('vendor_name') or '',
                        'average_order_cycle_days': vendor.get('average_order_cycle_days'),
                        'product_sku': product.get('product_sku') or '',
                        'average_lead_time_days': product.get('average_lead_time_days'),
                    })
            else:
                purchase_rows.append({
                    'vendor_name': vendor.get('vendor_name') or '',
                    'average_order_cycle_days': vendor.get('average_order_cycle_days'),
                    'product_sku': '',
                    'average_lead_time_days': False,
                })

        analysis_result = self.ai_forecast_analysis_result or ''
        analysis_result_pretty = analysis_result
        analysis_result_rows = self._ai_forecast_result_rows_from_records()
        if analysis_result:
            try:
                analysis_result_payload = json.loads(analysis_result)
                analysis_result_pretty = json.dumps(analysis_result_payload, indent=2, sort_keys=True)
            except Exception:
                analysis_result_pretty = analysis_result

        queue_stats = self._ai_forecast_queue_stats()
        return {
            'card_name': self.vraja_common_card_name,
            'generated_on': fields.Datetime.to_string(self.ai_forecast_file_generated_on) if self.ai_forecast_file_generated_on else False,
            'analyzed_on': fields.Datetime.to_string(self.ai_forecast_analyzed_on) if self.ai_forecast_analyzed_on else False,
            'has_xlsx': bool(self.ai_forecast_analysis_input_attachment_id),
            'has_precomputed_data': bool(precomputed),
            'parse_error': parse_error,
            'summary': {
                'earliest_order_date': sales_analysis.get('earliest_order_date'),
                'latest_order_date': sales_analysis.get('latest_order_date'),
                'product_count': len(sales_products),
                'vendor_count': len(vendors),
                'purchase_row_count': len(purchase_rows),
                'total_quantity_sold': round(total_quantity_sold, 2),
            },
            'sales_products': sales_products,
            'purchase_rows': purchase_rows,
            'purchase_vendors': purchase_vendors,
            'raw_json': raw_json_pretty,
            'analysis_result': analysis_result_pretty,
            'analysis_result_rows': analysis_result_rows,
            'analysis_error': self.ai_forecast_analysis_error or '',
            'company_information': self.ai_forecast_company_information or '',
            'forecast_configuration': self._ai_forecast_dashboard_configuration(),
            'forecast_configuration_selected_options': self._ai_forecast_dashboard_selected_options(),
            'queue_stats': queue_stats,
        }

    def action_ai_forecast_save_company_information(self, company_information):
        """Persist business context used by future queue prompts."""
        self.ensure_one()
        self.sudo().write({
            'ai_forecast_company_information': company_information or '',
        })
        return self._ai_forecast_notification(
            'Company Information',
            'Company information saved.',
            'success',
        )

    def action_ai_forecast_save_configuration(self, configuration):
        """Persist dashboard product scope and forecast-period configuration."""
        self.ensure_one()
        configuration = configuration or {}
        selection = configuration.get('selection') or 'category'
        if selection not in ('template', 'category', 'vendor'):
            selection = 'category'

        forecast_days = self._ai_forecast_positive_int(
            configuration.get('forecast_days'),
            default=30,
        )
        history_days = self._ai_forecast_positive_int(
            configuration.get('history_days'),
            default=365,
        )

        self.sudo().write({
            'ai_forecast_config_selection': selection,
            'ai_forecast_product_template_ids': [(6, 0, configuration.get('template_ids') or [])],
            'ai_forecast_product_category_ids': [(6, 0, configuration.get('category_ids') or [])],
            'ai_forecast_vendor_ids': [(6, 0, configuration.get('vendor_ids') or [])],
            'ai_forecast_days': forecast_days,
            'ai_forecast_history_days': history_days,
        })
        return self._ai_forecast_notification(
            'Forecast Configuration',
            'Forecast configuration saved.',
            'success',
        )

    @api.model
    def action_ai_forecast_search_configuration_options(self, selection, search_term=''):
        """Search selectable records for the dashboard forecast configuration picker."""
        selection = selection or 'category'
        search_term = search_term or ''
        limit = 20

        if selection == 'template':
            domain = [('name', 'ilike', search_term)] if search_term else []
            records = self.env['product.template'].sudo().search(domain, order='name', limit=limit)
            return [
                {'id': record.id, 'name': record.display_name}
                for record in records
            ]

        if selection == 'vendor':
            domain = [('supplier_rank', '>', 0)]
            if search_term:
                domain.append(('name', 'ilike', search_term))
            records = self.env['res.partner'].sudo().search(domain, order='name', limit=limit)
            return [
                {'id': record.id, 'name': record.display_name}
                for record in records
            ]

        domain = []
        if search_term:
            domain = [
                '|',
                ('name', 'ilike', search_term),
                ('complete_name', 'ilike', search_term),
            ]
        records = self.env['product.category'].sudo().search(domain, order='complete_name', limit=limit)
        return [
            {'id': record.id, 'name': record.complete_name or record.display_name}
            for record in records
        ]

    def _ai_forecast_positive_int(self, value, default):
        """Return a positive integer config value with a conservative fallback."""
        try:
            value = int(value)
        except (TypeError, ValueError):
            return default
        return value if value > 0 else default

    def _ai_forecast_dashboard_configuration(self):
        """Return saved forecast configuration for the dashboard."""
        self.ensure_one()
        return {
            'selection': self.ai_forecast_config_selection or 'category',
            'template_ids': self.ai_forecast_product_template_ids.ids,
            'category_ids': self.ai_forecast_product_category_ids.ids,
            'vendor_ids': self.ai_forecast_vendor_ids.ids,
            'forecast_days': self.ai_forecast_days or 30,
            'history_days': self.ai_forecast_history_days or 365,
        }

    def _ai_forecast_dashboard_selected_options(self):
        """Return selected records as tag data for the dashboard picker."""
        self.ensure_one()
        return {
            'templates': [
                {'id': template.id, 'name': template.display_name}
                for template in self.ai_forecast_product_template_ids
            ],
            'categories': [
                {'id': category.id, 'name': category.complete_name or category.display_name}
                for category in self.ai_forecast_product_category_ids
            ],
            'vendors': [
                {'id': vendor.id, 'name': vendor.display_name}
                for vendor in self.ai_forecast_vendor_ids
            ],
        }

    def action_ai_forecast_download_xlsx(self):
        """Return a download action for the analysis-input XLSX attachment."""
        self.ensure_one()
        attachment = self.ai_forecast_analysis_input_attachment_id
        if not attachment and self.ai_forecast_precomputed_analysis:
            attachment = self.sudo()._generate_ai_forecast_analysis_input_xlsx()
        if not attachment:
            return self._ai_forecast_notification(
                'Download',
                'No generated analysis Excel file is available.',
                'warning',
            )
        return {
            'type': 'ir.actions.act_url',
            'url': '/web/content/%s?download=true' % attachment.id,
            'target': 'self',
        }

    def action_ai_forecast_download_json(self):
        """Create and return a download action for the precomputed JSON."""
        self.ensure_one()
        if not self.ai_forecast_precomputed_analysis:
            return self._ai_forecast_notification(
                'Download',
                'No precomputed JSON data is available.',
                'warning',
            )

        filename = 'Forecast_Precomputed_%s.json' % fields.Date.context_today(self).strftime('%Y%m%d')
        try:
            payload = json.dumps(
                json.loads(self.ai_forecast_precomputed_analysis),
                indent=2,
                sort_keys=True,
            )
        except Exception:
            payload = self.ai_forecast_precomputed_analysis

        attachment = self.env['ir.attachment'].sudo().create({
            'name': filename,
            'type': 'binary',
            'datas': base64.b64encode(payload.encode('utf-8')),
            'mimetype': 'application/json',
            'res_model': self._name,
            'res_id': self.id,
        })
        return {
            'type': 'ir.actions.act_url',
            'url': '/web/content/%s?download=true' % attachment.id,
            'target': 'self',
        }

    def _ai_forecast_dict_to_lines(self, values):
        """Convert a sorted mapping into dashboard label/value rows."""
        if not values:
            return []
        return [
            {'label': key, 'value': value}
            for key, value in sorted(values.items())
        ]

    def _ai_forecast_queue_stats(self):
        """Return queue counts and a small failed-batch error preview."""
        queue_model = self.env['forecasting.ai.queue'].sudo()
        queues = queue_model.search([('card_id', '=', self.id)])
        failed_queues = queues.filtered(lambda queue: queue.state == 'failed')
        return {
            'total': len(queues),
            'draft': len(queues.filtered(lambda queue: queue.state == 'draft')),
            'done': len(queues.filtered(lambda queue: queue.state == 'done')),
            'failed': len(failed_queues),
            'failed_messages': [
                {
                    'name': queue.name,
                    'error': queue.error_message or '',
                }
                for queue in failed_queues[:5]
            ],
        }

    def _ai_forecast_result_rows(self, analysis_result):
        """Normalize forecast result JSON into rows consumed by the dashboard."""
        return [
            {
                'product_sku': product.get('product_sku') or '',
                'selected_vendor_name': product.get('selected_vendor_name') or '',
                'total_sold_quantity': product.get('total_sold_quantity'),
                'average_daily_demand': product.get('average_daily_demand'),
                'seasonality_factor': product.get('seasonality_factor'),
                'base_forecast_quantity': product.get('base_forecast_quantity'),
                'holiday_adjustment_factor': product.get('holiday_adjustment_factor'),
                'adjusted_base_forecast_quantity': product.get('adjusted_base_forecast_quantity'),
                'lead_time_days': product.get('lead_time_days'),
                'lead_time_demand': product.get('lead_time_demand'),
                'order_cycle_days': product.get('order_cycle_days'),
                'order_cycle_demand': product.get('order_cycle_demand'),
                'forecast_quantity': product.get('forecast_quantity'),
                'forecast_confidence': product.get('forecast_confidence') or '',
                'forecast_calculation': product.get('forecast_calculation') or '',
                'holiday_season_context': product.get('holiday_season_context') or '',
                'holiday_adjustment_reason': product.get('holiday_adjustment_reason') or '',
                'forecast_reason': product.get('forecast_reason') or '',
            }
            for product in analysis_result.get('product_forecasts', [])
        ]

    def _ai_forecast_result_rows_from_records(self):
        """Return dashboard forecast rows from persisted forecast records."""
        self.ensure_one()
        forecasts = self.env['ai.product.forecast.vts'].sudo().search([
            ('card_id', '=', self.id),
        ], order='id asc')
        return [
            {
                'product_sku': forecast.product_sku or '',
                'selected_vendor_name': forecast.selected_vendor_name or '',
                'total_sold_quantity': forecast.total_sold_quantity,
                'average_daily_demand': forecast.average_daily_demand,
                'seasonality_factor': forecast.seasonality_factor,
                'base_forecast_quantity': forecast.base_forecast_quantity,
                'holiday_adjustment_factor': forecast.holiday_adjustment_factor,
                'adjusted_base_forecast_quantity': forecast.adjusted_base_forecast_quantity,
                'lead_time_days': forecast.lead_time_days,
                'lead_time_demand': forecast.lead_time_demand,
                'order_cycle_days': forecast.order_cycle_days,
                'order_cycle_demand': forecast.order_cycle_demand,
                'forecast_quantity': forecast.forecast_quantity,
                'net_quantity': forecast.net_quantity,
                'shortage_quantity': forecast.shortage_quantity,
                'forecast_confidence': forecast.forecast_confidence or '',
                'forecast_calculation': forecast.forecast_calculation or '',
                'holiday_season_context': forecast.holiday_season_context or '',
                'holiday_adjustment_reason': forecast.holiday_adjustment_reason or '',
                'forecast_reason': forecast.forecast_reason or '',
            }
            for forecast in forecasts
        ]

    def _generate_ai_forecast_result_xlsx(self, analysis_result):
        """Generate or update the downloadable XLSX built from forecast results."""
        self.ensure_one()
        rows = self._ai_forecast_result_rows_from_records()
        if not rows:
            return False

        from openpyxl import Workbook
        from openpyxl.styles import Font
        from openpyxl.utils import get_column_letter

        headers = [
            'product_sku',
            'selected_vendor_name',
            'total_sold_quantity',
            'average_daily_demand',
            'seasonality_factor',
            'base_forecast_quantity',
            'holiday_adjustment_factor',
            'adjusted_base_forecast_quantity',
            'lead_time_days',
            'lead_time_demand',
            'order_cycle_days',
            'order_cycle_demand',
            'forecast_quantity',
            'net_quantity',
            'shortage_quantity',
            'forecast_confidence',
            'forecast_calculation',
            'holiday_season_context',
            'holiday_adjustment_reason',
            'forecast_reason',
        ]
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = 'Forecast Result'
        self._write_analysis_headers(sheet, headers, Font)
        for row in rows:
            sheet.append([row.get(header, '') for header in headers])
        self._fit_analysis_columns(sheet, headers, get_column_letter)

        output = io.BytesIO()
        workbook.save(output)
        output.seek(0)

        filename = self._get_forecast_result_filename()
        attachment_values = {
            'name': filename,
            'type': 'binary',
            'datas': base64.b64encode(output.read()),
            'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            'res_model': self._name,
            'res_id': self.id,
        }
        if self.ai_forecast_result_attachment_id:
            self.ai_forecast_result_attachment_id.write(attachment_values)
            attachment = self.ai_forecast_result_attachment_id
        else:
            attachment = self.env['ir.attachment'].sudo().create(attachment_values)

        self.write({
            'ai_forecast_result_attachment_id': attachment.id,
            'ai_forecast_result_file_generated_on': fields.Datetime.now(),
        })
        return attachment

    @api.model
    def _get_forecast_result_filename(self):
        """Return the forecast result XLSX filename for today."""
        return 'Forecast_Result_%s.xlsx' % fields.Date.context_today(self).strftime('%Y%m%d')

    def _ai_forecast_notification(self, title, message, notification_type='info'):
        """Build a standard Odoo client notification action."""
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': title,
                'message': message,
                'type': notification_type,
                'sticky': False,
            },
        }

    def _get_ai_forecast_openai_api_key(self):
        """Resolve the OpenAI API key from the card config or fallback config."""
        self.ensure_one()
        if self.vraja_ai_configration_id.openai_api_key:
            return self.vraja_ai_configration_id.openai_api_key
        config = self.env['vraja.ai.config'].sudo().search([('openai_api_key', '!=', False)], limit=1)
        return config.openai_api_key if config else False

    def _raise_openai_for_status(self, response):
        """Raise a readable exception for failed OpenAI HTTP responses."""
        if response.status_code < 400:
            return
        try:
            error_payload = response.json()
            error_message = error_payload.get('error', {}).get('message') or response.text
        except ValueError:
            error_message = response.text
        raise ValueError('OpenAI API error %s: %s' % (response.status_code, error_message))

    def _extract_openai_output_text(self, response):
        """Extract output text from supported OpenAI Responses API shapes."""
        if response.get('output_text'):
            return response['output_text']

        output_parts = []
        for item in response.get('output', []):
            if item.get('type') != 'message':
                continue
            for content in item.get('content', []):
                if content.get('type') == 'output_text' and content.get('text'):
                    output_parts.append(content['text'])
        return '\n'.join(output_parts)

    def _openai_analysis_instructions(self):
        """Return the shared system instructions for forecast analysis calls."""
        return """
You are a data analyst. You will receive pre-computed sales and purchase analysis data.
Use the provided data exactly as given - do not recalculate values already present.
Your job is ONLY to calculate seasonality factors and product forecasts.
Return only valid compact JSON using the requested short keys. Do not wrap the JSON in markdown.
""".strip()

    def _compact_ai_forecast_payload(self, precomputed):
        """Convert full precomputed analysis into compact internal key format."""
        sales = precomputed.get('sales_analysis') or {}
        purchase = precomputed.get('purchase_analysis') or {}
        return {
            's': {
                'e': sales.get('earliest_order_date'),
                'l': sales.get('latest_order_date'),
                'ps': [
                    {
                        'sku': product.get('product_sku'),
                        'qty': product.get('total_quantity_sold'),
                        'mq': product.get('month_wise_quantity_sold') or {},
                        'cq': product.get('city_wise_quantity_sold') or {},
                        'ap': product.get('month_wise_average_unit_price') or {},
                    }
                    for product in sales.get('products', [])
                ],
            },
            'p': {
                'vs': [
                    {
                        'vn': vendor.get('vendor_name'),
                        'cy': vendor.get('average_order_cycle_days'),
                        'ps': [
                            {
                                'sku': product.get('product_sku'),
                                'lt': product.get('average_lead_time_days'),
                            }
                            for product in (vendor.get('products') or [])
                        ],
                    }
                    for vendor in purchase.get('vendors', [])
                ],
            },
        }

    def _compact_ai_forecast_payload_json(self):
        """Return compact precomputed analysis JSON for diagnostics or reuse."""
        precomputed = json.loads(self.ai_forecast_precomputed_analysis or '{}')
        compact_payload = self._compact_ai_forecast_payload(precomputed)
        return json.dumps(compact_payload, separators=(',', ':'))

    def _expand_compact_openai_analysis_result(self, result):
        """Expand compact GPT result keys into dashboard-friendly field names."""
        try:
            payload = json.loads(result)
        except Exception:
            return result

        if not isinstance(payload, dict) or 'pf' not in payload:
            return result

        expanded = {
            'forecast_days': payload.get('fd'),
            'forecast_method': payload.get('fm'),
            'product_forecasts': [],
        }
        for product in payload.get('pf') or []:
            expanded['product_forecasts'].append({
                'product_sku': product.get('sku'),
                'selected_vendor_name': product.get('vn'),
                'total_sold_quantity': product.get('qty'),
                'average_daily_demand': product.get('ad'),
                'seasonality_factor': product.get('sf'),
                'base_forecast_quantity': product.get('base'),
                'holiday_season_context': product.get('hctx'),
                'holiday_adjustment_factor': product.get('haf'),
                'holiday_adjustment_reason': product.get('hr'),
                'adjusted_base_forecast_quantity': product.get('adj'),
                'lead_time_days': product.get('lt'),
                'lead_time_demand': product.get('ltd'),
                'order_cycle_days': product.get('cy'),
                'order_cycle_demand': product.get('cyd'),
                'forecast_quantity': product.get('fq'),
                'forecast_calculation': product.get('calc'),
                'forecast_confidence': product.get('conf'),
                'forecast_reason': product.get('r'),
            })
        return json.dumps(expanded, separators=(',', ':'))

    @api.model
    def _get_export_filename(self):
        """Return the source order export XLSX filename for today."""
        return 'Order_Export_%s.xlsx' % fields.Date.context_today(self).strftime('%Y%m%d')

    @api.model
    def _get_or_create_export_record(self):
        """Find or create the Forecasting with AI dashboard card."""
        export_record = self.search([('vraja_common_card_name', '=', 'Forecasting with AI')], limit=1)
        if not export_record:
            export_record = self.create({
                'vraja_common_card_name': 'Forecasting with AI',
                'vraja_common_card_description': 'Generate the Forecasting for the Products with AI.',
                'vraja_common_card_active': True,
                'vraja_common_store': 'ai_forecast',
            })
        return export_record

    @api.model
    def _get_or_create_workbook(self, export_record):
        """Load the existing order export workbook or create a new workbook."""
        from openpyxl import Workbook, load_workbook

        if export_record.ai_forecast_attachment_id and export_record.ai_forecast_attachment_id.datas:
            file_data = base64.b64decode(export_record.ai_forecast_attachment_id.datas)
            return load_workbook(io.BytesIO(file_data))

        workbook = Workbook()
        default_sheet = workbook.active
        workbook.remove(default_sheet)
        return workbook

    def _get_or_create_sheet(self, workbook, sheet_name, headers, datetime_cols=None):
        """Return a workbook sheet, creating it with headers when needed."""
        if sheet_name in workbook.sheetnames:
            sheet = workbook[sheet_name]
            if sheet.max_row == 1 and all(cell.value is None for cell in sheet[1]):
                self._write_headers(sheet, headers)
        else:
            sheet = workbook.create_sheet(sheet_name)
            self._write_headers(sheet, headers)

        self._fit_columns(sheet, headers, datetime_cols=datetime_cols)
        return sheet

    @api.model
    def _get_sales_orders_to_append(self, create_mode=False):
        """Return confirmed sale orders that should be appended to the export."""
        domain = [('state', '=', 'sale')]
        if not create_mode:
            domain.append(('ai_forecast_order_export_xlsx_exported', '=', False))
        return self.env['sale.order'].search(domain, order='date_order, name')

    @api.model
    def _get_purchase_orders_to_append(self, create_mode=False):
        """Return confirmed purchase orders that should be appended to the export."""
        domain = [('state', '=', 'purchase')]
        if not create_mode:
            domain.append(('ai_forecast_order_export_xlsx_exported', '=', False))
        return self.env['purchase.order'].search(domain, order='date_order, name')

    def _append_sales_orders(self, sheet, orders):
        """Append sale order line rows into the source export worksheet."""
        for order in orders:
            customer = order.partner_id
            delivery = order.partner_shipping_id
            invoice = order.partner_invoice_id
            for line in order.order_line.filtered(lambda sale_line: not sale_line.display_type):
                self._append_row(
                    sheet,
                    [
                        order.name,
                        order.date_order,
                        customer.name,
                        self._street(customer),
                        customer.city,
                        customer.state_id.name,
                        customer.country_id.name,
                        customer.zip,
                        delivery.name,
                        self._street(delivery),
                        delivery.city,
                        delivery.state_id.name,
                        delivery.country_id.name,
                        delivery.zip,
                        invoice.name,
                        self._street(invoice),
                        invoice.city,
                        invoice.state_id.name,
                        invoice.country_id.name,
                        invoice.zip,
                        line.product_id.default_code,
                        line.product_id.description,
                        line.product_id.categ_id.name,
                        line.price_unit,
                        line.product_uom_qty,
                        line.discount,
                        line.price_subtotal,
                        order.amount_total,
                    ],
                    currency_cols={24, 27, 28},
                    quantity_cols={25},
                )

    def _append_purchase_orders(self, sheet, orders):
        """Append purchase order line rows into the source export worksheet."""
        for order in orders:
            vendor = order.partner_id
            for line in order.order_line.filtered(lambda purchase_line: not purchase_line.display_type):
                self._append_row(
                    sheet,
                    [
                        order.name,
                        order.date_order,
                        vendor.name,
                        self._street(vendor),
                        vendor.city,
                        vendor.state_id.name,
                        vendor.country_id.name,
                        vendor.zip,
                        line.product_id.default_code,
                        line.product_qty,
                        line.price_unit,
                        line.date_planned,
                        self._get_done_date(line),
                        line.price_subtotal,
                    ],
                    currency_cols={11, 14},
                    quantity_cols={10},
                )

    def _mark_exported(self, sales_orders, purchase_orders, exported_on):
        """Mark source sale and purchase orders as exported for incremental sync."""
        if sales_orders:
            sales_orders.write({
                'ai_forecast_order_export_xlsx_exported': True,
                'ai_forecast_order_export_xlsx_exported_on': exported_on,
            })
        if purchase_orders:
            purchase_orders.write({
                'ai_forecast_order_export_xlsx_exported': True,
                'ai_forecast_order_export_xlsx_exported_on': exported_on,
            })

    def _sales_headers(self):
        """Return column headers for the source sales order worksheet."""
        return [
            'Order Name', 'Order Date',
            'Customer Name', 'Customer Street', 'Customer City', 'Customer State', 'Customer Country', 'Customer Zip',
            'Delivery Name', 'Delivery Street', 'Delivery City', 'Delivery State', 'Delivery Country', 'Delivery Zip',
            'Invoice Name', 'Invoice Street', 'Invoice City', 'Invoice State', 'Invoice Country', 'Invoice Zip',
            'Product SKU', 'Product Description', 'Product Category', 'Unit Price', 'Quantity', 'Product Discount(%)', 'Line Subtotal', 'Sale Order Total Amount',
        ]

    def _purchase_headers(self):
        """Return column headers for the source purchase order worksheet."""
        return [
            'Order Name', 'Order Date', 'Vendor Name', 'Vendor Street', 'Vendor City', 'Vendor State', 'Vendor Country', 'Vendor Zip',
            'Product SKU', 'Quantity', 'Unit Price', 'Line Expected Arrival', 'Done Date', 'Line Subtotal',
        ]

    def _get_done_date(self, purchase_line):
        """Return the latest completed incoming stock move date for a PO line."""
        moves = purchase_line.move_ids.filtered(
            lambda move: move.state == 'done'
            and move.picking_id
            and move.picking_id.picking_type_id.code == 'incoming'
        )
        dates = [move.date for move in moves if move.date]
        return max(dates) if dates else False

    def _write_headers(self, sheet, headers):
        """Write bold headers and freeze the first row for an export sheet."""
        from openpyxl.styles import Font

        sheet.append(headers)
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        sheet.freeze_panes = 'A2'

    def _append_row(self, sheet, values, currency_cols, quantity_cols):
        """Append a formatted row to an XLSX worksheet."""
        row_values = [self._xlsx_value(value) for value in values]
        sheet.append(row_values)
        row_number = sheet.max_row
        for col in currency_cols:
            sheet.cell(row=row_number, column=col).number_format = '#,##0.00'
        for col in quantity_cols:
            sheet.cell(row=row_number, column=col).number_format = '#,##0.00'
        for cell in sheet[row_number]:
            if isinstance(cell.value, datetime):
                cell.number_format = 'yyyy-mm-dd hh:mm'
            elif isinstance(cell.value, date):
                cell.number_format = 'yyyy-mm-dd'

    def _xlsx_value(self, value):
        """Convert Odoo/Python values into XLSX-safe cell values."""
        if isinstance(value, datetime):
            return fields.Datetime.context_timestamp(self, value).replace(tzinfo=None)
        if value is False or value is None:
            return ''
        return value

    def _street(self, partner):
        """Return a newline-joined street address for a partner."""
        return '\n'.join(part for part in [partner.street, partner.street2] if part)

    def _fit_columns(self, sheet, headers, datetime_cols=None):
        """Set simple fixed widths for source export worksheet columns."""
        from openpyxl.utils import get_column_letter

        datetime_cols = datetime_cols or set()
        for col, header in enumerate(headers, start=1):
            width = 20 if col in datetime_cols else min(max(len(header) + 2, 12), 28)
            sheet.column_dimensions[get_column_letter(col)].width = width
