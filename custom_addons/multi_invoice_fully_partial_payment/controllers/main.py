# -*- coding: utf-8 -*-
import json
from docutils.nodes import reference
from odoo import _, http
from odoo.http import request
from odoo.fields import Command
from odoo.addons.payment import utils as payment_utils
from odoo.exceptions import AccessError, ValidationError
from odoo.addons.payment.controllers import portal as payment_portal
from odoo.addons.payment.controllers.post_processing import PaymentPostProcessing

class PaymentPortal(payment_portal.PaymentPortal):

    @http.route('/my/multi_invoice_fully_partial_payment/<invoices>', type = 'http', auth = "user", csrf = False, website = True)
    def multi_invoice_payment(self,invoices,**kw):
        account_move_obj = request.env['account.move'].sudo()
        total_amount = []
        invoice_ids = account_move_obj
        data = invoices.replace("'", '"')
        invoices = json.loads(data)
        inv_to_pay = {}
        for data in invoices:
            invoice_id = account_move_obj.browse(data.get('invoice_id'))
            amount = float(data.get('partial_amount')) if data.get('partial_amount') else invoice_id.amount_residual
            total_amount.append(amount)
            invoice_ids += invoice_id
            data.update({'partial_amount': amount})
            inv_to_pay.update({int(invoice_id.id):amount})
        # set amount data in session
        request.session['invoice_to_pay'] = inv_to_pay

        values = {}
        partner_sudo = request.env.user.partner_id
        invoice_company = request.env.company
        country_ids = invoice_ids.mapped('partner_id.country_id.id')
        currency_id = invoice_ids.mapped('partner_id.currency_id')[0]
        # Select all the payment methods and tokens that match the payment context.
        providers_sudo = request.env['payment.provider'].sudo().with_context(is_multi_payment=True,country_ids=country_ids)._get_compatible_providers(
            invoice_company.id,
            partner_sudo.id,
            sum(total_amount),
            currency_id=currency_id.id
        )  # In sudo mode to read the fields of providers and partner (if logged out).
        payment_methods_sudo = request.env['payment.method'].sudo()._get_compatible_payment_methods(
            providers_sudo.ids,
            partner_sudo.id,
            currency_id=currency_id.id,
        )  # In sudo mode to read the fields of providers.
        tokens_sudo = request.env['payment.token'].sudo()._get_available_tokens(
            providers_sudo.ids, partner_sudo.id
        )  # In sudo mode to read the partner's tokens (if logged out) and provider fields.

        # Make sure that the partner's company matches the invoice's company.
        company_mismatch = not PaymentPortal._can_partner_pay_in_company(
            partner_sudo, invoice_company
        )

        portal_page_values = {
            'company_mismatch': company_mismatch,
            'expected_company': invoice_company,
        }
        payment_form_values = {
            'show_tokenize_input_mapping': PaymentPortal._compute_show_tokenize_input_mapping(
                providers_sudo
            ),
        }
        inv_ref = ", ".join(invoice.name for invoice in invoice_ids)
        amount = sum(total_amount)
        access_token = payment_utils.generate_access_token(partner_sudo.id, amount, currency_id.id)
        payment_context = {
            'reference_prefix': inv_ref,
            'amount': amount,
            'currency': currency_id,
            'partner_id': partner_sudo.id,
            'providers_sudo': providers_sudo,
            'payment_methods_sudo': payment_methods_sudo,
            'tokens_sudo': tokens_sudo,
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
        return http.request.render('multi_invoice_fully_partial_payment.multi_invoice_payment_methods',values)

    @http.route('/my/selected_invoices', type='json', auth="user", website=True)
    def get_selected_invoices(self, invoices):
        return {'redirect_url': '/my/multi_invoice_fully_partial_payment/%s'%invoices}


    def _create_transaction(
        self, provider_id, payment_method_id, token_id, amount, currency_id, partner_id, flow,
        tokenization_requested, landing_route, reference_prefix=None, is_validation=False,
        custom_create_values=None, **kwargs
    ):
        """ Create a draft transaction based on the payment context and return it.

        :param int provider_id: The provider of the provider payment method or token, as a
                                `payment.provider` id.
        :param int|None payment_method_id: The payment method, if any, as a `payment.method` id.
        :param int|None token_id: The token, if any, as a `payment.token` id.
        :param float|None amount: The amount to pay, or `None` if in a validation operation.
        :param int|None currency_id: The currency of the amount, as a `res.currency` id, or `None`
                                     if in a validation operation.
        :param int partner_id: The partner making the payment, as a `res.partner` id.
        :param str flow: The online payment flow of the transaction: 'redirect', 'direct' or 'token'.
        :param bool tokenization_requested: Whether the user requested that a token is created.
        :param str landing_route: The route the user is redirected to after the transaction.
        :param str reference_prefix: The custom prefix to compute the full reference.
        :param bool is_validation: Whether the operation is a validation.
        :param dict custom_create_values: Additional create values overwriting the default ones.
        :param dict kwargs: Locally unused data passed to `_is_tokenization_required` and
                            `_compute_reference`.
        :return: The sudoed transaction that was created.
        :rtype: payment.transaction
        :raise UserError: If the flow is invalid.
        """
        # Prepare create values
        if reference_prefix:
            inv_ref = [ref.strip() for ref in reference_prefix.split(",")]
            invoice_id = request.env['account.move'].sudo().search([('name','in',inv_ref)])
            if invoice_id:
                custom_create_values = {'invoice_ids': [Command.set(invoice_id.ids)]}
        if flow in ['redirect', 'direct']:  # Direct payment or payment with redirection
            provider_sudo = request.env['payment.provider'].sudo().browse(provider_id)
            token_id = None
            tokenize = bool(
                # Don't tokenize if the user tried to force it through the browser's developer tools
                provider_sudo.allow_tokenization
                # Token is only created if required by the flow or requested by the user
                and (provider_sudo._is_tokenization_required(**kwargs) or tokenization_requested)
            )
        elif flow == 'token':  # Payment by token
            token_sudo = request.env['payment.token'].sudo().browse(token_id)

            # Prevent from paying with a token that doesn't belong to the current partner (either
            # the current user's partner if logged in, or the partner on behalf of whom the payment
            # is being made).
            partner_sudo = request.env['res.partner'].sudo().browse(partner_id)
            if partner_sudo.commercial_partner_id != token_sudo.partner_id.commercial_partner_id:
                raise AccessError(_("You do not have access to this payment token."))

            provider_sudo = token_sudo.provider_id
            payment_method_id = token_sudo.payment_method_id.id
            tokenize = False
        else:
            raise ValidationError(
                _("The payment should either be direct, with redirection, or made by a token.")
            )

        reference = request.env['payment.transaction']._compute_reference(
            provider_sudo.code,
            prefix=reference_prefix,
            **(custom_create_values or {}),
            **kwargs
        )
        if is_validation:  # Providers determine the amount and currency in validation operations
            amount = provider_sudo._get_validation_amount()
            payment_method = request.env['payment.method'].browse(payment_method_id)
            currency_id = provider_sudo.with_context(
                validation_pm=payment_method  # Will be converted to a kwarg in master.
            )._get_validation_currency().id

        # Create the transaction
        tx_sudo = request.env['payment.transaction'].sudo().create({
            'provider_id': provider_sudo.id,
            'payment_method_id': payment_method_id,
            'reference': reference,
            'amount': amount,
            'currency_id': currency_id,
            'partner_id': partner_id,
            'token_id': token_id,
            'operation': f'online_{flow}' if not is_validation else 'validation',
            'tokenize': tokenize,
            'landing_route': landing_route,
            **(custom_create_values or {}),
        })  # In sudo mode to allow writing on callback fields

        if flow == 'token':
            tx_sudo._send_payment_request()  # Payments by token process transactions immediately
        else:
            tx_sudo._log_sent_message()

        # Monitor the transaction to make it available in the portal.
        PaymentPostProcessing.monitor_transaction(tx_sudo)

        return tx_sudo

