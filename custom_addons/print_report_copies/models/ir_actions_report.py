# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools.pdf import merge_pdf

MAX_COPIES = 100


class IrActionsReport(models.Model):
    _inherit = "ir.actions.report"

    allow_multiple_copies = fields.Boolean(
        string="Allow Multiple Copies",
        default=False,
        help="When ticked, printing this PDF report first asks for the number "
        "of copies. When not ticked, the report prints the standard Odoo way.",
    )

    @api.model
    def _get_multi_copy_max(self):
        return MAX_COPIES

    @api.model
    def get_multi_copy_settings(self, report_name=None):
        """Called by the web client before a report is printed.

        Says whether the copies dialog must be shown for this report and which
        maximum applies. Read with sudo because normal users cannot read
        ir.actions.report records directly."""
        enabled = False
        if report_name:
            try:
                report = self._get_report(report_name)
            except ValueError:
                report = False
            enabled = bool(report and report.allow_multiple_copies)
        return {"enabled": enabled, "max_copies": self._get_multi_copy_max()}

    @api.model
    def _get_requested_copies(self, report_ref, data=None):
        """Number of copies to produce (1 = standard Odoo behaviour).

        The value travels in the context for the normal download flow and in
        ``data`` for the IoT Box flow, which sends the report action data (not
        its context) to the server. It is only honoured for reports that have
        "Allow Multiple Copies" ticked, so a crafted request cannot change the
        behaviour of other reports."""
        raw = self.env.context.get("report_copies") or (data or {}).get("report_copies")
        if not raw:
            return 1
        if not self._get_report(report_ref).allow_multiple_copies:
            return 1
        try:
            copies = int(raw)
        except (TypeError, ValueError):
            return 1
        if copies < 1:
            return 1
        maximum = self._get_multi_copy_max()
        if copies > maximum:
            raise UserError(
                _("You can print at most %(max)s copies at once.", max=maximum)
            )
        return copies

    @api.model
    def _render_qweb_pdf(self, report_ref, res_ids=None, data=None):
        copies = self._get_requested_copies(report_ref, data)
        content, report_type = super(IrActionsReport, self.with_context(report_copies=False))._render_qweb_pdf(report_ref, res_ids=res_ids, data=data)
        if copies > 1 and report_type == "pdf" and content:
            content = merge_pdf([content] * copies)
        return content, report_type
