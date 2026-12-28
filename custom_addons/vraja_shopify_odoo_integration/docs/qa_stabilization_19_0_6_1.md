# Shopify Odoo 19 stabilization review — 19.0.6.1 QA candidate

This build implements source-confirmed corrections and diagnostic instrumentation against the supplied QA prompt. It is a staging candidate, not a production-certified release. Baseline: 19.0.6.0 QA Revision 2. Technical module name is unchanged.

## Validation boundary

72 standalone tests passed; the Odoo test module was skipped because Odoo is not installed (73 unittest entries, one skip). Four ORM tests are supplied for Odoo execution. Python compilation and XML parsing pass. No Odoo database installation/upgrade, concurrent-worker exercise, Shopify test-store request or selected-version schema introspection was performed. Reported production symptoms were not reproduced live. The specific changes below must not be read as certification that all 12 defects are resolved.

## Findings and corrections

### Bug 01 — Failed order re-import

**Finding:** Discovery used only the advanced remote update window; failed retry-owned lines were skipped by normal processing.

**Change:** Manual wizard imports include up to 200 retained failed references; pending failed lines are reused and queued. Existing orders keep their identity and queue pending workflow recovery.

**Files:** graphql/queue_helpers.py; models/sale_order.py

**Validation:** Source review; mixed-batch and real workflow recovery pending.

### Bug 02 — Import/export retry

**Finding:** action_queue explicitly excluded exhausted records; a stale disabled circuit could block dispatch.

**Change:** Authorized manual queue ignores automatic exhaustion; disabled retry circuit no longer blocks manual dispatch. Re-enqueue of failed outbound work queues existing retry records. Uncertain writes still require remote verification.

**Files:** models/shopify_retry_record.py; models/shopify_graphql_outbound_job.py

**Validation:** Existing mocked retry tests pass; new ORM exhaustion case added, not executed.

### Bug 03 — Deleted failed batches

**Finding:** Order parents could leave orphaned lines; pending orphan lines blocked discovery. Product/inventory deletion lacked the new common effect guard.

**Change:** Reattach eligible orphan lines during explicit/manual discovery. Guard deletion of completed/claimed/uncertain or business-linked work; preserve retry history and logs. Purely failed effect-free batches can be deleted.

**Files:** graphql/recovery.py; queue/job model files

**Validation:** ORM deletion cases added, not executed. No blanket historical reset.

### Bug 04 — Technical queue labels

**Finding:** GraphQL discovery stored only IDs and used the ID for name.

**Change:** Fetch order name/product title during discovery; preserve stable identifier fields. Refresh labels on processing; existing labels are corrected when refetched.

**Files:** graphql/imports.py; graphql/queue_helpers.py

**Validation:** Mocked named order discovery passes. UI rendering pending.

### Bug 05 — Sales order reference

**Finding:** GraphQL order create values omitted name, so Odoo allocated its internal sequence.

**Change:** New imported orders receive the exact Shopify name. Existing orders are not renamed. Instance+remote ID remains duplicate identity.

**Files:** models/sale_order.py

**Validation:** Source review only. Multi-store/custom name-constraint test pending; conflicting custom constraints fail for review rather than silently rename.

### Bug 06 — Redundant wizard operations

**Finding:** The selection exposed metadata and price updates alongside unified product export.

**Change:** Remove duplicate selectable options; keep shared dispatch and historical outbound job values. Upgrade normalizes obsolete transient wizard values. Image export label now states its direction.

**Files:** wizard/shopify_operations.py; migrations/19.0.6.1/pre-migration.py

**Validation:** Selection/source checks pass; fresh install/upgrade and price export pending.

### Bug 07 — Images and stuck image jobs

**Finding:** The image loop stopped at the first invalid image; outbound failed-job re-enqueue did not request retry. Actual reported remote API failure is not reproduced.

**Change:** Continue eligible sibling images on local GraphQLError; retain content-marker deduplication and association checks. Audit staged upload/download metadata and GraphQL media calls. Uncertain writes remain verification-gated.

**Files:** models/shopify_product_listing.py; graphql/model_helpers.py; outbound job model

**Validation:** Source review and transport tests only. Live staged upload, asynchronous media and partial-image acceptance remain open.

### Bug 08 — Partial inventory export

**Finding:** The common client discarded userErrors details; missing levels were activated without a distinct activation opt-in.

**Change:** Preserve real error paths/messages in logs; add default-off location activation authorization. Existing per-line processing, current quantity recalculation and compare-and-set remain in place.

**Files:** graphql/client.py; graphql/outbound.py; models/shopify_location.py; models/inventory_data_queue.py

**Validation:** Mocked absolute-stock, zero stock, tracking and activation checks pass. Ten-product live partial batch pending.

### Bug 09 — Fulfillment and tracking

**Finding:** No shipment-specific root cause confirmed without the reported order/delivery and Shopify responses.

**Change:** Retain exact fulfillment mappings, partial-quantity logic, remote recovery and tracking-only mutation; add request/response diagnostics and shared retry corrections.

**Files:** graphql/client.py; models/shopify_graphql_outbound_job.py

**Validation:** Mocked transport/recovery helper tests pass. Full/partial/backorder/multi-warehouse and timeout acceptance still open.

### Bug 10 — Diagnostic logs

**Finding:** Client threw generic errors and did not persist the request/response; business exceptions were reduced to type names.

**Change:** Common per-attempt audit into existing shopify.log/shopify.log.line; bounded redacted JSON, paths/userErrors, HTTP and correlation IDs, timing, source model/id and retry result. Dedicated cursor commits audit only, preserving it through caller rollback.

**Files:** graphql/diagnostics.py; graphql/client.py; models/shopify_log*.py; models/shopify_instance_integration.py; log views

**Validation:** Nine new transport/redaction/discovery tests pass. Actual database rollback persistence, field access and load tests pending.

### Bug 11 — Cancelled order import

**Finding:** Current code already queries cancellation separately and preserves delivered/posted history; reported discrepancy not reproduced.

**Change:** Preserve existing cancellation policy and manual-review reasons; apply common diagnostics and manual retry improvements. No destructive cancellation rewrite.

**Files:** models/sale_order.py (existing cancellation); inbound job/shared diagnostics

**Validation:** Existing helper tests pass; cancellation acceptance cases remain open.

### Bug 12 — Refund import blank view

**Finding:** Empty result sets opened an unexplained list; date-range rediscovery did not request retry for failed jobs. Other reported retrieval problems not reproduced.

**Change:** No-data notification replaces empty action; result action clears default filters and uses exact returned job IDs. Manual date scans queue failed/review jobs. Existing financial idempotency remains unchanged.

**Files:** wizard/shopify_operations.py; models/shopify_graphql_inbound_job.py

**Validation:** Source review only for actions; three-refund live/ORM acceptance pending.

## Diagnostic design and operational decisions

- Reuse shopify.log and shopify.log.line. No new log model or phase-specific model file is introduced.
- Each GraphQL HTTP attempt creates a separate diagnostic log parent/line. Business-result entries are additional records, linked by source model/id and operation metadata, rather than a foreign key to a possibly rolled-back job. Shopify request IDs are stored when returned. Job records retain their existing summary log links.
- Diagnostic source IDs can refer to rolled-back/deleted records; this is deliberate audit evidence, not a guaranteed navigable relation. Search log lines by diagnostic_source_model and diagnostic_source_id.
- Only base.group_system can read request/response/details fields. Normal internal operators retain safe summary views. This conservative role choice can be reviewed during staging.
- Secrets, sensitive structured fields, signed URLs, image bytes and quoted error values are removed. Request queries mask inline string literals; variables are sanitized separately. Text is bounded to 32 KiB per payload, 4,000 characters per string, 200 collection entries and 12 nesting levels. Truncation is marked. Redacted logs intentionally are not replayable raw customer records.
- No-response and local-business records explicitly state the absence of a recorded HTTP response. Local outcome entries do not claim there were no preceding API calls; inspect the related transport entries.
- Independent audit transactions survive the caller's savepoint/RPC rollback. Only committed instance/company IDs are foreign keys. No business transaction is committed by the logger. A newly uncommitted instance cannot yet be logged through the separate cursor. Audit storage failure is not silently treated as successful processing; uncertain writes need normal verification.
- Existing 30-day log cleanup remains available. Assess retention and database growth before enabling high-volume imports: one durable audit transaction per HTTP attempt adds database work. Do not enable credentials/raw-body debugging to compensate for redaction.
- GraphQL is covered centrally. Credential grants and staged image upload/download retain safe metadata rather than tokens, signed storage parameters or binary bodies. Legacy unused REST helper methods were not comprehensively rewritten.
- Manual wizard re-import includes at most 200 locally retained failed references independently of the remote timestamp window. For larger backlogs use selected-line Retry or explicit IDs/date windows. Scheduled discovery does not silently become a manual-retry loop.
- Inventory activation is a new explicit location opt-in, default false. Existing stock exports to already-active item/location pairs continue without enabling it.

## Safe deployment and rollback

1. Back up the database, filestore and currently installed addon. Restore a staging copy; disable production-bound schedules and credentials there.
2. Replace the existing addon directory with this candidate; do not install it under a new technical name and do not uninstall the old module.
3. Restart Odoo and upgrade vraja_shopify_odoo_integration on staging. The pre-migration changes only obsolete transient wizard selections. New fields use defaults; request text keeps the same technical field/column. Historical orders are not renamed.
4. Run the supplied ORM tests and the manual acceptance checklist. Verify field-level log permissions, company rules and audit persistence on an outer transaction rollback with an already-committed test instance.
5. Enable selected test-store jobs, including retry and claimed outbound dispatch schedulers. Validate all remaining cases before production deployment.
6. Rollback requires restoring matching addon, database and filestore backups. Independently committed logs and Shopify writes are external to a failed business transaction; reconcile Shopify before replaying any operation.

## Recover stuck work

Correct mappings/permissions first. Select failed queue lines or jobs and use Retry. Ensure Shopify: Business retry scheduler and Shopify: Dispatch requested outbound jobs are active. Manual attempts do not reset or consume the exhausted automatic budget. If retry health is enabled and still blocked, use the instance connection probe after correcting credentials; throttling minimum delays still apply.

For old order failures beyond the checkpoint, run manual import by exact Shopify numeric ID or the original date range. The wizard also includes retained failed references. Existing successful sales orders remain mapped; workflow failures queue the sale workflow rather than recreate the order.

For orphaned failed order/product/customer lines, re-import that exact ID to attach the line to a new parent. No global destructive cleanup runs. For a purely failed effect-free queue, deletion now removes eligible lines and cancels their retry metadata while retaining audit history. Completed, linked, processing or uncertain work is blocked with an explanation.

For uncertain product/image writes, use existing remote verification first, then the administrator's verified-product resume action when eligible. For fulfillment, require exact remote match or manual investigation; do not clear a claim or delete a job to bypass uncertainty. No blind retry reset is provided.

## Test commands

Standalone, from addon directory: `python3 -m unittest discover -s tests` (requests and python-dateutil installed).

Odoo 19 staging: `odoo-bin -d TEST_DB -u vraja_shopify_odoo_integration --test-enable --test-tags /vraja_shopify_odoo_integration --stop-after-init`. Use an isolated test database. The four post-install ORM tests cover exhausted manual retry, protected completed deletion, safe failed-batch deletion and log company/field restrictions. They are supplied but not executed here.
