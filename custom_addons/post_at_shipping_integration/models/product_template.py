from odoo import fields, models


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    post_at_limited_quantity = fields.Boolean(string="Post-AT Dangerous Goods (LQ)",
                                              help="Enable it if the product is dangerous goods packed in limited quantity (LQ).\n"
                                                   "Post-AT shipments with this product are sent with service 074.\n"
                                                   "Other dangerous goods are not supported by the API. "
                                                   "You must add the LQ marking on the parcel yourself.")
