# Phase 3 stabilization — 19.0.3.1

The technical addon name and existing model mappings are preserved.

## Changes
- Partial shipping credits are allocated proportionally to the gross original invoice charge, preserving original account, tax and discount. The remaining gross amount caps multiple shipping refunds. New shipping sale lines retain their Shopify shipping line ID; migrated lines with no reference require a unique original shipping charge. Credit notes still must match Shopify's actual refund total, and complex fixed tax/rounding mismatches are sent to review.
- Cumulative credits cannot exceed original posted invoices. Refund payment posting checks posted credit-note total, partner/company/currency and successful original capture. Credit note creation survives a subsequent refund-payment failure so accounting can review and retry without recreating it.
- Returns resolve actual Shopify fulfillment-line IDs against original fulfillment/picking references. Permitted move quantities and return snapshot are stored; later changes cannot silently overwrite a receipt. Receipt status includes Odoo backorders and compares completed native quantities against authorized quantities. Existing reverse pickings without expected allocation data are reviewed rather than guessed.
- Stock import displays signed difference, preserves tracked stock baseline for inspection, opens native quant review, detects child-bin stock and locks existing quant rows during count application. No synthetic lot/serial assignments.
- Payment posting checks linked payment amount, direction, partner, company and currency. Reconciliation is restricted to related order/refund invoices. Failed policy validation preserves imported transaction data. Nonfinite amounts and overcaptures are rejected.
- Review and failed inbound jobs no longer reset on every scheduled scan. Use Retry or explicit order references to retry.
- Direct nonmanager writes of risk review/fingerprint fields are blocked; authorized approvals require a synchronized assessment.

## Validation
36 standalone mocked and allocation tests pass (29 previous + 7 new). Tests exercise pure helpers, not the Odoo ORM. Live Odoo installation, GraphQL schema checks, accounting posting, webhooks, and native stock flows remain staging acceptance tasks.

## Upgrade and test
1. Backup staging database and filestore. Replace existing addon directory; do not install a second technical addon or delete old mappings.
2. Restart Odoo and upgrade vraja_shopify_odoo_integration to 19.0.3.1. On self-hosted staging use odoo-bin -d STAGING_DB -u vraja_shopify_odoo_integration --stop-after-init; adapt for your deployment. On Odoo.sh use a staging branch and normal upgrade process.
3. Keep automation off initially. Configure a Shopify test store in a test company, holding unknown and high risk, with clearing accounts and explicit gateway/payment authorization.
4. Import a test order with shipping charge 12.00; refund 3.00 and 9.00 separately. Review credits and source shipping line; retry each import and confirm no additional credit note. A further cent must be rejected.
5. Create multiple partial fulfillments; import a return targeting second shipment and confirm exact source. Receive part of return, create native backorder, validate remainder. Verify state stays draft until expected quantities physically done. Cancel remainder and verify review rather than false receipt.
6. Test 1000 capture against invoices of 600 and 400; retry import; verify one linked payment and open credit allocation. Force company/currency/partner mismatch and verify review without posting. Test refund payment with incorrect parent capture; original credit note should remain.
7. Import stock with 100 Odoo and 90 Shopify on-hand, check difference -10. For tracked stock check previous quantities and open manual quant review; do not auto-assign tracking. For mapped parent with child bin stock confirm review. Change remote stock or quant baseline before applying and ensure stale snapshot rejected.
8. Verify scheduled discovery leaves failed/review jobs for explicit retry, unknown risk and unauthorized review changes are blocked, and prior product/order/customer/stock/export/kanban operations still work.

Provider payout/bank settlement, chargebacks, currency conversions outside explicitly matched currency, tracked allocations without actual lot/serial data, and unsupported reverse logistics payloads remain manual or a separate extension. Do not deploy to production until acceptance tests pass.
