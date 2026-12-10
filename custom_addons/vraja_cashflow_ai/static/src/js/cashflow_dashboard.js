/** @odoo-module **/

import { registry } from "@web/core/registry";
import { Component, onMounted, onPatched, useState, useRef } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";
import { patch } from "@web/core/utils/patch";
import { VrajaAIDashboard } from "@vraja_ai/js/dashboard_client_action";

// ── Formatters ────────────────────────────────────────────────────────────────
function formatCurrency(value, compact = false, symbol = "$") {
    if (value === undefined || value === null) return `${symbol}0`;
    const abs = Math.abs(value);
    const sign = value < 0 ? "-" : "";
    if (compact) {
        if (abs >= 1e7) return `${sign}${symbol}${(abs / 1e7).toFixed(1)}Cr`;
        if (abs >= 1e5) return `${sign}${symbol}${(abs / 1e5).toFixed(1)}L`;
        if (abs >= 1e3) return `${sign}${symbol}${(abs / 1e3).toFixed(1)}K`;
        return `${sign}${symbol}${abs.toFixed(0)}`;
    }
    return new Intl.NumberFormat("en-US", {
        style: "currency", currency: "USD",
        minimumFractionDigits: 0, maximumFractionDigits: 0,
    }).format(value).replace("$", symbol);
}

function formatDate(dateStr) {
    if (!dateStr) return "—";
    try {
        const d = new Date(dateStr);
        return d.toLocaleDateString("en-US", { year: "numeric", month: "short", day: "numeric" });
    } catch { return dateStr; }
}

function formatDateShort(dateStr) {
    if (!dateStr) return "—";
    try {
        const d = new Date(dateStr);
        return d.toLocaleDateString("en-US", { month: "short", day: "numeric" });
    } catch { return dateStr; }
}

// ── Fix: persist card_id in sessionStorage ────────────────────────────────────
patch(VrajaAIDashboard.prototype, {
    async loadCardStore() {
        if (!this.state.cardId) {
            const saved = sessionStorage.getItem("vraja_ai_card_id");
            if (saved) this.state.cardId = parseInt(saved);
        }
        if (this.state.cardId) {
            sessionStorage.setItem("vraja_ai_card_id", String(this.state.cardId));
        }
        return super.loadCardStore(...arguments);
    },
});

// ── Main Dashboard Component ──────────────────────────────────────────────────
export class VrajaCashflowDashboard extends Component {

    setup() {
        this.orm = useService("orm");
        this.notification = useService("notification");
        this.action = useService("action");

        const today = new Date();
        const prev = new Date();
        prev.setMonth(today.getMonth() - 2);
        const fmtDate = (d) => d.toISOString().split("T")[0];

        const savedCardId = parseInt(sessionStorage.getItem("vraja_ai_card_id") || "0") || null;
        const savedCompanyId = parseInt(sessionStorage.getItem("vraja_ai_company_id") || "0") || null;

        this.state = useState({
            cardId: this.props.action?.params?.card_id || savedCardId,
            companyId: this.props.action?.params?.company_id || savedCompanyId,
            companiesList: [],
            dateFrom: fmtDate(prev),
            dateTo: fmtDate(today),
            // Extra context appended to the AI system prompt.
            // Prefilled from the last analysis in loadLatestAnalysis(); editable here.
            additionalInfo: "",
            isGenerating: false,
            analysis: null,
            activePanel: 1,
            foldedSections: JSON.parse(localStorage.getItem("vraja_cf_folded") || "{}"),
            // ── CFO Report ──
            cfoUserId: null,
            cfoEmail: "",
            cfoLoading: false,
            usersList: [],
        });

        onMounted(async () => {
            await this.loadCompanies();
            if (this.state.cardId) {
                await Promise.all([
                    this.loadLatestAnalysis(),
                    this.loadCfoData(),
                ]);
            }
        });

       onPatched(() => {
            if (this.state.companyId) {
                sessionStorage.setItem("vraja_ai_company_id", String(this.state.companyId));
            }
        });
    }

    get sym() {
        return this.state.analysis?.currency || "$";
    }

    get fmt() {
        const s = this.sym;
        return {
            currency: (v) => formatCurrency(v, false, s),
            compact: (v) => formatCurrency(v, true, s),
            date: formatDate,
            dateShort: formatDateShort,
        };
    }

    // ── Quick date range buttons ─────────────────────────────────────────────
    setDateRange(months) {
        const today = new Date();
        const from = new Date();
        from.setMonth(today.getMonth() - months);
        const f = (d) => d.toISOString().split("T")[0];
        this.state.dateFrom = f(from);
        this.state.dateTo = f(today);
    }

    // ── Panel switching ──────────────────────────────────────────────────────
    setPanel(n) { this.state.activePanel = n; }

    // ── Load latest saved analysis on mount ──────────────────────────────────
    async loadLatestAnalysis() {
        try {
            const result = await this.orm.searchRead(
                "vraja.cashflow.analysis",
                [["card_id", "=", this.state.cardId], ["company_id", "=", this.state.companyId], ["state", "=", "done"]],
                ["id", "date_from", "date_to", "additional_info", "company_id"],
                {limit: 1, order: "generated_on desc"}
            );
            if (result.length > 0) {
                this.state.dateFrom = result[0].date_from;
                this.state.dateTo = result[0].date_to;
                this.state.additionalInfo = result[0].additional_info || "";

                // Fetch the existing analysis without force-generating.
                // additional_info must be sent: the server caches on it too, so
                // omitting it here would miss the cache and burn a fresh AI call.
                this.state.isGenerating = true;
                const data = await this.orm.call(
                    "vraja.cashflow.analysis", "generate_analysis",
                    [{
                        date_from: this.state.dateFrom,
                        date_to: this.state.dateTo,
                        card_id: this.state.cardId,
                        company_id: this.state.companyId,
                        additional_info: this.state.additionalInfo,
                    }]
                );
                this.state.isGenerating = false;

                if (data.state !== "error") {
                    this.state.analysis = data;
                }
            }
        } catch (e) {
            console.error("loadLatestAnalysis error:", e);
            this.state.isGenerating = false;
        }
    }

    // ── Generate (always force-reruns fresh AI — no cache served) ─────────────
    async onGenerate() {
        if (!this.state.dateFrom || !this.state.dateTo) {
            this.notification.add("Please select both From and To dates.", { type: "warning" });
            return;
        }
        this.state.isGenerating = true;
        this.state.analysis = null;
        try {
            const data = await this.orm.call(
                "vraja.cashflow.analysis", "force_generate_analysis",
                [{
                    date_from: this.state.dateFrom,
                    date_to: this.state.dateTo,
                    card_id: this.state.cardId,
                    company_id: this.state.companyId,
                    additional_info: this.state.additionalInfo || "",
                }]
            );
            if (data.state === "error") {
                this.notification.add(`Analysis failed: ${data.error}`, { type: "danger" });
            } else {
                this.state.analysis = data;
                // Reflect what the server actually stored (it strips whitespace)
                this.state.additionalInfo = data.additional_info || "";
                this.notification.add("Cashflow intelligence generated successfully.", {type: "success"});
            }
        } catch (error) {
            this.notification.add(error.data?.message || error.message || "Failed to generate analysis.", { type: "danger" });
        } finally {
            this.state.isGenerating = false;
        }
    }

    // ── Toggle section fold ───────────────────────────────────────────────────
    toggleSection(name) {
        this.state.foldedSections[name] = !this.state.foldedSections[name];
        localStorage.setItem("vraja_cf_folded", JSON.stringify(this.state.foldedSections));
    }

    // ── CFO Report: load users list + saved CFO ───────────────────────────────
    async loadCfoData() {
        if (!this.state.cardId) return;
        try {
            const [users, cfo] = await Promise.all([
                this.orm.call("vraja.ai.card", "get_internal_users_list", []),
                this.orm.call("vraja.ai.card", "get_cfo_user_for_card", [this.state.cardId]),
            ]);
            this.state.usersList = users || [];
            if (cfo) {
                this.state.cfoUserId = cfo.id;
                this.state.cfoEmail = cfo.email;
            } else {
                this.state.cfoUserId = null;
                this.state.cfoEmail = "";
            }
        } catch (e) {
            console.error("Cashflow AI: Failed to load CFO data:", e);
        }
    }

    // ── Load selectable companies + default to current user company ───────────
    async loadCompanies() {
        try {
            const companies = await this.orm.searchRead(
                "res.company", [], ["id", "name"], {order: "name asc"}
            );
            this.state.companiesList = companies;
            if (!this.state.companyId) {
                const session = odoo.session_info;
                this.state.companyId = (session && session.user_companies
                    && session.user_companies.current_company) || (companies[0] && companies[0].id);
            }
        } catch (e) {
            console.error("loadCompanies error:", e);
        }
    }

    // ── CFO Report: save selection when dropdown changes ──────────────────────
    async onCfoUserChange(ev) {
        const rawVal = ev.target.value;
        const userId = rawVal ? parseInt(rawVal, 10) : null;
        if (!this.state.cardId) return;

        this.state.cfoLoading = true;
        try {
            await this.orm.call(
                "vraja.ai.card", "set_cfo_user_for_card",
                [this.state.cardId, userId || false]
            );
            this.state.cfoUserId = userId;
            if (userId) {
                const found = this.state.usersList.find(u => u.id === userId);
                this.state.cfoEmail = found ? found.email : "";
                this.notification.add(
                    `CFO report will be sent to ${found ? found.name : "selected user"} every night.`,
                    { type: "success" }
                );
            } else {
                this.state.cfoEmail = "";
                this.notification.add(
                    "CFO report has been disabled for this dashboard.",
                    { type: "info" }
                );
            }
        } catch (e) {
            this.notification.add("Failed to save CFO user. Please try again.", { type: "danger" });
            console.error("Cashflow AI: set_cfo_user_for_card error:", e);
        } finally {
            this.state.cfoLoading = false;
        }
    }

    // ── Aging helpers ─────────────────────────────────────────────────────────
    agingTotal(aging) {
        if (!aging) return 0;
        return (aging.current || 0) + (aging.d1_30 || 0) + (aging.d31_60 || 0) +
            (aging.d61_90 || 0) + (aging.d91_180 || 0) + (aging.d180_plus || 0);
    }

    agingPct(amount, total) {
        if (!total) return 0;
        return Math.min(100, Math.round((amount / total) * 100));
    }

    // ── Daily forecast chart (SVG polyline) ──────────────────────────────────
    getDailyForecastSVG() {
        const W = 700, H = 160, PAD = { top: 10, right: 10, bottom: 30, left: 60 };
        const data = this.state.analysis?.daily_forecast;
        if (!data || !data.length) return {
            balanceLine: "",
            inBars: [],
            outBars: [],
            yLabels: [],
            xLabels: [],
            minY: 0,
            maxY: 0,
            W,
            H,
            PAD,
            zeroY: H / 2
        };

        const chartW = W - PAD.left - PAD.right;
        const chartH = H - PAD.top - PAD.bottom;
        const n = data.length;

        const balances = data.map(d => d.projected_balance);
        const inflows = data.map(d => d.expected_inflow);
        const outflows = data.map(d => d.expected_outflow);

        const allVals = [...balances, ...inflows.map(v => -v)];
        let minY = Math.min(...allVals);
        let maxY = Math.max(...allVals, 0);
        const padding = (maxY - minY) * 0.1 || 1000;
        minY -= padding;
        maxY += padding;

        const xScale = (i) => PAD.left + (i / (n - 1)) * chartW;
        const yScale = (v) => PAD.top + chartH - ((v - minY) / (maxY - minY)) * chartH;

        // Balance polyline
        const balanceLine = balances.map((v, i) => `${xScale(i)},${yScale(v)}`).join(" ");

        // Bar width
        const bw = Math.max(2, (chartW / n) * 0.35);

        const inBars = data.map((d, i) => ({
            x: xScale(i) - bw,
            y: yScale(d.expected_inflow),
            h: Math.max(0, yScale(0) - yScale(d.expected_inflow)),
            w: bw,
        }));
        const outBars = data.map((d, i) => ({
            x: xScale(i),
            y: yScale(0),
            h: Math.max(0, yScale(-d.expected_outflow) - yScale(0)),
            w: bw,
        }));

        // Y labels (5 ticks)
        const yLabels = [];
        for (let i = 0; i <= 4; i++) {
            const v = minY + ((maxY - minY) / 4) * i;
            yLabels.push({ y: yScale(v), text: formatCurrency(v, true, this.sym) });
        }

        // X labels — every 5 days
        const xLabels = data.filter((_, i) => i % 5 === 0 || i === n - 1).map((d, _, arr) => {
            const idx = data.indexOf(d);
            return { x: xScale(idx), text: formatDateShort(d.date) };
        });

        return { balanceLine, inBars, outBars, yLabels, xLabels, minY, maxY, W, H, PAD, zeroY: yScale(0) };
    }

    // ── Monthly trend SVG ─────────────────────────────────────────────────────
    getMonthlyTrendSVG() {
        const data = this.state.analysis?.monthly_surplus;
        if (!data || !data.length) return null;

        const W = 500, H = 130, PAD = { top: 10, right: 10, bottom: 25, left: 55 };
        const chartW = W - PAD.left - PAD.right;
        const chartH = H - PAD.top - PAD.bottom;
        const n = data.length;

        const inVals = data.map(d => d.inflow);
        const outVals = data.map(d => d.outflow);
        const netVals = data.map(d => d.net);

        const allVals = [...inVals, ...outVals, ...netVals, 0];
        let minY = Math.min(...allVals);
        let maxY = Math.max(...allVals);
        const pad = (maxY - minY) * 0.1 || 1000;
        minY -= pad;
        maxY += pad;

        const xs = (i) => PAD.left + (n > 1 ? (i / (n - 1)) * chartW : chartW / 2);
        const ys = (v) => PAD.top + chartH - ((v - minY) / (maxY - minY)) * chartH;

        return {
            W, H, PAD,
            zeroY: ys(0),
            inLine: inVals.map((v, i) => `${xs(i)},${ys(v)}`).join(" "),
            outLine: outVals.map((v, i) => `${xs(i)},${ys(v)}`).join(" "),
            netLine: netVals.map((v, i) => `${xs(i)},${ys(v)}`).join(" "),
            xLabels: data.map((d, i) => ({ x: xs(i), text: (d.label || d.month).slice(0, 6) })),
        };
    }

    // ── AR Aging donut data ───────────────────────────────────────────────────
    getArAgingDonut() {
        const ag = this.state.analysis?.ar_aging;
        if (!ag) return [];
        const total = this.agingTotal(ag);
        if (!total) return [];
        const segments = [
            { label: "0–30 Days", value: ag.d1_30 || 0, color: "#4ade80" },
            { label: "31–60 Days", value: ag.d31_60 || 0, color: "#facc15" },
            { label: "61–90 Days", value: ag.d61_90 || 0, color: "#f97316" },
            { label: "90+ Days", value: (ag.d91_180 || 0) + (ag.d180_plus || 0), color: "#ef4444" },
        ];
        let cumPct = 0;
        return segments.map(s => {
            const pct = total ? (s.value / total) * 100 : 0;
            const start = cumPct;
            cumPct += pct;
            return { ...s, pct: Math.round(pct), startPct: start };
        });
    }

    // ── Drill-Down helpers ────────────────────────────────────────────────────
    drillDownAR(bucket = null) {
        const today = new Date();
        const f = (d) => d.toISOString().split("T")[0];
        const sub = (days) => { const d = new Date(today); d.setDate(today.getDate() - days); return d; };
        const base = [["move_type", "=", "out_invoice"], ["state", "=", "posted"], ["payment_state", "not in", ["paid", "reversed"]], ["invoice_date", ">=", this.state.dateFrom], ["invoice_date", "<=", this.state.dateTo]];
        const bucketMap = {
            current: { name: "Receivables — Not Yet Due", extra: ["|", ["invoice_date_due", ">=", f(today)], ["invoice_date_due", "=", false]] },
            d1_30: { name: "Receivables — 1-30 Days Overdue", extra: [["invoice_date_due", ">=", f(sub(30))], ["invoice_date_due", "<", f(today)]] },
            d31_60: { name: "Receivables — 31-60 Days Overdue", extra: [["invoice_date_due", ">=", f(sub(60))], ["invoice_date_due", "<", f(sub(30))]] },
            d61_90: { name: "Receivables — 61-90 Days Overdue", extra: [["invoice_date_due", ">=", f(sub(90))], ["invoice_date_due", "<", f(sub(60))]] },
            d91_180: { name: "Receivables — 91-180 Days Overdue", extra: [["invoice_date_due", ">=", f(sub(180))], ["invoice_date_due", "<", f(sub(90))]] },
            d180_plus: { name: "Receivables — 180+ Days Overdue", extra: [["invoice_date_due", "<", f(sub(180))]] },
        };
        const cfg = bucketMap[bucket] || { name: "All Open Receivables", extra: [] };
        this.action.doAction({ type: "ir.actions.act_window", name: cfg.name, res_model: "account.move", domain: [...base, ...cfg.extra], views: [[false, "list"], [false, "form"]], target: "current" });
    }

    drillDownAP(bucket = null) {
        const today = new Date();
        const f = (d) => d.toISOString().split("T")[0];
        const sub = (days) => { const d = new Date(today); d.setDate(today.getDate() - days); return d; };
        const base = [["move_type", "=", "in_invoice"], ["state", "=", "posted"], ["payment_state", "not in", ["paid", "reversed"]], ["invoice_date", ">=", this.state.dateFrom], ["invoice_date", "<=", this.state.dateTo]];
        const bucketMap = {
            current: { name: "Payables — Not Yet Due", extra: ["|", ["invoice_date_due", ">=", f(today)], ["invoice_date_due", "=", false]] },
            d1_30: { name: "Payables — 1-30 Days Overdue", extra: [["invoice_date_due", ">=", f(sub(30))], ["invoice_date_due", "<", f(today)]] },
            d31_60: { name: "Payables — 31-60 Days Overdue", extra: [["invoice_date_due", ">=", f(sub(60))], ["invoice_date_due", "<", f(sub(30))]] },
            d61_90: { name: "Payables — 61-90 Days Overdue", extra: [["invoice_date_due", ">=", f(sub(90))], ["invoice_date_due", "<", f(sub(60))]] },
            d91_180: { name: "Payables — 91-180 Days Overdue", extra: [["invoice_date_due", ">=", f(sub(180))], ["invoice_date_due", "<", f(sub(90))]] },
            d180_plus: { name: "Payables — 180+ Days Overdue", extra: [["invoice_date_due", "<", f(sub(180))]] },
        };
        const cfg = bucketMap[bucket] || { name: "All Open Payables", extra: [] };
        this.action.doAction({ type: "ir.actions.act_window", name: cfg.name, res_model: "account.move", domain: [...base, ...cfg.extra], views: [[false, "list"], [false, "form"]], target: "current" });
    }

    drillDownExpenses() {
        this.action.doAction({ type: "ir.actions.act_window", name: "Pending Employee Expenses", res_model: "hr.expense", domain: [["state", "in", ["submitted", "approved", "posted"]], ["payment_mode", "=", "own_account"], ["date", ">=", this.state.dateFrom], ["date", "<=", this.state.dateTo]], views: [[false, "list"], [false, "form"]], target: "current" });
    }

    drillDownSO() {
        this.action.doAction({ type: "ir.actions.act_window", name: "Sales Orders — Pending Invoice", res_model: "sale.order", domain: [["state", "=", "sale"], ["invoice_status", "=", "to invoice"], ["date_order", ">=", this.state.dateFrom], ["date_order", "<=", this.state.dateTo]], views: [[false, "list"], [false, "form"]], target: "current" });
    }

    drillDownPO() {
        this.action.doAction({ type: "ir.actions.act_window", name: "Purchase Orders — Pending Billing", res_model: "purchase.order", domain: [["state", "in", ["purchase", "done"]], ["invoice_status", "=", "to invoice"], ["date_order", ">=", this.state.dateFrom], ["date_order", "<=", this.state.dateTo]], views: [[false, "list"], [false, "form"]], target: "current" });
    }

    async onPrintReport() {
        if (!this.state.analysis?.analysis_id) return;
        await this.action.doAction({
            type: "ir.actions.report",
            report_type: "qweb-pdf",
            report_name: "vraja_cashflow_ai.report_cashflow_analysis",
            report_file: "vraja_cashflow_ai.report_cashflow_analysis",
            context: { active_ids: [this.state.analysis.analysis_id] },
        });
    }
}

VrajaCashflowDashboard.template = "vraja_cashflow_ai.CashflowDashboardTemplate";

VrajaAIDashboard.components = {
    ...VrajaAIDashboard.components,
    VrajaCashflowDashboard,
};
