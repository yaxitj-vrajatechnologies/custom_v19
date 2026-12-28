# Location-wise inventory synchronization
Import Shopify locations via the existing Operations wizard. Existing warehouse
mappings are preserved. For every location, explicitly enable GraphQL stock
export, select exactly one warehouse (or a specific internal location within
that warehouse), select free/on-hand/forecast quantity, and set safety stock.
Default free stock excludes reservations; forecast includes incoming quantities
and must be specifically selected. Existing fixed/percentage stock allocation
is applied after safety stock and quantity is floored at zero/integer.

Shared or overlapping Odoo source locations are rejected unless explicit stock
sharing enabled for the instance. Sharing may oversell; configure stock policy
or separate stock locations. Multiple source warehouse aggregation is blocked.
Do not use Odoo-to-Shopify and Shopify-to-Odoo inventory automation simultaneously.

Manual: Operations > Export Inventory, optional product/location filters.
Scheduled: enable instance Automatic Inventory, review old inventory preparation
and processing cron. Scheduled prep uses a rotating catalog ID cursor with
bounded batch size. Existing inventory queue lines are used; live stock is
recalculated at execution, not from stale stored quantity. Mapping recovered
from Shopify variant when inventory item ID missing.

Read available quantity at exact inventory item/location; activate if needed;
skip unchanged updates; then inventorySetQuantities with compareQuantity and
idempotency directive on current API versions. Re-read current quantity on retry.
No relative stock adjustment is applied. Validate API schema on a live test shop.


## Phase 3 update (19.0.3.0)

Phase 3 location ownership prohibits simultaneous imports/exports on overlapping stock paths. See inventory_import_workflow.md.
