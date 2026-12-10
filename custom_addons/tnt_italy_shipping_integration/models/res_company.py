from odoo import models, fields


class ResCompany(models.Model):
    _inherit = 'res.company'

    use_tnt_shipping_provider = fields.Boolean(string="Is Use TNT Shipping Provider?",
                                               help="True when we need to use TNT shipping provider",
                                               default=False, copy=False)
    tnt_customer = fields.Char(string='TNT Customer', help="Get Customer Related details from TNT")
    tnt_user = fields.Char(string='TNT User', help="Enter Your user.")
    tnt_password = fields.Char(string='TNT Password', help="Enter TNT Password")
    tnt_api_url = fields.Char(string='TNT API URL', help="Enter Api Url",
                              default="https://www.mytnt.it/ResiService/services/ResiServiceImpl")

    tnt_sender_acc_id = fields.Char(string="TNT senderAccId",
                                    help="TNT customer account code (numbers only), supplied by TNT. TNT rules: "
                                         "domestic = 8 digits (11 with the FM reference); international = add 8 "
                                         "in front of the code. Also used as AccountNo for Get TNT Prices.")
    tnt_lang_id = fields.Selection(
                                selection=[
                                    ('IT', 'Italian'),
                                    ('EN', 'English'),
                                ],
                                string='Language',
                                default='IT',
                                required=True,
                                help="Select the language for TNT shipping labels.",
    )
    tnt_xml_services_url = fields.Char(string="TNT XML Services URL",
                                       default="https://www.mytnt.it/XMLServices",
                                       help="TNT Italy XML Services address used for the price check (Get TNT "
                                            "Prices on the delivery method) and the address check. Production: "
                                            "https://www.mytnt.it/XMLServices. The server IP must be enabled by TNT.")
    tnt_tracking_url = fields.Char(string="TNT Tracking URL",
                                   help="Please Enter TNT Tracking URL")
