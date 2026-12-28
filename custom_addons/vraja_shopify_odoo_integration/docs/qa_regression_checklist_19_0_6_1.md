

# QA stabilization regression extension — 19.0.6.1

All cases below are **NOT RUN in Odoo/live Shopify**. Record actual result, tester, date, store, source/job IDs, log IDs and evidence for each. Preconditions: isolated Odoo 19 staging database, two test companies/stores, permitted Shopify test apps, valid mappings and backups. Run as administrator and as restricted operational users.

## Q01 — Mixed 10-order batch

**Steps:** Create 10 eligible orders; break three product mappings. Import/process, fix mappings, retry only failed lines.

**Expected:** Exactly 10 sales orders overall; seven successful lines untouched; three recovered; alerts resolved.

**Actual / evidence:** Not run.

## Q02 — Checkpoint recovery

**Steps:** Advance discovery checkpoint. Correct an old local mapping without changing Shopify. Run manual import, then explicit old ID/date window.

**Expected:** Retained failures appear/retry; manual import includes up to 200 retained failures; no duplicate sale.

**Actual / evidence:** Not run.

## Q03 — Orphan recovery

**Steps:** On staging reproduce an orphaned failed order queue line with a stable remote ID; import the same ID.

**Expected:** Existing failed line attaches to a new queue and can process. No completed order is deleted.

**Actual / evidence:** Not run.

## Q04 — Safe deletion

**Steps:** Create an effect-free failed batch and delete/reimport. Attempt deletion of completed, linked and claimed/uncertain jobs separately.

**Expected:** Failed batch is recoverable. Protected deletions explain the restriction. Logs/retry history remain.

**Actual / evidence:** Not run.

## Q05 — Exhausted manual retry

**Steps:** Exhaust automatic attempts, correct the error, press Retry with automatic retry disabled. Run scheduler.

**Expected:** Manual request queues/runs; automatic counters remain exhausted; successful siblings stay complete.

**Actual / evidence:** Not run.

## Q06 — Concurrent workers

**Steps:** Run manual processing, webhook, queue cron and retry cron against the same order.

**Expected:** Store locks/claims prevent duplicate orders, invoices, payments and fulfillments.

**Actual / evidence:** Not run.

## Q07 — Partial workflow

**Steps:** Create an order and invoice, fail later payment configuration, correct and reimport/retry.

**Expected:** Existing order/invoice retained; only pending step resumes.

**Actual / evidence:** Not run.

## Q08 — Transport failures

**Steps:** Mock/read 429, 500, timeout, 401 and HTTP 200 userErrors.

**Expected:** Correct retry classification; each HTTP attempt has distinct real diagnostics; business error never shows success.

**Actual / evidence:** Not run.

## Q09 — Order labels

**Steps:** Import #BOO1143 into each of two stores; import a regular non-Shopify sale separately.

**Expected:** Queue name and new Shopify sale name retain #; external IDs remain distinct; normal sale sequence unchanged. Custom uniqueness constraints report conflict for review.

**Actual / evidence:** Not run.

## Q10 — Product labels

**Steps:** Import by date, by ID and scheduled discovery.

**Expected:** Product title in queue name; product_data_id unchanged; retry refreshes old technical labels.

**Actual / evidence:** Not run.

## Q11 — Unified product export

**Steps:** Open wizard, create/update a product and price; upgrade with old transient choices and old price jobs.

**Expected:** Redundant detail/price choices absent; unified export still updates both; historical jobs retain dispatch.

**Actual / evidence:** Not run.

## Q12 — Image partial batch

**Steps:** Export three images with an invalid middle image; correct it and verify/resume retry.

**Expected:** Valid images remain remote; corrected/missing images complete; no duplicate media or variant associations. Logs identify media step.

**Actual / evidence:** Not run.

## Q13 — Async media uncertainty

**Steps:** Timeout after media creation; inspect remote marker/status before replay.

**Expected:** Existing verification gate holds uncertain write; ready media reused; processing/failed media produces actionable review.

**Actual / evidence:** Not run.

## Q14 — Inventory 8+2

**Steps:** Export ten variants with two bad mappings. Fix those mappings, change Odoo quantity, retry the failed two.

**Expected:** Eight successes preserved; failed two use current absolute quantities and mapped locations, not stale payloads.

**Actual / evidence:** Not run.

## Q15 — Activation authorization

**Steps:** Use an unactivated item/location pair first with activation disabled, then enabled deliberately.

**Expected:** First attempt makes no activation mutation. Authorized retry activates only mapped pair. Zero stock and compare-and-set remain correct.

**Actual / evidence:** Not run.

## Q16 — Fulfillment quantities

**Steps:** Deliver full order; partial order; backorder; two warehouses.

**Expected:** Only actual delivered exact line quantities exported to correct Shopify locations; remaining quantities preserved.

**Actual / evidence:** Not run.

## Q17 — Tracking

**Steps:** Update tracking on an existing fulfillment, then retry. Test missing fulfillment dependency.

**Expected:** Correct fulfillment updated without creating another; notification not repeated; dependency failure has request/context logs.

**Actual / evidence:** Not run.

## Q18 — Uncertain fulfillment

**Steps:** Simulate timeout after Shopify accepted fulfillment; run verification.

**Expected:** Exact remote identity recovered or held for review; no blind duplicate shipment.

**Actual / evidence:** Not run.

## Q19 — Cancellation

**Steps:** Cancel quotation, confirmed unshipped, partially shipped, delivered and invoiced/paid orders in Shopify.

**Expected:** Configured eligible work cancels; completed stock/posted finance remains; manual reasons shown. Repetition causes no extra effects.

**Actual / evidence:** Not run.

## Q20 — Three refunds

**Steps:** Provide two new and one failed refund on mapped orders; import by ID/date, process, retry and import again.

**Expected:** Correct jobs shown; failed job reused; credit notes/payments/returns follow policy without duplicates.

**Actual / evidence:** Not run.

## Q21 — Empty/denied refund scan

**Steps:** Run dates with no eligible orders and then with missing API access.

**Expected:** No-data notification is clear; authorization error logged and surfaced; no false success.

**Actual / evidence:** Not run.

## Q22 — Success log detail

**Steps:** Run each main import/export/auth/image operation. Open Log Lines and filter source model/id.

**Expected:** Request/response or explicit omission notices, store/company, operation, HTTP, timing, attempts and correlation ID are present where applicable.

**Actual / evidence:** Not run.

## Q23 — Rollback log persistence

**Steps:** With a committed test instance, cause local failure after API response and roll back the outer RPC.

**Expected:** Independent diagnostic rows still exist; rolled-back source references are distinguishable; no business commit was forced.

**Actual / evidence:** Not run.

## Q24 — Redaction and roles

**Steps:** Use synthetic credentials, addresses, email, signed URL, large payload and binary image; inspect as admin and ordinary user.

**Expected:** Sensitive payloads omitted/redacted and truncation marked; ordinary user cannot read restricted fields via UI or ORM.

**Actual / evidence:** Not run.

## Q25 — Multi-company/store

**Steps:** Switch allowed companies, import identical names/SKUs, inspect logs and attempt cross-company read.

**Expected:** Mapping identity and logs stay store/company scoped; no unintended cross-company visibility.

**Actual / evidence:** Not run.

## Q26 — Install/upgrade/rollback

**Steps:** Install fresh; upgrade restored old database; compare counts and mappings; rehearse backup restore.

**Expected:** Fields/views load; historical mappings/accounting survive; obsolete wizard values normalize only; rollback instructions work.

**Actual / evidence:** Not run.

## Q27 — Logging volume/retention

**Steps:** Run realistic 1,000-product staging import with logging and configured cleanup.

**Expected:** Measure latency and DB growth; bounded payloads; retention meets policy; successful business work is not deleted.

**Actual / evidence:** Not run.

