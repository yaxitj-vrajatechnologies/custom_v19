/** @odoo-module **/

import { _t } from "@web/core/l10n/translation";
import publicWidget from "@web/legacy/js/public/public_widget";
import { parseDate, formatDate, serializeDate } from "@web/core/l10n/dates";
import { rpc } from "@web/core/network/rpc";
const { DateTime } = luxon;

publicWidget.registry.multiPayment = publicWidget.Widget.extend({
    selector: '.oe_button_toggle,.oe_button_toggle_pay_now',
    events: {
        'change #invoice_ids': '_onCheckboxToggle',
        'click .pay_now': '_getSelectedInvoiceIds'
    },

    init() {
        this._super(...arguments);
        this.orm = this.bindService("orm");
        this.rpc = rpc;
    },

    _onCheckboxToggle: function(event) {
        var allUnchecked = false;
        var checkboxes = $('td.oe_button_toggle.invoice_checkbox > .invoice-checkbox')
        checkboxes.each(function(checkbox) {
            if ($(this).is(':checked')) {
                allUnchecked = true;
            }
        });
        if (allUnchecked) {
            $('.pay_now').removeClass('d-none');
        } else {
            $('.pay_now').addClass('d-none');
        }
    },
    _getSelectedInvoiceIds: function(event) {
        var selected_ids = [];
        var checkboxes = $('td.oe_button_toggle.invoice_checkbox > .invoice-checkbox')
        checkboxes.each(function (checkbox) {
            if ($(this).is(':checked')) {
                let invoice_id = $(this.parentElement.parentElement).find('td.oe_button_toggle.invoice_checkbox > .invoice-checkbox').val();
                let partial_amount = $(this.parentElement.parentElement).find('td.oe_partial_payment > .partial-payment').val();
                selected_ids.push({'invoice_id':parseInt(invoice_id),
                'partial_amount':partial_amount});
            }
        });
        if (selected_ids.length > 0) {
            return this.rpc('/my/selected_invoices', {invoices: selected_ids}).then(function (result) {
                    window.location.href = result.redirect_url;
                });
        } else {
            alert("Please select at least one invoice.");
        }
    },
});