# GraphQL API reference
Default API release 2026-10, configurable. Endpoint and authorization unchanged:
https://{shop}.myshopify.com/admin/api/{version}/graphql.json with access-token
header. Confirm API compatibility on a live test instance.

## Queries
shop/currentAppInstallation, products/product/variants/media, customers/customer/
addressesV2, orders/order/lineItems/shippingLines/fulfillmentOrders/
fulfillmentOrder/lineItems, order.transactions(first:100), order.fulfillments/
fulfillment/fulfillmentLineItems, locations, productVariants SKU search,
productByIdentifier(handle), inventoryItem/inventoryLevel, productVariant/media.
Connections follow cursor pagination. Transactions are a bounded list; at 100
records automation blocks. Top-level errors/partial data abort reads.

## Mutations
productSet (create/recovery handle), productUpdate (metadata/media), productOptionUpdate
(add values only), productVariantsBulkCreate/BulkUpdate, stagedUploadsCreate,
productVariantAppendMedia, publishablePublish/Unpublish, inventoryActivate,
inventorySetQuantities (absolute, compareQuantity, @idempotent for 2026-04+),
fulfillmentCreate, fulfillmentTrackingInfoUpdate. Mutation payload userErrors
are detected; timeout is not blindly replayed. Verify names/types against live
Shopify schema as API version may require adjustment.

## Scopes to review
read/write_products, read_customers and approved protected customer data,
read_orders and read_all_orders if approved, read_locations, read/write_inventory,
read/write_merchant_managed_fulfillment_orders and applicable
assigned/third_party fulfillment order permissions, read/write_publications,
read/write_files as applicable. App must be authorized for each fulfillment location.
Token grant remains original OAuth flow; bundled legacy REST operations outside
Phase 2 need their original permissions until fully migrated.


## Phase 3 update (19.0.3.0)

Phase 3 queries: order financial/cancel summary, orders paymentGatewayNames/transactions, order refunds + refundLineItems/refundShippingLines/transactions, order returns + returnLineItems/reverseFulfillmentOrders, order risk recommendation/assessments/facts, location inventoryLevels and inventoryItem inventoryLevel quantities(on_hand, available). Webhook subscription query and create mutation use topic and URI. Required scopes may include read_orders, read_all_orders (approved for older than 60 days), protected customer-data approval, read_returns, read_inventory, read_locations, read_products, and appropriate fulfillment scopes for linked fulfillment data. Verify exact schema and subscriptions on configured API version; no live schema verification.

## Automatic retry (19.0.5.0)
See [Business transaction retry scheduler](retry_scheduler_workflow.md) for policy defaults, lifecycle, safe operation-specific verification, access rules, staging upgrade and current limitations.

## 19.0.6.0 Settlement & bundle features
See [payout settlement workflow](payout_settlement_workflow.md), [Payments configuration](shopify_payments_configuration.md), [clearing and bank reconciliation](clearing_and_bank_reconciliation.md), [dispute management](chargeback_dispute_management.md), [discrepancy reporting](payout_discrepancy_reporting.md), [bundle kit management](bundle_kit_management.md), [bundle stock](bundle_inventory_workflow.md) and [bundle fulfillment](bundle_fulfillment_workflow.md). Upgrade on staging first; no mandatory Manufacturing dependency or automatic posting on existing databases.
