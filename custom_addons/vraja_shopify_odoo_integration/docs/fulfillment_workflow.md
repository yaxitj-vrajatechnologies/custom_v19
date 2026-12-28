# Fulfillment and tracking
For each Shopify location, configure the correct Odoo warehouse and enable
Odoo fulfillment authorization. For alternate warehouses, choose a valid
outbound route. GraphQL unshipped import reads fulfillment order line IDs and
remaining quantities, and line procurement passes warehouse and explicit route.
Validate actual delivery routing and reservations in Odoo staging before use.

```mermaid
flowchart LR
  A[Shopify fulfillment orders] --> B[Location / route mapping]
  B --> C[Odoo sale lines and warehouse deliveries]
  C --> D[Standard stock validation]
  D --> E[Outbound job]
  E --> F[Compare current remaining quantities]
  F --> G[fulfillmentCreate]
  G --> H[Save fulfillment ID and tracking]
  F --> I[Manual review if mismatch]
```

Outbound export requires workflow fulfillment flag, customer-bound completed
picking, matching store/company/location/warehouse and exact fulfillment order/
line mapping. Quantities exclude previous successful exports, compare expected
balance to remote remaining; mismatches stop instead of blindly fulfilling.
One location per picking. Completed pickings enqueue outbound jobs, and existing
status cron is a fallback. Enable separate outbound job processor. Tracking can
be sent with shipment and later changed using existing fulfillment ID. Hashed
last tracking state prevents repeated identical scheduled updates. No automated
fulfillment order move or external provider handoff. Imported shipment origin
prevents export back to Shopify.

Fully shipped orders use the original shipped-order wizard/queue with separate
incremental checkpoint; retrieve actual shipment quantities, location and tracking.
Historical mode (default) creates draft without stock/accounting. Live mode
requires explicit workflow/stock configuration. Existing sales orders are not
duplicated; only exactly linked pickings have tracking updated. Partially shipped
orders follow Phase 1 draft-only outstanding quantity behavior. Verify complex
multi-warehouse routes, multi-step pickings, partial and external locations in UAT.


## Phase 3 update (19.0.3.0)

Phase 3 blocks fulfillment export for risk-review or cancelled orders; returns are independent and must use real warehouse receipt. See return_management.md.
