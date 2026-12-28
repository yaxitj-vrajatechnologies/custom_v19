# Phase 2 technical architecture
Existing models, tables, ID fields, XML IDs, menus and queue structures retained.
New independent client and query helpers under graphql/ use canonical host, token
header, timeout, cost and cursor handling. All new resource operations use the
shared GraphQL transport; staged file upload uses Shopify-signed URL and OAuth
token exchange retains its existing protocol.

## New/extended models and fields
Phase 1 fields remain: instance API version/page size, product/customer import
flags, partial/test order flags, separate shipped checkpoint; listing handle/status/
vendor, item price/compare-at/barcode, customer mapping, log links, order total/
review flag. See original code for field help.

| Model | Phase 2 fields |
|---|---|
| shopify.instance.integration | graphql_outbound_batch, graphql_share_stock, graphql_auto_inventory, graphql_last_inventory_item, graphql_shipped_mode, graphql_web_publication_ids, graphql_pos_publication_ids |
| shopify.location | graphql_export_enabled, graphql_inventory_source, graphql_safety_stock, graphql_fulfillment_enabled, graphql_route_id |
| shopify.product.image | graphql_media_id |
| shopify.graphql.outbound.job (new) | instance_id/company_id, operation, listing_id/picking_id, set_price/set_images/publish, state, attempts/error, log_id |
| order.workflow.automation | graphql_reserve_stock, graphql_post_invoice, graphql_register_payment, graphql_export_fulfillment, graphql_export_tracking |
| sale.order | graphql_managed_order, graphql_historical_shipment, graphql_shipped_origin, graphql_shipment_data, graphql_workflow_complete |
| sale.order.line | graphql_origin_fulfillment_id |
| stock.picking | graphql_imported_shipment, graphql_tracking_signature |
| shopify.order.payment.transactions | graphql_payment_id, graphql_transaction_state, graphql_currency_id, graphql_transaction_kind, graphql_processed_at |
| shopify.operations | graphql_template_ids, graphql_listing_ids, graphql_location_ids, graphql_picking_ids, extended operations |
| export.product.to.shopify | graphql_update_details |

## Methods / entry points
- graphql/outbound.py: SKU lookup, deterministic handle lookup, typed mutation
  responses, inventory available compare-and-set, actual fulfillment detail.
- Listing._graphql_export: resolve remote, create or non-destructive variant/
  metadata/price update, refresh references, publish and stage/link media.
- OutboundJob.enqueue/action_process/action_retry: persistent pending/failed/
  review/completed state, instance lock and record savepoints.
- Instance._graphql_queue_inventory and InventoryQueue.export_inventory_from_odoo_to_shopify:
  prepare rotating queues, recalculate live stock, process each line.
- SaleLine._prepare_procurement_values: mapped warehouse/route; Picking._action_done:
  queue actual validated shipments; _graphql_send_shipment verifies remaining
  Shopify fulfillment order IDs/line IDs and quantities.
- Order queue _enqueue/_process: shipped/unshipped checkpoint segregation,
  current record data; _graphql_import_order distinguishes historical/live.
- SaleOrder._graphql_apply_workflow and helpers: guarded Odoo confirmation,
  delivery/invoice/posting/payment; manual retry and deferred invoice processing.
- New cron_graphql_outbound (5min) and cron_graphql_accounting (10min), inactive by
  default. Existing crons and Phase 1 cron IDs preserved. Existing cleanup cron
  now retains all queues and logs; administrator must define retention policy.

## Compatibility and security
No schema deletions or renames. ORM defaults initialize new fields. Existing
customer mapping table populates lazily. Company rules added for outbound and
location/inventory/gateway records. Remote credentials avoided in new logs.
Existing legacy functions not fully migrated or security-refactored. Ensure
privacy controls for queue source payloads and historical chatter; rotate exposed
tokens. Advisory locks serialize new operations per store. External mutations are
not transactional with Odoo; deterministic recovery and comparison mitigate but
do not eliminate ambiguity. Fulfillment review jobs require human reconciliation.


## Phase 3 update (19.0.3.0)

Phase 3 components: graphql/inbound.py and the matching model files in models/ (see model_file_mapping.tsv). wizard/shopify_operations.py implements the existing wizard. Existing instance lock plus company inventory lock protect concurrent operations. New per-store models and field descriptions are in phase3_development_summary.md; method docstrings provide API contracts.

## Model-oriented structure update (19.0.3.2)
See [model_file_structure.md](model_file_structure.md) and model_file_mapping.tsv for the current source layout.

## Notification and refund/return additions
- shopify.failure.alert: durable instance/company operation/reference identity, attempts, category, log, recovery and delivery flags; mail thread/activity mixin. shopify.alert.operation: selectable operation catalog.
- graphql/alerts.py: common reporting and redaction utility. data/mail_template.xml: customizable template. cron_shopify_failure_alert: asynchronous dispatch and mail state monitoring.
- Existing shopify.instance.integration, shopify.graphql.refund, shopify.graphql.return, payment transaction, and queue models are extended in their canonical model files. Refund stages separate creation/posting/payment/reconciliation/physical restock. Return mapping records refund-derived receipts and evidence/target/validation phase.
- Company rules on alert history and existing financial/stock mappings, advisory store lock, unique alert and transaction identities, native stock returned-move quantity cap, cross-source overlap review. Existing model names/XML IDs remain. One file per technical model.

## Automatic retry (19.0.5.0)
See [Business transaction retry scheduler](retry_scheduler_workflow.md) for policy defaults, lifecycle, safe operation-specific verification, access rules, staging upgrade and current limitations.

## 19.0.6.0 Settlement & bundle features
See [payout settlement workflow](payout_settlement_workflow.md), [Payments configuration](shopify_payments_configuration.md), [clearing and bank reconciliation](clearing_and_bank_reconciliation.md), [dispute management](chargeback_dispute_management.md), [discrepancy reporting](payout_discrepancy_reporting.md), [bundle kit management](bundle_kit_management.md), [bundle stock](bundle_inventory_workflow.md) and [bundle fulfillment](bundle_fulfillment_workflow.md). Upgrade on staging first; no mandatory Manufacturing dependency or automatic posting on existing databases.
