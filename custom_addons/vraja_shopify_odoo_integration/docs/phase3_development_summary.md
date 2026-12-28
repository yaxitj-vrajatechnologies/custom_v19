# Phase 3 release candidate — 19.0.3.0
Technical module name is unchanged: vraja_shopify_odoo_integration. All original model names, XML IDs and mapping fields retained. No data deletion or forced migration. New models:
- shopify.graphql.inbound.job: per-store operation, order reference, local order, attempts, state, error and original shopify.log.
- shopify.graphql.sync.checkpoint: unique store + operation, last successful discovery.
- shopify.graphql.refund: unique store/refund, original order, currency/amount/date, remote snapshot, credit notes, transaction mappings, state/error.
- shopify.graphql.return: unique store/return, remote status/name/snapshot, source order, reverse receipt picking links, state/error.
- shopify.graphql.inventory.adjustment: store/location mapping, exact location/product/item, Shopify on-hand/available, Odoo baseline, state/error.
- shopify.graphql.webhook.event: store/event/topic, remote reference; authenticated deduplication without retaining raw webhook payload.
Existing model additions: the instance's cancellation, risk, refund, return, payment and inventory controls; gateway authorizations and journal/method links; sale order cancellation and risk status/approval fields; risk provider data/fingerprint; transaction remote status, parent and imported/payment/refund mappings; location ownership and automatic apply controls; account.move refund mapping and account.move.line source invoice line; stock.picking return mapping.
All new scheduled discovery and processing crons default inactive, and stock/accounting automation is opt-in. Default risk policy holds unknown/high risk. The wizard and inbound menus are extended; the original module name and prior queue paths remain.
## Review / limitations
- Standalone 29 mocked tests pass (18 prior + 11 Phase 3); Python compilation and XML/manifest validation performed. No Odoo 19 runtime or live Shopify test store was provided. This is a staging candidate, not a verified production release.
- Validate actual Shopify API version, GraphQL refund/return/risk/inventory/webhook query schemas and Shopify scope permissions. Webhook topic subscriptions vary by store/app access, including return events. Webhook inventory is event history + scheduled snapshot, not instant quantity mutation.
- Native payment posting, return wizard action and quant adjustment fields require real Odoo 19 runtime tests. Verify Odoo Enterprise accounting/stock and installed localization.
- Full and partial itemized credits supported for exact original mappings; ambiguous, partial shipping charge, tax/discount mismatches, and historical records require manual reconciliation. Amount-only draft requires zero-tax service product. Physical receipts require warehouse validation; provider bank settlement, chargebacks, gift-card liability, FX variance, tracked lots/serials and ambiguous originating shipments not automatically processed.
- Existing REST library and legacy methods remain for backward compatibility. Phase 3 routes use GraphQL reads/mutations; do not delete the REST library without auditing all remaining original callers. Some legacy direct functions may still execute REST if explicitly invoked outside upgraded entry points.
- No new refunds, payments, exports or inventory operations have been run against a real store.


## Stabilization update (19.0.3.1)
See [Phase 3 stabilization](phase3_stabilization.md) for revised partial shipping credits, return allocation, native inventory review, payment safeguards and staging acceptance tests. This update supersedes earlier limitations where explicitly described.
