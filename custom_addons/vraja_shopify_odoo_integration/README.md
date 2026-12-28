# Vraja Shopify Odoo Integration — GraphQL Phase 2 development candidate

Technical module: `vraja_shopify_odoo_integration` | Odoo 19 | Version: 19.0.2.0

Phase 2 extends the supplied Phase 1 development version in the same addon.
The existing product image kanban now uses Odoo's image field widget instead of
the obsolete kanban_image helper. The new GraphQL paths cover product export/update,
price/media synchronization, location-specific stock export, shipped imports,
fulfillment/tracking, and guarded workflow/accounting automation.

**Staging only:** no Odoo 19 runtime or Shopify test shop was available in this
environment. Eighteen mocked standalone tests and static source checks pass.
No fresh installation, database upgrade, view rendering, Shopify API schema,
stock route, or accounting end-to-end tests were executed. Do not publish this
candidate on the Apps Store before completing acceptance tests.

See [Phase 2 summary](docs/development_summary.md),
[Functional workflow](docs/functional_workflow.md),
[Technical architecture](docs/technical_architecture.md),
[API reference](docs/graphql_api_reference.md),
[Configuration](docs/configuration_guide.md),
[Product export](docs/product_export_workflow.md),
[Inventory](docs/inventory_synchronization.md),
[Fulfillment](docs/fulfillment_workflow.md),
[Automatic sales workflow](docs/automatic_sales_workflow.md),
[Upgrade](docs/upgrade_guide.md) and [Testing](docs/testing_checklist.md).

Legacy REST-dependent code is still retained for operations outside Phase 2
(e.g., stock import, cancellation/refund and webhook registration), and any
original direct helper calls not routed through the new wizard/cron entry points.
Do not remove the bundled library until those paths are migrated and tested.

## Model-oriented source structure (19.0.3.2)
All Odoo models and wizards are organized by their technical model names, replacing dots with underscores. See docs/model_file_structure.md and docs/model_file_mapping.tsv.

### 19.0.4.0
Instance-level failure alert configuration and history, email/inbox/activity channels, deduplication and recovery, separate refund accounting phases, and guarded automatic return validation based on explicit restock evidence. See docs/notification_workflow.md, refund_management.md, return_management.md and upgrade_guide.md. Staging validation is required before live operation.

### 19.0.5.0: business retry scheduler
See [retry scheduler workflow](docs/retry_scheduler_workflow.md) and the consolidated [testing checklist](docs/testing_checklist.md). Automatic retry is opt-in. This build has standalone mocked test coverage; stage-test Odoo and Shopify integration before production.

### 19.0.6.0: Shopify Payments settlement and native bundle management
See docs/payout_settlement_workflow.md, docs/bundle_kit_management.md, and the consolidated testing checklist. Read-only import and accounting approvals are opt-in. This development candidate requires Odoo 19 + Shopify staging validation; unsupported split/FX/bank/dispute and custom bundle cases are explicitly held for review.
