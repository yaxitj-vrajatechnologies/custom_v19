from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    use_econt_shipping_provider = fields.Boolean(
        string="Is Use Econt Shipping Provider?", copy=False,
        help="Enable it to use the Econt Express shipping provider for this company.")
    econt_username = fields.Char(
        string="Econt Username", help="Username of your e-Econt account (the public demo username on the test system).")
    econt_password = fields.Char(
        string="Econt Password", groups="base.group_system",
        help="Password of your e-Econt account (the public demo password on the test system).")
    econt_api_url = fields.Char(
        string="Econt API URL", default="https://demo.econt.com/ee/services",
        help="Test: https://demo.econt.com/ee/services\n"
             "Production: https://ee.econt.com/services\n"
             "Warning: on production every shipment and courier request is real and is charged to your account.")
    econt_client_number = fields.Char(
        string="Econt Client Number",
        help="Optional. Your client number at Econt, sent with the sender data (senderClient.clientNumber).")
