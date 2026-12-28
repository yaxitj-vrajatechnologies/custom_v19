# -*- coding: utf-8 -*-
from odoo import models, fields


class DhlFreightSwedenServicePoint(models.Model):
    _name = "dhl.freight.sweden.service.point"
    _description = "DHL Freight Sweden Service Point"
    _order = "distance"

    sale_order_id = fields.Many2one("sale.order", string="Sales Order", ondelete="cascade")
    code = fields.Char(string="Service Point ID", help="ID returned by the DHL ServicePointLocator API.")
    name = fields.Char(string="Name")
    street = fields.Char(string="Street")
    zip = fields.Char(string="Postal Code")
    city = fields.Char(string="City")
    country_code = fields.Char(string="Country")
    location_type = fields.Char(string="Type", help="servicepoint, locker, postoffice...")
    distance = fields.Float(string="Distance")
    distance_unit = fields.Char(string="Unit")
    service_types = fields.Char(string="Services")
    cod_available = fields.Boolean(string="COD", help="This service point can handle Cash on Delivery.")

    def _dhl_freight_sweden_get_pickup_location_data(self):
        """Single format for sale.order.pickup_location_data (website and backend)."""
        self.ensure_one()
        return {
            'id': self.code,
            'name': self.name,
            'street': self.street,
            'city': self.city,
            'zip_code': self.zip,
            'country_code': self.country_code,
            'additional_data': {
                'location_type': self.location_type,
                'distance': self.distance,
                'distance_unit': self.distance_unit,
                'service_types': self.service_types,
                'cod_available': self.cod_available,
            },
        }

    def action_dhl_freight_sweden_select_service_point(self):
        """Button: use this service point as delivery point of the sales order."""
        self.ensure_one()
        self.sale_order_id.pickup_location_data = self._dhl_freight_sweden_get_pickup_location_data()
        self.sale_order_id.dhl_freight_sweden_service_point_id = self
