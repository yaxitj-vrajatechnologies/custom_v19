/** @odoo-module **/

import { Component, onMounted, useRef, useState } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";
import { _t } from "@web/core/l10n/translation";
import { rpc } from "@web/core/network/rpc";
import { registry } from "@web/core/registry";

export class ReportCopiesDialog extends Component {
    static template = "print_report_copies.ReportCopiesDialog";
    static components = { Dialog };
    static props = {
        title: String,
        maxCopies: Number,
        confirm: Function,
        close: Function, // injected by the dialog service
    };

    setup() {
        this.state = useState({ copies: 1 });
        this.inputRef = useRef("copiesInput");
        onMounted(() => {
            const el = this.inputRef.el;
            if (el) {
                el.focus();
                el.select();
            }
        });
    }

    get isValid() {
        const n = this.state.copies;
        return Number.isInteger(n) && n >= 1 && n <= this.props.maxCopies;
    }

    onKeydown(ev) {
        if (ev.key === "Enter") {
            ev.preventDefault();
            this.onConfirm();
        }
    }

    onConfirm() {
        if (!this.isValid) {
            return;
        }
        this.props.confirm(this.state.copies);
        this.props.close();
    }

    onCancel() {
        this.props.close();
    }
}

// Asked on every print (one small RPC) so that ticking or unticking
// "Allow Multiple Copies" on a report takes effect immediately.
async function getSettings(reportName) {
    try {
        return await rpc("/web/dataset/call_kw/ir.actions.report/get_multi_copy_settings", {
            model: "ir.actions.report",
            method: "get_multi_copy_settings",
            args: [reportName],
            kwargs: {},
        });
    } catch {
        // If the check fails, fall back to the standard Odoo behaviour.
        return { enabled: false, max_copies: 1 };
    }
}

/**
 * Runs before Odoo's standard report handling. It only asks for the number of
 * copies and stores it in the action context; the standard download then sends
 * that context to the server, where `_render_qweb_pdf` repeats the document.
 *
 * Returning false  -> continue with the standard flow
 * Returning true   -> action handled here (used when the user cancels)
 */
async function reportCopiesHandler(action, options, env) {
    if (action.report_type !== "qweb-pdf") {
        return false;
    }
    const context = action.context || {};
    if (context.report_copies) {
        return false;
    }
    const settings = await getSettings(action.report_name);
    if (!settings.enabled) {
        return false;
    }
    const copies = await new Promise((resolve) => {
        env.services.dialog.add(
            ReportCopiesDialog,
            {
                title: _t("Print copies"),
                maxCopies: settings.max_copies,
                confirm: resolve,
            },
            { onClose: () => resolve(null) } // ignored if confirm already resolved
        );
    });
    if (copies === null) {
        return true; // cancelled: nothing is generated
    }
    action.context = { ...context, report_copies: copies };
    // IoT Box printing: the iot module renders the report through a server call
    // that receives the action data, not the action context.
    // Only touched for IoT actions, because giving standard reports a non-empty
    // `data` would change the URL Odoo uses to download them.
    if (action.device_ids && action.device_ids.length) {
        action.data = { ...(action.data || {}), report_copies: copies };
    }
    return false;
}

registry
    .category("ir.actions.report handlers")
    .add("print_report_copies.copies_dialog", reportCopiesHandler, { sequence: 5 });
