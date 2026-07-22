# -*- coding: utf-8 -*-
import logging
from odoo import models

logger = logging.getLogger(__name__)


class StockQuant(models.Model):
    _inherit = "stock.quant"

    def apply_woocommerce_stock_inventory(self, product_stock_data, location_id, auto_apply=False, name=""):
        """
        Create or update stock quants based on WooCommerce stock data.

        :param product_stock_data: dict {product_id: quantity}
        :param location_id: stock.location record
        :param auto_apply: bool – apply inventory automatically
        :param name: str – inventory adjustment name
        :return: stock.quant recordset
        """
        Quant = self.env['stock.quant']
        quant_vals = []

        if not product_stock_data or not location_id:
            return Quant

        for product_id, qty in product_stock_data.items():
            quant_vals.append(self.prepare_inventory_quant_vals(location_id, product_id, qty))

        logger.info("Applying WooCommerce stock update for %s products", len(quant_vals))

        quants = Quant.with_context(inventory_mode=True).create(quant_vals)

        if auto_apply and quants:
            quants.filtered(
                lambda q: q.product_id.tracking not in ('lot', 'serial')
                          and q.product_id.type not in ('service', 'combo')
            ).with_context(
                inventory_name=name or "WooCommerce Stock Sync"
            ).action_apply_inventory()

        return quants

    def prepare_inventory_quant_vals(self, location_id, product_id, product_qty):
        """
        Prepare values for stock.quant inventory adjustment.
        :param location_id: stock.location record
        :param product_id: product.product ID
        :param product_qty: float
        :return: dict
        """

        return {
            'location_id': location_id.id,
            'product_id': product_id,
            'inventory_quantity': product_qty,
        }
