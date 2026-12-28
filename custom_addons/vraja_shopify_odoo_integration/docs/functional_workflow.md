# Phase 2 functional workflow
Use the same Shopify application, models, product listing and mapping screens,
Operations wizard, product/customer/order and inventory queues, and transaction
logs. See configuration_guide.md. Import products and customers via existing
GraphQL paths: date/ID selection, queue IDs, detail queries, per-line processing,
mapping first then unique SKU/email, create if needed. Existing multi-store
product and customer mappings preserved; failures can be retried from queues.
Image import remains optional, store-specific and bounded.

New operations: Export / Update Products (details and prices), Export / Update Product Images, Import Shopify Locations, Export Inventory,
Export Fulfillment, Update Tracking. Original product listing export/update
actions also queue GraphQL jobs. Go to Process > GraphQL Outbound Jobs, process
or retry (fulfillment uncertainty requires remote reconciliation). Existing
inventory queue processing now uses live location-specific stock and absolute
inventory mutation. See product_export_workflow.md and inventory_synchronization.md.

Unshipped orders require authorized mapped fulfillment location; partial orders
can be imported as outstanding quantities and draft only. Shipped orders have
separate checkpoint and default historical mode; historical stock/accounting
automation is blocked. Live shipments can use configured workflow and explicit
warehouse-specific route. Actual shipment export requires done customer delivery
and exact remaining fulfillment balance. See fulfillment_workflow.md.

Configure gateway/financial workflow with separate opt-ins for confirm, reserve,
invoice, post, register payment, export fulfillment/tracking. Do not validate
an unshipped order. Resume deferred invoicing from Sale Order Shopify details
or enable accounting cron. See automatic_sales_workflow.md. Use new jobs/logs
to identify individual failures. All functionality requires staging UAT.


## Phase 3 update (19.0.3.0)

Phase 3: Operation wizard → inbound reference jobs → fresh Shopify query → existing sale order/mapping → native Odoo workflow or review. Separate refund and return mappings, risk review before automation, deferred partial invoices and reconciliation, exclusive stock import/export ownership. See phase3_development_summary.md and eight Phase 3 workflow documents.

## Alerts and independent financial/stock workflow
Sync result -> safe log -> centralized alert upsert or recovery -> scheduled notification delivery -> mail outcome / activity history. Refund import -> validate transaction and invoice -> credit note -> post -> register successful refund -> reconcile. Independently, confirmed stock return evidence -> exact delivery and destination mapping -> native return picking -> approval/validation -> actual receipt. Failed phases retain review evidence and can be retried without recreating linked records. Overlap, damaged item routing, uncertain mappings and tracking details require review rather than unconditional automation.

## Automatic retry (19.0.5.0)
See [Business transaction retry scheduler](retry_scheduler_workflow.md) for policy defaults, lifecycle, safe operation-specific verification, access rules, staging upgrade and current limitations.

## 19.0.6.0 Settlement & bundle features
See [payout settlement workflow](payout_settlement_workflow.md), [Payments configuration](shopify_payments_configuration.md), [clearing and bank reconciliation](clearing_and_bank_reconciliation.md), [dispute management](chargeback_dispute_management.md), [discrepancy reporting](payout_discrepancy_reporting.md), [bundle kit management](bundle_kit_management.md), [bundle stock](bundle_inventory_workflow.md) and [bundle fulfillment](bundle_fulfillment_workflow.md). Upgrade on staging first; no mandatory Manufacturing dependency or automatic posting on existing databases.


For version 19.0.6.1 diagnostics, recovery and staging gates, see qa_stabilization_19_0_6_1.md and qa_regression_checklist_19_0_6_1.md.
