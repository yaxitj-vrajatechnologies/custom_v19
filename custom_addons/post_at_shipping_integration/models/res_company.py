from odoo import models, fields, api


class ResCompany(models.Model):
    _inherit = 'res.company'

    use_post_at_shipping_provider = fields.Boolean(string="Use Post-At Shipping Provider",
                                                   help="True when we need to use Post-At shipping provider",
                                                   default=False, copy=False)
    post_at_api_url = fields.Char(string='Post-At API URL',
                                  default="https://abn-plc.post.at/DataService/Post.Webservice/ShippingService.svc/secure",
                                  help="Get URL details from Post-AT")
    post_at_client_id = fields.Char(string='Post-At CLIENT ID', help="You can get client id after log in at POST-AT")
    post_at_org_unit_id = fields.Char(string='Post-At ORGUNIT ID',
                                      help="You can get org unit id after log in at POST-AT")
    post_at_org_unit_guid = fields.Char(string="Post.at ORG UNIT GUID",
                                        help="You can get org unit guid after log in at POST-AT")
