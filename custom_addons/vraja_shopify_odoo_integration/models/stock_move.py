"""Odoo model: stock.move. All connector implementations are maintained here."""
from odoo import models

class StockMove(models.Model):
    _inherit = "stock.move"

    def _get_new_picking_values(self):
        """
        We need this method to set Shopify Instance in Stock Picking
        """
        res = super(StockMove, self)._get_new_picking_values()
        order_id = self.sale_line_id.order_id
        if order_id.shopify_order_reference_id:
            res.update({'instance_id': order_id.instance_id.id, 'is_shopify_delivery_order': True})
        return res
