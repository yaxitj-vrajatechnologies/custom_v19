from odoo import fields, models


class PurchaseOrder(models.Model):
    _inherit = 'purchase.order'

    ai_forecast_order_export_xlsx_exported = fields.Boolean(
        string='Exported in Order XLSX',
        copy=False,
        readonly=True
    )
    ai_forecast_order_export_xlsx_exported_on = fields.Datetime(
        string='Order XLSX Exported On',
        copy=False,
        readonly=True
    )
