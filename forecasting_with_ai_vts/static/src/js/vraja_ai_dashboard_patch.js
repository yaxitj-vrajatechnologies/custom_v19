/** @odoo-module **/

import {registry} from "@web/core/registry";
import {useService} from "@web/core/utils/hooks";
import {VrajaAIDashboard} from "@vraja_ai/js/dashboard_client_action";

export class ForecastingDashboard extends VrajaAIDashboard {

    /** Initialize forecast dashboard state and required Odoo services. */
    setup() {
        super.setup();

        this.action = useService("action");

        this.state.forecastData = false;
        this.state.forecastLoading = false;
        this.state.forecastRunning = false;
        this.state.forecastRunningAction = false;
        this.state.forecastError = false;
        this.state.forecastPageSize = 10;
        this.state.salesPage = 1;
        this.state.purchasePage = 1;
        this.state.analysisPage = 1;
        this.state.analysisSearchTerm = "";
        this.state.companyInformation = "";
        this.state.companyInformationSaving = false;
        this.state.forecastConfigurationSaving = false;
        this.state.forecastConfigSelection = "category";
        this.state.forecastTemplateIds = [];
        this.state.forecastCategoryIds = [];
        this.state.forecastVendorIds = [];
        this.state.forecastTemplateOptions = [];
        this.state.forecastCategoryOptions = [];
        this.state.forecastVendorOptions = [];
        this.state.forecastConfigSearchTerm = "";
        this.state.forecastConfigSearchResults = [];
        this.state.forecastConfigSearching = false;
        this.state.forecastDays = 30;
        this.state.forecastHistoryDays = 365;
        this.state.selectedSalesProduct = false;
        this.state.selectedPurchaseVendor = false;
    }

    /** Load the selected card store and recover forecast context after refresh. */
    async loadCardStore() {
        await super.loadCardStore();
        if (this.state.store === "ai_forecast" || !this.state.cardId) {
            await this.ensureForecastCardId();
        }
        if (this.state.store === "ai_forecast" && this.state.cardId) {
            await this.loadForecastDashboard();
        }
    }

    /** Fetch the default forecast card id when route params are unavailable. */
    async ensureForecastCardId() {
        if (this.state.cardId) {
            return;
        }
        const cardId = await this.orm.call(
            "vraja.ai.card",
            "action_ai_forecast_get_default_card_id",
            []
        );
        if (cardId) {
            this.state.cardId = cardId;
            this.state.store = "ai_forecast";
        }
    }

    /** Fetch and render the latest forecast dashboard payload. */
    async loadForecastDashboard() {
        if (!this.state.cardId) {
            return;
        }
        this.state.forecastLoading = true;
        this.state.forecastError = false;
        try {
            this.state.forecastData = await this.orm.call(
                "vraja.ai.card",
                "action_ai_forecast_get_dashboard_data",
                [[this.state.cardId]]
            );
            this.state.salesPage = 1;
            this.state.purchasePage = 1;
            this.state.analysisPage = 1;
            this.state.analysisSearchTerm = "";
            this.state.selectedSalesProduct = false;
            this.state.selectedPurchaseVendor = false;
            this.state.companyInformation = this.state.forecastData?.company_information || "";
            this.applyForecastConfigurationState();
        } catch (error) {
            this.state.forecastError = error.message || String(error);
            this.state.forecastData = false;
        } finally {
            this.state.forecastLoading = false;
            await this.waitForRender();
            this.setupCollapseToggles();
        }
    }

    /** Copy loaded backend configuration into editable dashboard state. */
    applyForecastConfigurationState() {
        const configuration = this.state.forecastData?.forecast_configuration || {};
        this.state.forecastConfigSelection = configuration.selection || "category";
        this.state.forecastTemplateIds = configuration.template_ids || [];
        this.state.forecastCategoryIds = configuration.category_ids || [];
        this.state.forecastVendorIds = configuration.vendor_ids || [];
        const selectedOptions = this.state.forecastData?.forecast_configuration_selected_options || {};
        this.state.forecastTemplateOptions = selectedOptions.templates || [];
        this.state.forecastCategoryOptions = selectedOptions.categories || [];
        this.state.forecastVendorOptions = selectedOptions.vendors || [];
        this.state.forecastConfigSearchTerm = "";
        this.state.forecastConfigSearchResults = [];
        this.state.forecastDays = configuration.forecast_days || 30;
        this.state.forecastHistoryDays = configuration.history_days || 365;
    }

    /** Run the combined sync-and-prepare action kept for compatibility. */
    async runForecastAnalysis() {
        await this.runForecastAction("action_ai_forecast_generate_and_run", "generate");
    }

    /** Trigger backend data sync and precomputed JSON refresh. */
    async syncForecastData() {
        await this.runForecastAction("action_ai_forecast_sync_data", "sync");
    }

    /** Trigger backend creation of current 50-product forecast batches. */
    async prepareForecastBatches() {
        await this.runForecastAction("action_ai_forecast_prepare_batches", "prepare");
    }

    /** Trigger backend processing for one draft forecast batch. */
    async processNextForecastBatch() {
        await this.runForecastAction("action_ai_forecast_process_next_queue", "process");
    }

    /** Open the Odoo list/form views for forecast batch records. */
    async openForecastBatches() {
        if (!this.state.cardId) {
            return;
        }
        const action = await this.orm.call(
            "vraja.ai.card",
            "action_ai_forecast_open_batches",
            [[this.state.cardId]]
        );
        if (action) {
            await this.action.doAction(action);
        }
    }

    /** Open the Odoo list/form views for product forecast records. */
    async openProductForecasts() {
        if (!this.state.cardId) {
            return;
        }
        const action = await this.orm.call(
            "vraja.ai.card",
            "action_ai_forecast_open_product_forecasts",
            [[this.state.cardId]]
        );
        if (action) {
            await this.action.doAction(action);
        }
    }

    /** Execute a forecast backend action while tracking the active button state. */
    async runForecastAction(method, actionName) {
        if (!this.state.cardId || this.state.forecastRunning) {
            return;
        }
        this.state.forecastRunning = true;
        this.state.forecastRunningAction = actionName;
        try {
            const action = await this.orm.call(
                "vraja.ai.card",
                method,
                [[this.state.cardId]]
            );
            if (action) {
                await this.action.doAction(action);
            }
            await this.loadForecastDashboard();
        } finally {
            this.state.forecastRunning = false;
            this.state.forecastRunningAction = false;
        }
    }

    /** Download the current forecast analysis in XLSX or JSON format. */
    async downloadForecast(format) {
        if (!this.state.cardId) {
            return;
        }
        const method = format === "json"
            ? "action_ai_forecast_download_json"
            : "action_ai_forecast_download_xlsx";
        const action = await this.orm.call(
            "vraja.ai.card",
            method,
            [[this.state.cardId]]
        );
        if (action) {
            await this.action.doAction(action);
        }
    }

    /** Keep company context text synchronized with the textarea value. */
    onCompanyInformationInput(ev) {
        this.state.companyInformation = ev.target.value;
    }

    /** Persist company context used by future forecast prompts. */
    async saveCompanyInformation() {
        if (!this.state.cardId || this.state.companyInformationSaving) {
            return;
        }
        this.state.companyInformationSaving = true;
        try {
            const action = await this.orm.call(
                "vraja.ai.card",
                "action_ai_forecast_save_company_information",
                [[this.state.cardId], this.state.companyInformation]
            );
            if (action) {
                await this.action.doAction(action);
            }
            await this.loadForecastDashboard();
        } finally {
            this.state.companyInformationSaving = false;
        }
    }

    /** Keep the product-scope selector synchronized with backend values. */
    onForecastConfigSelectionChange(ev) {
        this.state.forecastConfigSelection = ev.target.value;
        this.state.forecastConfigSearchTerm = "";
        this.state.forecastConfigSearchResults = [];
    }

    /** Persist the forecast day count from the numeric input. */
    onForecastDaysInput(ev) {
        this.state.forecastDays = Number(ev.target.value || 0);
    }

    /** Persist the requested history day count from the numeric input. */
    onForecastHistoryDaysInput(ev) {
        this.state.forecastHistoryDays = Number(ev.target.value || 0);
    }

    /** Search AI forecast result rows by SKU or vendor. */
    onAnalysisSearchInput(ev) {
        this.state.analysisSearchTerm = ev.target.value || "";
        this.state.analysisPage = 1;
    }

    /** Search templates/categories/vendors for the active product-scope picker. */
    async onForecastConfigSearchInput(ev) {
        this.state.forecastConfigSearchTerm = ev.target.value || "";
        await this.searchForecastConfigurationOptions();
    }

    /** Run the backend option search with a small result limit. */
    async searchForecastConfigurationOptions() {
        if (!this.state.cardId) {
            return;
        }
        this.state.forecastConfigSearching = true;
        try {
            this.state.forecastConfigSearchResults = await this.orm.call(
                "vraja.ai.card",
                "action_ai_forecast_search_configuration_options",
                [this.state.forecastConfigSelection, this.state.forecastConfigSearchTerm]
            );
        } finally {
            this.state.forecastConfigSearching = false;
        }
    }

    /** Add a selected search result as a tag. */
    addForecastConfigurationOption(option) {
        const ids = this.getActiveForecastConfigIds();
        if (!ids.includes(option.id)) {
            ids.push(option.id);
            this.getActiveForecastConfigOptions().push(option);
        }
        this.state.forecastConfigSearchTerm = "";
        this.state.forecastConfigSearchResults = [];
    }

    /** Remove one selected tag from the active product-scope picker. */
    removeForecastConfigurationOption(optionId) {
        const ids = this.getActiveForecastConfigIds();
        const options = this.getActiveForecastConfigOptions();
        const idIndex = ids.indexOf(optionId);
        if (idIndex >= 0) {
            ids.splice(idIndex, 1);
        }
        const optionIndex = options.findIndex((option) => option.id === optionId);
        if (optionIndex >= 0) {
            options.splice(optionIndex, 1);
        }
    }

    /** Return selected ids for the currently active picker type. */
    getActiveForecastConfigIds() {
        if (this.state.forecastConfigSelection === "template") {
            return this.state.forecastTemplateIds;
        }
        if (this.state.forecastConfigSelection === "vendor") {
            return this.state.forecastVendorIds;
        }
        return this.state.forecastCategoryIds;
    }

    /** Return selected tag options for the currently active picker type. */
    getActiveForecastConfigOptions() {
        if (this.state.forecastConfigSelection === "template") {
            return this.state.forecastTemplateOptions;
        }
        if (this.state.forecastConfigSelection === "vendor") {
            return this.state.forecastVendorOptions;
        }
        return this.state.forecastCategoryOptions;
    }

    /** Return the active picker label for placeholders and empty states. */
    getActiveForecastConfigLabel() {
        if (this.state.forecastConfigSelection === "template") {
            return "product templates";
        }
        if (this.state.forecastConfigSelection === "vendor") {
            return "vendors";
        }
        return "product categories";
    }

    /** Save forecast batch configuration. */
    async saveForecastConfiguration() {
        if (!this.state.cardId || this.state.forecastConfigurationSaving) {
            return;
        }
        this.state.forecastConfigurationSaving = true;
        try {
            const action = await this.orm.call(
                "vraja.ai.card",
                "action_ai_forecast_save_configuration",
                [[this.state.cardId], {
                    selection: this.state.forecastConfigSelection,
                    template_ids: this.state.forecastTemplateIds,
                    category_ids: this.state.forecastCategoryIds,
                    vendor_ids: this.state.forecastVendorIds,
                    forecast_days: this.state.forecastDays,
                    history_days: this.state.forecastHistoryDays,
                }]
            );
            if (action) {
                await this.action.doAction(action);
            }
            await this.loadForecastDashboard();
        } finally {
            this.state.forecastConfigurationSaving = false;
        }
    }

    /** Return the current page of sales analysis rows. */
    getSalesRows() {
        return this.getPageRows(
            this.state.forecastData?.sales_products || [],
            this.state.salesPage
        );
    }

    /** Return the current page of purchase vendor rows. */
    getPurchaseRows() {
        return this.getPageRows(
            this.state.forecastData?.purchase_vendors || [],
            this.state.purchasePage
        );
    }

    /** Return the current page of AI forecast result rows. */
    getAnalysisRows() {
        return this.getPageRows(
            this.getFilteredAnalysisRows(),
            this.state.analysisPage
        );
    }

    /** Return AI forecast rows filtered by SKU or vendor search text. */
    getFilteredAnalysisRows() {
        const rows = this.state.forecastData?.analysis_result_rows || [];
        const term = (this.state.analysisSearchTerm || "").trim().toLowerCase();
        if (!term) {
            return rows;
        }
        return rows.filter((row) => {
            const sku = (row.product_sku || "").toLowerCase();
            const vendor = (row.selected_vendor_name || "").toLowerCase();
            return sku.includes(term) || vendor.includes(term);
        });
    }

    /** Slice a row collection for the configured dashboard page size. */
    getPageRows(rows, page) {
        const start = (page - 1) * this.state.forecastPageSize;
        return rows.slice(start, start + this.state.forecastPageSize);
    }

    /** Return total sales pages for pagination controls. */
    getSalesPageCount() {
        return this.getPageCount(this.state.forecastData?.sales_products || []);
    }

    /** Return total purchase pages for pagination controls. */
    getPurchasePageCount() {
        return this.getPageCount(this.state.forecastData?.purchase_vendors || []);
    }

    /** Return total forecast result pages for pagination controls. */
    getAnalysisPageCount() {
        return this.getPageCount(this.getFilteredAnalysisRows());
    }

    /** Return at least one page so disabled pagination remains stable. */
    getPageCount(rows) {
        return Math.max(1, Math.ceil(rows.length / this.state.forecastPageSize));
    }

    /** Move sales pagination to the previous page. */
    previousSalesPage() {
        this.state.salesPage = Math.max(1, this.state.salesPage - 1);
    }

    /** Move sales pagination to the next page. */
    nextSalesPage() {
        this.state.salesPage = Math.min(this.getSalesPageCount(), this.state.salesPage + 1);
    }

    /** Open the sales product detail modal. */
    openSalesProductDetails(product) {
        this.state.selectedSalesProduct = product;
    }

    /** Close the sales product detail modal. */
    closeSalesProductDetails() {
        this.state.selectedSalesProduct = false;
    }

    /** Open the purchase vendor detail modal. */
    openPurchaseVendorDetails(vendor) {
        this.state.selectedPurchaseVendor = vendor;
    }

    /** Close the purchase vendor detail modal. */
    closePurchaseVendorDetails() {
        this.state.selectedPurchaseVendor = false;
    }

    /** Move purchase pagination to the previous page. */
    previousPurchasePage() {
        this.state.purchasePage = Math.max(1, this.state.purchasePage - 1);
    }

    /** Move purchase pagination to the next page. */
    nextPurchasePage() {
        this.state.purchasePage = Math.min(this.getPurchasePageCount(), this.state.purchasePage + 1);
    }

    /** Move forecast result pagination to the previous page. */
    previousAnalysisPage() {
        this.state.analysisPage = Math.max(1, this.state.analysisPage - 1);
    }

    /** Move forecast result pagination to the next page. */
    nextAnalysisPage() {
        this.state.analysisPage = Math.min(this.getAnalysisPageCount(), this.state.analysisPage + 1);
    }

    /** Wait for the next animation frame before binding collapse toggles. */
    waitForRender() {
        return new Promise((resolve) => {
            requestAnimationFrame(resolve);
        });
    }
}

ForecastingDashboard.template = "vraja_ai_dashboard_template";

registry.category("actions").add(
    "vraja_ai_dashboard_template",
    ForecastingDashboard,
    {
        force: true,
    }
);
