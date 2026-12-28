# Cancelled orders — Phase 3
Use Shopify Operations > Import Cancelled Orders with an updated date range or numeric order IDs. Process inbound jobs. Automatic discovery requires the store's Auto Cancel option and the Phase 3 discovery/processing crons (or existing instance cancel cron).
- Store + remote order ID is the identity. Existing Odoo order is reused. Unmapped cancelled order is skipped by default; Historical Cancel imports a nonconfirmed historical quotation and cancels it, without deliveries/invoices/payments.
- Cancel Pending Delivery and Cancel Draft Invoice opt in to cancelling outstanding unshipped operations; Cancel Orders allows Odoo sales cancellation only if existing completed stock and posted accounting are absent. Completed shipments, posted invoices, and posted payments are retained. Cancellation of partially delivered orders remains review.
- Cancel Refunds enqueues a separate refund operation, not a money movement.
- A cancellation is recorded in graphql_cancel_state, graphql_cancelled_at and graphql_cancel_reason. Review warnings appear on inbound jobs/logs. Never automatically reverse a completed shipment or issue a refund to Shopify.
