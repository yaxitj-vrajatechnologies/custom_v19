# Odoo 19 upgrade guide — Phase 2
1. Stop Shopify cron/workers on staging. Back up database and filestore, and retain
   the original and Phase 1 addon ZIPs. Record counts and IDs of mappings,
   instances, product/customer/order/queue records and previous transactions.
2. Replace the addon directory with the ZIP's `vraja_shopify_odoo_integration`.
   Do not rename the technical addon. Restart and update apps list, then run:
   `odoo-bin -d STAGING_DB -u vraja_shopify_odoo_integration --stop-after-init`.
   Use the actual deployment configuration, addons path and service user.
3. Verify new ORM fields/constraints, views and ACLs; no destructive migration
   scripts. Existing credential fields/record IDs remain. The Odoo product image
   kanban uses an image widget; reload browser assets/hard refresh after upgrade.
4. New location authorization and inventory export opt-ins must be configured.
   New workflow flags for posting, payment, shipping/tracking are off by default.
   Historical mode defaults safe. Existing workflow create_invoice is retained.
   Review separate shipped checkpoint, previously queued records and old REST crons.
5. Re-enable only selected staged jobs, verify each scenario in testing_checklist.md.
   Validate GraphQL API schema/scopes, all warehouses, account taxes and journals.
6. No live Odoo install/upgrade test performed in this environment; do not publish
   to Apps Store yet. Rollback requires database/filestore + original source
   together and reconciliation of any external Shopify writes. Bundled REST
   remains necessary for non-migrated operations (stock import, cancellation/
   refund and webhook registration); do not delete the library.


## Phase 3 update (19.0.3.0)

Phase 3 staging: backup database and filestore; replace same addon directory, restart Odoo and run -u vraja_shopify_odoo_integration -d STAGING_DB --stop-after-init on the test database (adapt command for Odoo.sh). Review existing payment mappings before enabling registration; default risk policy holds unknown risk. Configure ownership, accounting and refund/return policies. Keep crons inactive while testing. Roll back through backup, not by reinstalling older code over upgraded schema.


## Stabilization update (19.0.3.1)
See [Phase 3 stabilization](phase3_stabilization.md) for revised partial shipping credits, return allocation, native inventory review, payment safeguards and staging acceptance tests. This update supersedes earlier limitations where explicitly described.

## Model-oriented structure update (19.0.3.2)
See [model_file_structure.md](model_file_structure.md) for model-based filenames, preservation of inheritance chains and upgrade steps.

## Upgrade 19.0.3.2 -> 19.0.4.0
Back up database and filestore. Deploy the same technical addon directory; update Apps list and upgrade on a staging database first. Existing flags/mappings are preserved, and new alert and automatic validation/restock switches default off. Refund reconciliation defaults on to preserve prior behavior. Return approval defaults on. New stage values initially pending; refresh existing records to derive their state through native mappings. Review existing manual or legacy refunds/returns before enabling new stock automation. Configure mail server, channels, operation filter, responsible users, warehouse mapping and gateway permissions. Activate business cron jobs only when ready. Validate API query fields against the configured Shopify version and test each scenario in testing_checklist.md before production.

## Automatic retry (19.0.5.0)
See [Business transaction retry scheduler](retry_scheduler_workflow.md) for policy defaults, lifecycle, safe operation-specific verification, access rules, staging upgrade and current limitations.

## 19.0.6.0 Settlement & bundle features
See [payout settlement workflow](payout_settlement_workflow.md), [Payments configuration](shopify_payments_configuration.md), [clearing and bank reconciliation](clearing_and_bank_reconciliation.md), [dispute management](chargeback_dispute_management.md), [discrepancy reporting](payout_discrepancy_reporting.md), [bundle kit management](bundle_kit_management.md), [bundle stock](bundle_inventory_workflow.md) and [bundle fulfillment](bundle_fulfillment_workflow.md). Upgrade on staging first; no mandatory Manufacturing dependency or automatic posting on existing databases.
