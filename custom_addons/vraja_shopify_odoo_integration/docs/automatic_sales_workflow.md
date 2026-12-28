# Automatic sales workflow
Configure existing payment gateway/financial status → workflow mapping and
company. Workflows can separately enable confirmation, reservation, invoice
creation, invoice posting, payment registration, fulfillment/tracking export,
and shipped delivery validation. Multiple gateways may use different journals
provided their order automation flags agree.

Unshipped: never validate stock before shipping. Confirm only when no warnings
and Shopify total matches Odoo. Product invoicing policy controls invoiceability.
Delivered-quantity orders can resume via manual action or opt-in deferred invoice
cron after delivery. Invoicing uses remaining invoiceable quantities; exact
one-invoice total comparison required before posting or registration.

Shipped: historical mode creates draft, does not confirm, reserve, move stock or
create accounting transactions and remains historical permanently. Live mode is
explicit. Only fully reserved, untracked, Shopify-origin exact customer delivery
moves can be automatically validated with standard Odoo checks. Serial/lot,
backorder wizards, stock shortages or missing mappings require manual intervention.

Payments: only SUCCESS SALE/CAPTURE, not authorization, pending, failed, void or
refund. Map each gateway to an appropriate company clearing journal with one
inbound method. Compare currency, invoice residual, existing transaction
reference; persist created Odoo payment on original transaction model. Do not
register again if mapping exists. Legacy mapping without linked payment requires
manual verification; no blind duplicate. Gift cards/store credit, refunds,
multiple invoices, disputed/mixed-currency amounts and truncated transactions
require manual review. Customer payments in clearing are not deposits in bank.

No previous orders are automatically enrolled in the new Phase 2 accounting cron.
All automatic configurations are off until enabled; test with dummy journals,
test products and nonproduction stock before activating.


## Phase 3 update (19.0.3.0)

Phase 3 risk gates and partial invoices supersede prior single-invoice rules. See order_risk_analysis.md, partial_invoice_workflow.md and payment_reconciliation.md.
