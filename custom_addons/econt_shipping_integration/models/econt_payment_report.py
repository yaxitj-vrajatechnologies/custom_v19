from odoo import fields, models


class EcontPaymentReport(models.TransientModel):
    _name = 'econt.payment.report'
    _description = "Econt COD Payment Report"

    number = fields.Char(string="Number", help="Number returned by Econt for this payment (num).")
    payment_type = fields.Char(string="Type", help="Type returned by Econt (type).")
    pay_type = fields.Char(string="Pay Type", help="Payment type returned by Econt (payType).")
    pay_date = fields.Char(string="Pay Date", help="Payment date returned by Econt (payDate).")
    amount = fields.Float(string="Amount", help="Amount returned by Econt (amount).")
    currency = fields.Char(string="Currency", help="Currency returned by Econt (currency).")
    created_time = fields.Char(string="Created On", help="Creation date returned by Econt (createdTime).")
    wizard_id = fields.Many2one("econt.payment.report.wizard", string="Report Request", ondelete='cascade')
