# -*- coding: utf-8 -*-
from odoo import _, http
from odoo.http import request
from odoo.fields import Command
from odoo.addons.payment import utils as payment_utils
from odoo.addons.payment.controllers import portal as payment_portal


class PaymentPortal(payment_portal.PaymentPortal):

    @http.route('/my/multi_invoice_payment/<invoices>', type='http', auth="user", csrf=False, website=True)
    def multi_invoice_payment(self, invoices, **kw):
        account_move_obj = request.env['account.move'].sudo()
        invoices = [int(inv) for inv in invoices.split(",")]
        invoice_ids = account_move_obj.browse(invoices)
        values = {}
        # The payment is made on behalf of the logged-in user's partner so that payment tokens are
        # never linked to the public user.
        partner_sudo = request.env.user.partner_id
        invoice_company = request.env.company
        # Use the currency of the invoices (not the partner's currency, which is the company
        # currency in Odoo 19) so that payment providers/methods are matched on the right currency.
        currency_id = invoice_ids[:1].currency_id
        amount = sum(invoice_ids.mapped('amount_residual'))
        availability_report = {}
        # Select all the payment methods and tokens that match the payment context.
        providers_sudo = request.env['payment.provider'].sudo().with_context(
            is_multi_payment=True
        )._get_compatible_providers(
            invoice_company.id,
            partner_sudo.id,
            amount,
            currency_id=currency_id.id,
            report=availability_report,
        )  # In sudo mode to read the fields of providers and partner (if logged out).
        payment_methods_sudo = request.env['payment.method'].sudo()._get_compatible_payment_methods(
            providers_sudo.ids,
            partner_sudo.id,
            currency_id=currency_id.id,
            report=availability_report,
        )  # In sudo mode to read the fields of providers.
        tokens_sudo = request.env['payment.token'].sudo()._get_available_tokens(
            providers_sudo.ids, partner_sudo.id
        )  # In sudo mode to read the partner's tokens (if logged out) and provider fields.

        # Make sure that the partner's company matches the invoice's company.
        company_mismatch = not PaymentPortal._can_partner_pay_in_company(
            partner_sudo, invoice_company
        )

        portal_page_values = {
            'res_company': invoice_company,
            'company_mismatch': company_mismatch,
            'expected_company': invoice_company,
        }
        payment_form_values = {
            'show_tokenize_input_mapping': PaymentPortal._compute_show_tokenize_input_mapping(
                providers_sudo
            ),
        }
        inv_ref = ", ".join(invoice.name for invoice in invoice_ids)
        # The access token must be generated with the SAME amount that the payment form posts to
        # `/payment/transaction` (the amount to pay), otherwise the token check raises Forbidden.
        access_token = payment_utils.generate_access_token(partner_sudo.id, amount, currency_id.id)
        payment_context = {
            'reference_prefix': inv_ref,
            'amount': amount,
            'currency': currency_id,
            'partner_id': partner_sudo.id,
            'providers_sudo': providers_sudo,
            'payment_methods_sudo': payment_methods_sudo,
            'tokens_sudo': tokens_sudo,
            'availability_report': availability_report,
            'transaction_route': '/payment/transaction',
            'landing_route': '/payment/confirmation',
            'access_token': access_token,
            'invoice_ids': inv_ref,
            'total_amount': amount
        }
        values.update(
            **portal_page_values,
            **payment_form_values,
            **payment_context,
            **self._get_extra_payment_form_values(**kw),
        )
        return http.request.render('multi_invoice_payment.multi_invoice_payment_methods', values)

    @http.route('/my/selected_invoices', type='jsonrpc', auth="user", website=True)
    def get_selected_invoices(self, invoices):
        return {'redirect_url': '/my/multi_invoice_payment/%s' % invoices}

    def _create_transaction(
        self, provider_id, payment_method_id, token_id, amount, currency_id, partner_id, flow,
        tokenization_requested, landing_route, reference_prefix=None, is_validation=False,
        custom_create_values=None, **kwargs
    ):
        """ Link the selected invoices to the transaction, then let Odoo 19 create it.

        The core `_create_transaction` changed in Odoo 19 (token flow now uses `_charge_with_token`,
        tokenization depends on the payment method, ...). Instead of copying it, we only add the
        invoices to `custom_create_values` and delegate to `super()`.
        """
        if reference_prefix:
            inv_ref = [ref.strip() for ref in reference_prefix.split(",")]
            invoice_id = request.env['account.move'].sudo().search([('name', 'in', inv_ref)])
            if invoice_id:
                custom_create_values = {
                    **(custom_create_values or {}),
                    'invoice_ids': [Command.set(invoice_id.ids)],
                }
        return super()._create_transaction(
            provider_id, payment_method_id, token_id, amount, currency_id, partner_id, flow,
            tokenization_requested, landing_route, reference_prefix=reference_prefix,
            is_validation=is_validation, custom_create_values=custom_create_values, **kwargs
        )
