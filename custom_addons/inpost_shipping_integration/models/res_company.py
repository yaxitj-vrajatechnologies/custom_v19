from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    use_inpost_shipping_provider = fields.Boolean(
        string="Use InPost Shipping Provider?", default=False, copy=False,
        help="Enable this to use the InPost (ShipX API) shipping integration for this company.")
    inpost_api_token = fields.Char(
        string="InPost API Token", copy=False,
        help="API token (Bearer token) created in InPost Parcel Manager > My Account > API. "
             "Use the token of the sandbox Parcel Manager for the test environment and the token of the "
             "production Parcel Manager for the production environment.")
    inpost_organization_id = fields.Char(
        string="InPost Organization ID", copy=False,
        help="ID of your organization, shown in InPost Parcel Manager > My Account > API. "
             "All shipments, labels and pickups are created for this organization.")
