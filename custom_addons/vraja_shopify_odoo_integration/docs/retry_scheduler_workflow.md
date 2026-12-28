# Business transaction retry scheduler — 19.0.5.0

## Activation
Upgrade on a staging Odoo 19 database first. Open Shopify Connector > Configuration > Instance > Automatic Retry. Automatic retry defaults to OFF (no historical backfill). A failed transaction encountered after upgrade is tracked even when automatic retry is disabled; select it explicitly to retry. Enable only the operations you have tested. Empty operation selection means all integrated operations. The existing business operation permissions, workflow toggles, inventory ownership and mappings remain authoritative.

Defaults: five additional automatic attempts; exponential backoff, initial 5 minutes, maximum 60 minutes, multiplier 2, bounded 0–20% jitter (disable for deterministic intervals), batch 50/store, connectivity check 5 minutes, auto recovery enabled, expired claim 30 minutes, final exhaustion alerts enabled. Fixed interval uses the initial delay. Without jitter, exponential delays are 5/10/20/40/60 minutes. Shopify Retry-After can exceed the configured maximum; it is a minimum, not a cap. A minute-resolution cron means actual execution may occur later.

## Lifecycle
```mermaid
flowchart TD
  A[Existing operation fails] --> B[Classify and record failure]
  B --> C{Temporary / uncertain?}
  C -->|Temporary| D[Schedule due time]
  C -->|Uncertain| E[Remote verification due]
  C -->|Permanent| F[Manual correction]
  D --> G[Store available and budget remains]
  E --> G
  G --> H[Persist claim and attempt]
  H --> I[Reuse original processor or verify remote state]
  I -->|Success| J[Recovered and notify]
  I -->|Failure| B
  I -->|Ambiguous| F
  G -->|Limit reached| K[Exhausted]
  F -->|Operator queues| G
```
* Automatic attempts count business executions/verification, not HTTP read retries or health probes. Manual attempts are counted independently. A new cycle requires an administrator; history is preserved. Cancel stops scheduled work without deleting it.
* Connection states are Available, Unavailable, Throttled, Authorization required. A temporary connection/throttle failure pauses the instance and a read-only shop ID probe reopens it. Authorization needs correction and Check connection. Other stores have independent locks and queues. Health probes do not reset budgets.
* Shopify Connector > Log > Business Retries: search by store/operation/reference, inspect original model/ID/log and attempt history, select records and Action > Queue selected retries. Completed, processing and already queued records are skipped. Authorized manual retries can run after automatic exhaustion; an administrator resets the budget only when starting a new automatic cycle. Failed original queue lines offer Retry. Existing inbound/outbound Retry buttons queue work.
* Cron owns committed claims and uses the original per-store transaction advisory lock; expired outbound claims require remote verification. Outbound UI requests are now queued instead of sending synchronously. The Dispatch requested outbound jobs job (one minute) executes requested original outbound jobs even when the retry option is off; the previous outbound cron retains its existing enablement and requests ordinary pending jobs.

## Safety and operation coverage

| Operation | Retry strategy |
|---|---|
| Product, customer, shipped/unshipped sales order import | Re-fetch current authoritative data; existing product/customer/order mapping and savepoints are reused. |
| Sales workflow and accounting | Resume original order with existing invoice/payment checks; no reimport; workflow review remains manual where required. |
| Cancellation, refund, return, risk, payment/reconciliation inbound jobs | Re-fetch current order under original inbound job; existing financial and physical-return identities and approvals remain enforced. Warnings without typed temporary error stay in review. |
| Stock export | Recalculate live Odoo stock; query Shopify quantity, compare-and-set absolute quantity, no mutation when equal. Unknown response is verified by current quantity before writing. Not a replay of a relative stock adjustment. |
| Shopify-to-Odoo inventory count | Verify mapping, fresh remote count, original local quantity, reservations and quant lock. Stale count remains manual. |
| Product/metadata/price/media/publish | Before first mutation, temporary errors may auto-retry. When a remote mutation may have been sent, read by mapped ID or exact deterministic export marker and repair variant mappings only if unambiguous; review remaining fields manually. |
| Fulfillment | When previously sent, verify unique remote ID or exact line quantities, location and tracking, and ensure no other local delivery owns it. Repair link if proven. Otherwise manual reconciliation; never blind resubmit. |
| Tracking | Verify mapped fulfillment and exact non-empty tracking; if different, manual review. |

## Security and audit
New persistent models shopify.retry.record and shopify.retry.attempt (model-matching filenames). Unique store/target/operation identity. Company rules on both records; users may read their allowed companies. Metadata changes are server-controlled and queue actions verify target write access. Administrator alone may reset. Store configuration follows existing instance access rights. Attempt history records event/time/user/cycle/count/result. Avoid tokens and raw payload in messages. Existing alerts are reused and include retry counts/next due in the summary.

## Limitations and staging gate
This is a development candidate, not certified production-ready. Discovery/fetch before an individual target exists, OAuth token acquisition, gateway discovery and inbound webhook receipt are not independently persisted by the business retry model; existing schedules/alerts still handle those. Product verification does not automatically replay or determine every missing metadata/media/price/publication step. A review is deliberately safer than duplicate mutation. Return/refund/accounting warning classifications are conservative; an operation that returns an untyped warning requires manual correction. Business retry scheduler integration, rights, multi-company, cron transaction handling, crash recovery, and genuine Shopify mutations must be validated in Odoo 19 and a development Shopify store before production. No live tests were run in this workspace.

After unique product identity repair, an administrator can review the Shopify product and explicitly select **Resume verified product** in the retry form. This re-enters the existing mapped product export, not a new product creation. The operator must review partial price, media, or publication changes first; automatic step-level verification for those fields is not supplied.


## 19.0.6.1 manual recovery

An exhausted automatic budget no longer blocks authorized manual queue requests. Manual retries preserve automatic counters and uncertainty verification. If automatic retry is disabled, a stale stored circuit status no longer blocks manual dispatch. Enabling automatic retry still respects circuit health and throttling delays. See qa_stabilization_19_0_6_1.md for diagnostics and safe deletion rules.
