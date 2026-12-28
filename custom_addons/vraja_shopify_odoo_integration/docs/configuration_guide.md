# Configuration (Phase 2 staging)
1. Back up existing database and filestore; disable Shopify crons before upgrade.
2. Use canonical shop.myshopify.com URL and existing token, company, warehouse and
   store-specific pricelist. Test Connection; verify all API read/write scopes.
3. Set optional GraphQL batch/page size. New product creation/price export requires
   pricelist. Configure comma-separated Shopify Web and POS publication IDs before
   exporting with publication flags. Use GraphQL publication IDs or numeric suffixes.
4. Import Shopify locations. Enable GraphQL fulfillment only for warehouses
   controlled by Odoo; map alternate outbound route and company. Stock export
   requires distinct opt-in per location, warehouse/stock source, quantity method,
   safety stock. Shared stock must be explicitly authorized.
5. Configure workflow flags for confirmation, reservation, invoice creation, post,
   payment registration and fulfillment/tracking. Existing create_invoice flag
   is preserved but posting/payment now have independent opt-ins. Map gateway and
   financial status to correct journal and workflow. Use clearing, not bank settlement.
6. Shipped orders default Historical (draft, no stock/accounting). Only use Live
   after approving actual physical shipment recording. Previously historical
   orders stay blocked even after switching mode.
7. Enable the new outbound job cron, catalog/customer cron, and deferred invoice
   cron as appropriate. Existing stock and status crons now queue GraphQL tasks;
   automatic inventory preparation requires instance opt-in. Start with small
   manual operations. Inspect logs and jobs after each transaction.


## Phase 3 update (19.0.3.0)

Phase 3: configure instance cancellation/refund/return policies, risk and payment gateway journal/methods; choose inventory ownership direction per mapping. Activate Phase 3 cron only after staging validation. See dedicated Phase 3 documents.

## New instance configuration
- Notifications & Alerts: enabled, email, Odoo notification, activities, responsible users, recipients, template, alert operation tags, threshold, frequency, recovery.
- Refund & Return Workflow: scheduled refunds and returns, credit preparation/posting, payment registration, reconciliation, approval flags, draft return creation, automatic validation/restocking, fallback location, damaged/inspection location.
- Existing gateway refund authorizations remain mandatory; configure journal and outbound payment method. Use explicit Shopify location mapping; default return location is only for manual/draft receiving, not evidence-based automatic refund restocks.
- For automation, activate existing inbound discovery and processing cron jobs. The new alert cron is active by default but alert channels remain disabled until configured. Enable Odoo outgoing email queue and test recipients.

## Automatic retry (19.0.5.0)
See [Business transaction retry scheduler](retry_scheduler_workflow.md) for policy defaults, lifecycle, safe operation-specific verification, access rules, staging upgrade and current limitations.

## 19.0.6.0 Settlement & bundle features
See [payout settlement workflow](payout_settlement_workflow.md), [Payments configuration](shopify_payments_configuration.md), [clearing and bank reconciliation](clearing_and_bank_reconciliation.md), [dispute management](chargeback_dispute_management.md), [discrepancy reporting](payout_discrepancy_reporting.md), [bundle kit management](bundle_kit_management.md), [bundle stock](bundle_inventory_workflow.md) and [bundle fulfillment](bundle_fulfillment_workflow.md). Upgrade on staging first; no mandatory Manufacturing dependency or automatic posting on existing databases.
