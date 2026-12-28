# Phase 2 completion report — development candidate

## Implemented in source
- Odoo 19 product image kanban: replace obsolete kanban_image() JS template helper
  with field widget="image"; preserve original XML ID and remove undefined message
  reference/unused binary-size badge. Runtime visual verification still required.
- Outbound product create via deterministic handle/productSet; SKU and existing
  mapping recovery; non-destructive metadata, price, variant and media updates;
  explicit Shopify channel publication IDs; original export/update wizards routed
  to persistent outbound jobs.
- Location GraphQL import and per-location inventory export using live Odoo stock,
  compare-and-set and inventory idempotency directive for 2026-04+.
- Shipped orders now use existing GraphQL queue with separate checkpoint; fetch
  actual fulfillment lines/tracking and transactions, preserve historical orders
  as draft by default. Multi-warehouse line procurement uses authorized mapped
  warehouse and explicit alternate route.
- New fulfillment and tracking mutations, actual delivered quantities, expected
  outstanding balance check, persistent jobs, opt-in workflow flags and origin
  controls. Existing shipment actions and status cron route through GraphQL.
- Guarded invoice creation, optional posting, successful SALE/CAPTURE payment via
  mapped clearing journal with transaction reference, stock validation for
  eligible live shipped/untracked orders only, manual resume and deferred cron.
- New outbound job list/form and inherited configuration/wizard views.
- Original model names, fields, views and XML IDs retained. Old queue records
  retained; no destructive migration. Inventory location/fulfillment permissions,
  payment automation, new scheduled actions and historical shipment mode have
  conservative defaults and require configuration.

## Modified source
Also corrected Phase 1 inherited view manifest load order so the base instance view is loaded first.
__manifest__.py (19.0.2.0), models/__init__.py, wizard/__init__.py,
graphql/imports.py, graphql/queue_helpers.py, model-specific files under models/,
security/ir.model.access.csv, security/ir_rule.xml,
views/shopify_product_image.xml, wizard/shopify_operations.xml.

## New source
graphql/outbound.py; model-specific product, inventory, fulfillment and accounting files under models/;
wizard/shopify_operations.py and model-specific views;
data/ir_cron.xml; tests/test_graphql_outbound.py.

## Executed tests
18/18 mocked Python transport/outbound tests, Python AST, XML parse, manifest file
presence, source check for removed kanban_image, archive integrity. No real Odoo
or Shopify API test; no schema validation. These are developer checks only.

## Known gaps / decisions
- Product option count limited to 3, variant batch capped at 100; incompatible
  existing option restructuring fails safely. Image uploads accept PNG/JPEG only;
  replaced media is retained (no implicit deletion), and asynchronous processing
  may need a later retry. Merchant/custom publication IDs must be configured.
- Stock sharing blocked unless explicitly enabled; quantity comparison is not
  allocation/reservation across stores. Multi-source aggregation is intentionally
  blocked; one mapped warehouse per location. Inventory API directive/schema
  must be validated against the configured release.
- Multi-warehouse procurement routing implemented but untested. Distinct routes
  and delivery pickings depend on Odoo configuration; one Shopify location per
  outbound picking. Mixed warehouses/routes, dropship, third-party fulfillment,
  reassignment, holds, fulfillment moves and advanced 3PL scenarios require
  validation or manual review. Partial orders remain draft-only for financial
  reconciliation; shipped import is fully fulfilled only. Existing orders
  receive matching tracking metadata, not automatic stock/accounting changes.
- Historical shipped orders remain draft and are permanently blocked from
  automated stock/accounting even if the store later changes mode.
- Order workflow requires exact currency-rounded total. Partial invoices,
  refunds, duties, mixed currencies, store-credit/gift-card liabilities,
  ambiguous existing payments, multi-method journals, and transaction lists
  possibly truncated at 100 require manual review. Payment recording is not
  bank settlement. Invoice and delivery automation are opt-in and require
  appropriate user/journal/route permissions. No forced stock validation.
- Legacy cancellation/refund, stock import and webhook registration remain
  REST-dependent. Original internal helpers retained to protect compatibility;
  not every original method has been migrated or rewritten. GraphQL code
  uses the shared transport; staged file upload and token request are separate.
- New GraphQL mutations and API field names are not live-verified. The candidate
  does not satisfy the prompt's requirement for completed end-to-end testing.
- Review legacy logs/chatter, public image route, and existing webhook/accounting
  security before production. Existing credentials/records are not altered here.

Recommendation: deploy only to an isolated Odoo 19 staging database and
Shopify test store, configure new flags, complete testing_checklist.md, and
resolve gaps before publishing the addon as an App Store replacement.


## Phase 3 update (19.0.3.0)

Phase 3 supersedes older missing-feature notes. See phase3_development_summary.md for complete release candidate status and limitations.
