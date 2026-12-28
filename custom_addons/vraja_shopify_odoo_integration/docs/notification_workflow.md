# Failure notifications (19.0.4.0)

Open Shopify Instance > Notifications & Alerts. Enable alerts, select channels, responsible internal users, external email addresses, optional template, operations (empty means all), attempt threshold, frequency and recovery. The default template is customizable in Odoo. Use the Shopify Failure Alert template model. Configure outgoing mail separately.

Queue, job, discovery, inventory, accounting and wizard boundaries report stable instance + operation + reference identities. The common reporter writes outside the failed operation's savepoint and isolates alert errors from business processing. Existing logs are linked; where none exists, a safe log and log line are created. Errors are categorized and redacted. No raw API request/response or credentials are included in notification content.

The one-minute **Shopify: Deliver failure alerts** cron processes pending eligible alerts. Immediate mode means the next alert cron; attempts mode waits for the configured threshold, final mode applies when the caller reaches its existing terminal failure state, and summary mode aggregates up to 100 pending failures per store per run (recovery and failure separated). The threshold is applied in all modes. The existing transport retries transient read requests; business queues retain their existing retry rules and must be reprocessed as appropriate. Alert attempts are processing attempts, not individual HTTP retries. This release does not add a new autonomous business retry scheduler.

One active alert per operation/reference is updated on subsequent failure. Successful processing resolves it, removes alert-created activities and optionally queues recovery. A subsequent failure starts a new episode. A batch can include distinct failed steps of the same transaction. Notification delivery is independent of sync status. The mail queue sends asynchronously; the alert cron checks sent/exception/cancel states. Use **Retry Delivery** on a failed alert; existing mail is requeued rather than recreated. SMTP success does not guarantee recipient inbox delivery. Activities are linked to alert history; responsible users must be internal and have company access. Use authorized recipients only.

Shopify > Log > Failure Alerts displays history and related logs. Odoo mail server, user permissions, alert cron, and mail queue cron must be tested on staging. The operation selector is instance-wide; per-operation frequency overrides are not implemented.

## Automatic retry (19.0.5.0)
See [Business transaction retry scheduler](retry_scheduler_workflow.md) for policy defaults, lifecycle, safe operation-specific verification, access rules, staging upgrade and current limitations.

## 19.0.6.0 Settlement & bundle features
See [payout settlement workflow](payout_settlement_workflow.md), [Payments configuration](shopify_payments_configuration.md), [clearing and bank reconciliation](clearing_and_bank_reconciliation.md), [dispute management](chargeback_dispute_management.md), [discrepancy reporting](payout_discrepancy_reporting.md), [bundle kit management](bundle_kit_management.md), [bundle stock](bundle_inventory_workflow.md) and [bundle fulfillment](bundle_fulfillment_workflow.md). Upgrade on staging first; no mandatory Manufacturing dependency or automatic posting on existing databases.
