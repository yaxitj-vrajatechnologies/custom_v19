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
//        var isChecked = $(event.currentTarget).is(':checked');
        if (allUnchecked) {
            $('.pay_now').removeClass('d-none');  // Show button
        } else {
            $('.pay_now').addClass('d-none');  // Hide button
        }
    },
    _getSelectedInvoiceIds: function(event) {
        var selected_ids = [];
        var checkboxes = $('td.oe_button_toggle.invoice_checkbox > .invoice-checkbox')
        checkboxes.each(function () {
            if ($(this).is(':checked')) {
                selected_ids.push(parseInt(($(this).val())));
            }
        });
        $('textarea[name="selected_invoices"]').val(selected_ids);
        if (selected_ids.length > 0) {
            return this.rpc('/my/selected_invoices', {invoices: $('textarea[name="selected_invoices"]').val()}).then(function (result) {
                    window.location.href = result.redirect_url;
                });
        } else {
            alert("Please select at least one invoice.");
        }
    },
});
