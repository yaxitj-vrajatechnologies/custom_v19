from dateutil.relativedelta import relativedelta

from odoo import _, fields, models
from odoo.exceptions import ValidationError


class EcontPaymentReportWizard(models.TransientModel):
    _name = 'econt.payment.report.wizard'
    _description = "Econt COD Payment Report Wizard"

    carrier_id = fields.Many2one(
        'delivery.carrier', string="Delivery Method", required=True, domain="[('delivery_type', '=', 'econt')]",
        default=lambda self: self.env['delivery.carrier'].search(
            [('delivery_type', '=', 'econt'), ('company_id', 'in', self.env.companies.ids)], limit=1),
        help="The report is requested with the Econt account of the company of this delivery method.")
    date_from = fields.Date(
        string="From", required=True, default=lambda self: fields.Date.context_today(self) - relativedelta(days=7),
        help="First day of the report.")
    date_to = fields.Date(
        string="To", required=True, default=fields.Date.context_today, help="Last day of the report.")

    def get_payment_report(self):
        """ COD payment report of the selected period (PaymentReport) """
        self.ensure_one()
        if self.date_from > self.date_to:
            raise ValidationError(_("The 'From' date must be before the 'To' date."))
        response_status, response_data = self.carrier_id.econt_call_api(
            'PaymentReport/PaymentReportService.PaymentReport.json',
            {'dateFrom': fields.Date.to_string(self.date_from), 'dateTo': fields.Date.to_string(self.date_to)})
        if not response_status:
            raise ValidationError(response_data)
        if isinstance(response_data, dict):
            # the rows can be returned directly or inside one key
            response_data = next((rows for rows in response_data.values() if isinstance(rows, list)), [])
        if not response_data:
            raise ValidationError(_("Econt returned no payment for this period. Try a longer period."))
        event = self.env['econt.tracking.event']
        self.env['econt.payment.report'].create([{
            'number': row.get('num'),
            'payment_type': row.get('type'),
            'pay_type': row.get('payType'),
            'pay_date': event.econt_format_date(row.get('payDate'), "%Y-%m-%d"),
            'amount': row.get('amount'),
            'currency': row.get('currency'),
            'created_time': event.econt_format_date(row.get('createdTime')),
            'wizard_id': self.id,
        } for row in response_data])
        return {
            'name': _("Econt COD Payment Report: %(date_from)s - %(date_to)s",
                      date_from=self.date_from, date_to=self.date_to),
            'type': 'ir.actions.act_window',
            'res_model': 'econt.payment.report',
            'view_mode': 'list',
            'domain': [('wizard_id', '=', self.id)],
        }