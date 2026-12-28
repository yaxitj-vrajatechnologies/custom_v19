# Shopify GraphQL — Odoo 19 consolidated QA checklist
Module: `vraja_shopify_odoo_integration` | Code version: **19.0.6.0** | QA revision: **2** | 17 December 2026

## Scope and release gate
This checklist covers the complete existing connector, retry scheduler and the settlement and bundle features. The QA revision changes documentation only; it does not change module code. In the actual 19.0.6.0 build, `shopify.bundle.component` is a staging/mapping model; `mrp.bom` and `mrp.bom.line` are optional for fixed kit validation and explicitly authorized creation. The proposed replacement of this mapping model with native BoM lines has **not** been coded. Do not test or certify that proposed architecture as implemented.

**Recorded evidence:** 62 standalone unit/mocked tests passed in the previous build (50 regression + 12 settlement/bundle). Python/XML/ACL parsing and ZIP integrity passed. Actual Odoo 19 installation, ORM transaction behavior, live Shopify, accounting reconciliation, multi-company authorization and stock validation were not executed. All live cases start with Not run. A manual review or supported limitation must not be marked as an automated feature pass.

### Tester setup
- Create a clean Odoo 19 test database and a backed-up upgrade copy of 19.0.5.0. Keep the original technical addon name; no parallel installation. Test both with and without Manufacturing installed.
- Use two Shopify development stores, two Odoo companies, two mapped warehouses and restricted users; test stores may share a SKU but must not share remote identities. Use only synthetic customers and payments. Verify Shopify 2026-10 token scopes and payment eligibility; any other chosen API version requires schema validation.
- Configure payment gateway clearing account, separate reconcilable payout transit, fees, dispute and reserve/adjustment accounts, general journal and bank journal for each company. Use company-currency data for automated accounting scenarios.
- Prepare a fixed bundle with keyboard : 1, mouse : 1, cable : 2; map all native Shopify variant IDs. Make one store have free quantities 20/15/24. Prepare another bundle with shared components, a conflicting optional phantom BoM, a nested component and an unapproved definition.
- Start with new automation flags off. Enable only the operation under test. Use queue/job menus and manually trigger a scheduled action only in staging. Inspect original record IDs, native journal and stock moves, Shopify IDs, retry attempts, timestamps and counts before and after each run.
- Record result (Pass / Fail / Blocked / Not applicable / Not run), tester, timestamp, screenshots or log IDs and defect ID. Never paste tokens, payment credentials or personal customer details into evidence. P0 is release-blocking (financial, security, data integrity or core workflow); P1 is required functional acceptance.

| Run metadata | Entry |
|---|---|
| Tester / environment | |
| Odoo build / module version | |
| Shopify API version / store aliases | |
| Run date / database backup reference | |
| Open P0 defects / release decision | |

# Historical Phase 1 and Phase 2 regression acceptance checklist

## Executed in development environment
- [x] Standalone eight mocked transport tests (ID conversion and opaque IDs,
  host allowlist, scoped request headers, partial response, bounded throttling,
  mutation validation errors, cursor pagination and repeated cursor rejection).
- [x] Python AST and XML syntax parse checks.
- [ ] Odoo 19 runtime install, registry validation and database migration
  (Odoo is not installed in this environment).
- [ ] Actual Shopify API schema, scopes, version, protected data, and token renewal
  (no test store credentials supplied).

## Required acceptance cases (not executed)
- [ ] Fresh install and upgrade original addon; compare all existing row counts,
  fields, XML IDs, actions, cron records and credentials.
- [ ] Correct, invalid, expired tokens; read vs write scopes; duplicate host
  instances and company rule access.
- [ ] Simple product, multiple variants including sparse combinations, blank SKU,
  duplicate SKU, existing SKU, same product in three stores, dynamic new variants,
  existing always-created attributes, images/oversize/invalid images, reimport.
- [ ] Customer by remote ID, unique email, duplicate email, no email, guest
  checkout, address updates, old customer mappings, company isolation.
- [ ] Unfulfilled paid/authorized/pending; partially fulfilled with allocation
  examples 10/4/6 and 5/5/0; fully fulfilled, cancelled, test, refunded;
  held/scheduled/inaccessible fulfillment order scope behavior.
- [ ] Multi-location and unrelated third-party locations blocked or routed correctly.
- [ ] Product missing, SKU matches, custom line, deleted variant, gift card, services.
- [ ] Multiple taxes, tax inclusive/exclusive, discount allocation, shipping
  discount, currencies, total mismatch, partial/refund review flags.
- [ ] Workflow mapping, confirm-only and safe draft for unsupported invoice/
  delivery/payment; compare sales/inventory/accounting records.
- [ ] Retry line without duplicates, two workers, two stores sharing same SKU,
  incremental windows and fetch pagination failure; high-volume benchmark.
- [ ] Shipped GraphQL and legacy cancelled orders, export product/image, stock in/out,
  fulfillment push, order status, webhook registration and signed delivery;
  no regression and source status explicitly verified.
- [ ] Backup/restore rehearsal and user acceptance before release.

## Phase 2 additional validation
### Executed
- [x] 18 mocked tests total: original eight plus ten outbound helpers including
  exact SKU, blank SKU, handle recovery, inventory unchanged/absolute CAS/
  untracked failure, missing mutation result, timeout no replay, actual shipped
  quantities and transaction selection.
- [x] All Python/XML parsed, manifest paths exist, no kanban_image helper remains.
- [ ] Live Odoo image kanban opens and displays thumbnail/name in Odoo 19.

### Required live staging cases (not executed)
- [ ] Upgrade Phase 1 + original database, check registry, all views, ACLs and
  original stored references, credentials and scheduled action compatibility.
- [ ] Create simple/sparse variants, multi-store, price/pricelist different,
  repeated export, duplicate SKU, deterministic handle recovery after timeout,
  option additions, selective metadata/prices/images, publication web/POS,
  staged JPEG/PNG, processing retry and variant media association.
- [ ] Independent warehouse quantity, zero inventory, CAS conflict, inventory
  activation, changed quantity and retry, safety stock, shared overlapping sources.
- [ ] Fully shipped historical draft and live mode, several shipments and tracking,
  existing order no duplicate, partially fulfilled draft, multi-warehouse alternate
  routes and stock reservation, missing/outside warehouse blocked.
- [ ] Partial outgoing picking and backorder, remote remaining mismatch,
  multiple shipments, timeout/reconciliation, changed tracking, external assigned
  fulfillment, no loop after shipped import, holds and reassignment.
- [ ] Ordered/delivered invoice policy, post flag, different payment gateway journals,
  authorized vs captured, repeat capture, failed/pending/refund, currency mismatch,
  invoice totals, manual payment already registered, duplicate retry, historical
  stock/accounting blocked, lots/serial, shortage and backorder wizard.
- [ ] Concurrent workers and store isolation, queue processing and retry, large
  catalog benchmark and Shopify API release/introspection, legacy regression.


## Phase 3 update (19.0.3.0)

Phase 3 staging checklist (not completed live): cancellation before/after delivery and posted invoice; multiple refund lines, shipping, amount-only, currency, excessive duplicate refunds, failed/pending transactions; return request/approve/cancel, duplicate, multiple source pickings, actual receipt, lots; gateway journals and status, high/medium/unknown risk, approve/reject/reassessment; 600+400 invoices against 1000 capture, partial capture, overpayment, unmatched legacy and currencies; inventory physical vs available, missing item, location/company conflict, tracked/untracked, reservation, changed snapshot, overlap, repeated import, valuation; webhook HMAC, duplicate and unsupported topics; cron concurrency, upgrade on staging, Odoo UI kanban. Run all prior Phase 1/2 scenarios too.


## Stabilization update (19.0.3.1)
See [Phase 3 stabilization](phase3_stabilization.md) for revised partial shipping credits, return allocation, native inventory review, payment safeguards and staging acceptance tests. This update supersedes earlier limitations where explicitly described.

## 19.0.4.0 additions (staging required)
- Alerts off/on; each channel individually and combined; user/company isolation; operation filters; threshold; immediate/final/summary; repeated queue failure deduplication; recovery and activity close; new failure after recovery; missing recipients and SMTP exceptions/retry; mail records and links; credential redaction; failed line does not block successful lines.
- Product/customer/order (both shipment types)/cancel/inventory export and import/fulfillment/tracking/gateway/risk/scheduled/manual discovery errors and recovery; accounting steps.
- Full, partial, shipping-only, amount-only and no-restock refunds; confirmed vs pending refund transactions; currency/tax/quantity mismatch; approval; credit creation vs posting failure; multiple payments and partially failed payment retry; reconciliation disabled/enabled; repeat import; legacy/manual credit conflict.
- Return requested vs confirmed RESTOCKED dispositions; refund RETURN vs CANCEL/NO_RESTOCK; return without refund; multiple warehouses; missing mappings; damaged/inspection destination; tracked products manual receipt; native backorder and quantity cap; duplicate refund/return overlap both processing orders; stock ownership; validation failure leaves draft pickup; reimport completed return.
- Fresh install and upgrade from 19.0.3.2: ACL, all menus, configuration tabs, kanban and old external IDs; verify existing mapped refunds/pickings/transactions are retained.
- Standalone Python tests validate utilities and structure; Odoo installation, SMTP, live Shopify schema and end-to-end cases are NOT executed in this workspace.

## 19.0.5.0 business retry test cases — add to the existing consolidated test plan

Automated standalone result: 50 passed (42 previous regression tests plus 8 new retry policy/transport tests). Python AST and non-static XML parse checks passed. Odoo and live Shopify tests below are pending; execute on staging and record evidence.

| ID | Test procedure | Expected result | Priority | Result | Evidence / defect ID |
|---|---|---|---|---|---|
| RT-01 | Upgrade populated database from 19.0.4.0 and clean install separately | Original mappings/data retained; no retroactive failed-job retries; new models/views load | P0 | Not run | — |
| RT-02 | Configure retry on two stores, select operations, check limits | Defaults and independent rules; invalid intervals or batch rejected | P1 | Not run | — |
| RT-03 | Disable automatic retry and cause transient failure | Tracked, not auto-queued; explicit manual action remains possible | P1 | Not run | — |
| RT-04 | Mock timeout, HTTP 500, 429 Retry-After and GraphQL throttled | Temporary state, bounded delay, Shopify minimum respected | P1 | Not run | — |
| RT-05 | Test fixed/exponential/jitter with five attempts | Correct due timestamps and attempt audit; no early execution | P1 | Not run | — |
| RT-06 | Simulate invalid API scope/token and business mapping | No automatic blind replay; correct credentials and manual probe/retry | P1 | Not run | — |
| RT-07 | Disconnect store A while store B is healthy | A paused, B continues; due health probe restores A without resetting budget | P1 | Not run | — |
| RT-08 | Set batch two, enqueue five due targets and one future target | No more than two per store per cron; future target untouched | P1 | Not run | — |
| RT-09 | Exhaust budget, then retry/reset with ordinary and admin users | Exhausted not executed; admin reset creates new cycle with prior audit | P1 | Not run | — |
| RT-10 | Bulk select failed, recovered, queued and blocked records | Accurate queued/skipped/blocked counts; no duplicate job | P0 | Not run | — |
| RT-11 | Concurrent manual action and cron; force SQL lock contention | One execution, retry only if classified temporary | P1 | Not run | — |
| RT-12 | Cause product/customer/order fetch failures, then recover | One business record per mapping; existing queue line reused | P1 | Not run | — |
| RT-13 | Fail invoice posting and payment registration then correct setup | Original order/invoice reused; no duplicate posted documents | P0 | Not run | — |
| RT-14 | Refund/payment fails with existing credit note; return validation fails with picking | Existing credit note/return reused; approvals enforced | P0 | Not run | — |
| RT-15 | Lose inventory export response after stock set; change Odoo stock | Re-fetch actual remote stock and current Odoo quantity; no duplicate relative adjustment | P0 | Not run | — |
| RT-16 | Modify Shopify or Odoo count before inventory import retry | Stale snapshot goes to review; no unsafe stock movement | P0 | Not run | — |
| RT-17 | Shopify creates product, then request times out | Recover unique marker and mappings only; remaining remote steps require review | P1 | Not run | — |
| RT-18 | Shopify creates fulfillment then local transaction rolls back | Unique proven match relinks delivery, no repeated mutation | P0 | Not run | — |
| RT-19 | Ambiguous fulfillment, no tracking or conflicting local link | Manual review and no mutation | P0 | Not run | — |
| RT-20 | Tracking response lost and remote values exactly match | Mark recovered without repeating customer notification | P1 | Not run | — |
| RT-21 | Kill worker after durable claim before/after mutation | Expired claim requires verification; no blind fulfillment/product creation | P0 | Not run | — |
| RT-22 | Fail alert email delivery; retry delivery separately | Business operation does not rerun from alert failure | P1 | Not run | — |
| RT-23 | Check exhaustion/recovery alert thresholds and deduplication | Existing notification settings, retry counts and due status reflected | P1 | Not run | — |
| RT-24 | Read retry record with same/different company and restricted user | Company separation, target write restrictions, audit history read-only | P0 | Not run | — |
| RT-25 | Cancel pending retry, then manually request after correction | Cancel blocks schedule; new request is audited | P1 | Not run | — |
| RT-26 | Legacy failed queue exists at upgrade and user selects it | No unsolicited retry; explicit selection tracks original target | P0 | Not run | — |
| RT-27 | Uncertain product with partial price/media/publication success | No blind repeat; identity repair and manual reconciliation | P1 | Not run | — |
| RT-28 | Test unavailable Shopify discovery before target created | Existing scheduler/alerts handle discovery; independent retry record not implemented | P1 | Not run | — |

## 19.0.6.0 Settlement and bundle consolidated test cases
Standalone tests: 62 passed (50 existing + 12 new pure/mocked). Official Shopify 2026-10 schema reference inspected. Odoo 19 runtime and live Shopify merchant tests not executed.

| ID | Scenario | Expected result | Priority | Result | Evidence / defect ID |
|---|---|---|---|---|---|
| ST-01 | Upgrade existing 19.0.5.0 database and fresh install | Existing models/records retained, new flags off, no historical posting | P0 | Not run | — |
| ST-02 | Import paginated payouts for configured interval | Accurate exact identities, net, dates, status, trace reference | P0 | Not run | — |
| ST-03 | Import all balance rows and reimport | No duplicate; pending allocation updates when payout assigned | P0 | Not run | — |
| ST-04 | Disabled/unsupported Payments account or missing scopes | Visible failure, no fabricated payout | P0 | Not run | — |
| ST-05 | $1000 receipts, -$100 refunds, -$30 fees, -$50 chargeback | $820 net; no duplicate customer payment, invoice or revenue | P0 | Not run | — |
| ST-06 | Match existing exact payment/refund reference | Posted clearing line uniquely allocated | P0 | Not run | — |
| ST-07 | Missing or ambiguous payment, wrong company/currency | Review; no new customer payment | P0 | Not run | — |
| ST-08 | Unknown balance transaction type | Preserved source type; no automatic posting | P0 | Not run | — |
| ST-09 | Reimport changed posted source or new row | Source conflict; preserve journal, manual review | P1 | Not run | — |
| ST-10 | Fee reversal or negative fee | Signed reversal, no duplicate expense | P0 | Not run | — |
| ST-11 | Dispute withdrawal, reversal, separate fee | Signed correct GL accounts; no credit note created | P1 | Not run | — |
| ST-12 | Dispute timeline, deadline, reason, responsible user | Exact status and review alerts; no evidence mutation | P0 | Not run | — |
| ST-13 | Lost dispute receivable reclassification | Manual approved native accounting; unsupported auto action | P1 | Not run | — |
| ST-14 | Net payout mismatch | No posting; difference reported | P0 | Not run | — |
| ST-15 | Approved payout posting and re-run | Single transfer and per-row adjustments; no second debit | P0 | Not run | — |
| ST-16 | Clearing native reconciliation exact lines | Zero residual for settled items, unrelated balances remain | P1 | Not run | — |
| ST-17 | Bank arrives before or after payout | Match exact payout ID/trace, journal, date and amount | P0 | Not run | — |
| ST-18 | Paid payout with no bank evidence | Remains cleared/pending bank, no fabricated transaction | P0 | Not run | — |
| ST-19 | Candidate $815 against $820 net | $5 discrepancy; no automatic write-off | P1 | Not run | — |
| ST-20 | Ambiguous bank reference | No auto reconcile | P0 | Not run | — |
| ST-21 | Preclassified bank transit or native manual reconciliation | Match exact lines and recognize fully matched pair | P1 | Not run | — |
| ST-22 | Negative payout/withdrawal | Verify signed amounts; mismatch held | P0 | Not run | — |
| ST-23 | Partial/split source payments, combined bank deposits or FX | Manual review; no unsafe automatic matching | P0 | Not run | — |
| ST-24 | Previously reconciled historical payout | Mark historical, no duplicate accounting | P0 | Not run | — |
| ST-25 | Retry failed import, posting, clearing, bank stages | Reuse existing target, no repeated completed work | P0 | Not run | — |
| ST-26 | Accounting manager vs ordinary user | Restricted accounting actions, company segregation | P0 | Not run | — |
| ST-27 | Cron overlap and API throttle | Existing lock and retry budget honored | P1 | Not run | — |
| BK-01 | Import native fixed bundle definitions | Exact variant/component IDs and quantities, review state | P1 | Not run | — |
| BK-02 | Approve mapping and optionally create missing phantom BoM | No mandatory mrp, existing BoM never overwritten | P1 | Not run | — |
| BK-03 | Missing mapping, conflicting BoM, nested or variable kit | Held in review | P1 | Not run | — |
| BK-04 | Two $100 kits with 1/1/2 components | $200 allocated totals; demand 2/2/4, no parent demand | P1 | Not run | — |
| BK-05 | Normal product plus bundle and duplicated component SKU | Exact order/fulfillment line identity; no guessing | P0 | Not run | — |
| BK-06 | 20/15/24 free stock, qty 1/1/2 | 12 kits | P0 | Not run | — |
| BK-07 | Component reserved or sold separately | On-demand available kits recompute using free stock | P0 | Not run | — |
| BK-08 | New York 10/8/12 vs California 4/6/12 | 6 and 4 kits independently | P1 | Not run | — |
| BK-09 | Shared components in two bundles | No parent quantity exports, Shopify derives shared availability | P1 | Not run | — |
| BK-10 | Import/export virtual parent stock | Block physical adjustment and ordinary product export | P0 | Not run | — |
| BK-11 | New/changed definition | Review, historical sale-line group snapshots preserved | P1 | Not run | — |
| BK-12 | Full kit delivery | Actual component quantities and exact remote line IDs | P1 | Not run | — |
| BK-13 | Incomplete group shipment, partial option disabled | Hold export; no premature complete fulfillment | P0 | Not run | — |
| BK-14 | Enable partial component fulfillment, backorder | Verify Shopify policy and remaining quantities on dev store | P0 | Not run | — |
| BK-15 | Multi-warehouse/third-party assignment | Existing ownership and route validation | P1 | Not run | — |
| BK-16 | Historical shipped bundle reimport | No duplicate stock or outbound fulfillment | P0 | Not run | — |
| BK-17 | Complete/partial component return | Existing exact-line return stock moves; no parent stock | P0 | Not run | — |
| BK-18 | Refund without restocking | Existing credit note/refund process only | P0 | Not run | — |
| BK-19 | Component delivered invoice workflow | Correct component invoicing; parent-kit delivered invoice unsupported | P1 | Not run | — |
| BK-20 | Non-bundle regression | Existing order/stock/tax/fulfillment flows unchanged | P0 | Not run | — |

## Extended 19.0.6.0 checks — configuration, wizard, menus, security and native BoM comparison

### Configuration and UI
| ID | Test procedure | Expected result | Priority | Result | Evidence / defect ID |
|---|---|---|---|---|---|---|
| UX-01 | Open Shopify instance as accounting manager and inventory manager; inspect tabs | Shopify Payments & Settlements and Bundle & Kit Configuration visible according to groups; fields load without Owl errors | P0 | Not run | — |
| UX-02 | Set different settlement settings on store A and B; save, refresh and reopen | Settings persist independently; new flags default off on fresh install and upgrade | P0 | Not run | — |
| UX-03 | Try zero or out-of-range import interval, recheck and bank date windows | Invalid configuration rejected; valid limits saved | P1 | Not run | — |
| UX-04 | Open Settlements > Payouts, Settlement Transactions and Disputes, plus Products > Bundle Definitions | List and form views open, related records accessible by permitted roles, amounts use correct currency | P0 | Not run | — |
| UX-05 | Search and group payouts by store/company/reference/status/currency; apply discrepancy filter | Correct records only; no mixed-company exposure or misleading aggregate currency totals | P1 | Not run | — |
| UX-06 | Open product kanban and image/thumbnail views; switch back to list | No TypeError: ctx.kanban_image is not a function; images render or placeholder safely | P0 | Not run | — |
| UX-07 | Wizard: queue Import Shopify Payments payouts, Import settlement transactions, Import chargebacks and disputes; then Import native bundle definitions | Correct operation, store, period where relevant, and durable job opens; no synchronous posting | P0 | Not run | — |
| UX-08 | Wizard invalid/missing store, disabled feature, reversed date range and insufficient permissions | Clear validation; no unauthorized job, mutation or accounting | P0 | Not run | — |
| UX-09 | Open Process > Settlement and Bundle Jobs; filter by operation/state, inspect error and requester | Each job is traceable; retry action only appropriate failed job and manager role | P1 | Not run | — |
| UX-10 | Trigger configured cron with automatic settings disabled, then separately enabled read-only imports | No unsolicited posting; enabled import jobs use selected company and store | P0 | Not run | — |

### Security, notification and retry integration
| ID | Test procedure | Expected result | Priority | Result | Evidence / defect ID |
|---|---|---|---|---|---|---|
| SEC-01 | Accounting manager of company A posts/clears permitted payout; repeat as ordinary user | Manager may request permitted operation only; ordinary user blocked both UI and direct RPC | P0 | Not run | — |
| SEC-02 | Inventory manager approves bundle; ordinary user attempts approval/BoM creation | Inventory approval restricted; BoM creation additionally requires Manufacturing manager when installed | P0 | Not run | — |
| SEC-03 | Switch allowed companies; attempt cross-company payout, settlement, dispute, bundle component and job access using record IDs | Only permitted company records visible; cross-company processing refused | P0 | Not run | — |
| SEC-04 | Finance-only user requests bundle processing; stock-only user requests payout posting | Role-specific operation authorization; no cross-role posting/approval | P0 | Not run | — |
| SEC-05 | Direct RPC write attempt on remote payout/settlement source, job state, approved bundle composition or dispute source fields | Protected source data/state not editable through ordinary access; authorized review notes/location only where implemented | P0 | Not run | — |
| SEC-06 | Configure clearing and transit accounts from wrong company, same account, nonreconcilable account or wrong journal/currency | Validation blocks accounting; no journal entry | P0 | Not run | — |
| SEC-07 | Force temporary API error on payout, settlement, dispute and bundle imports separately; inspect Business Retries | Original job tracked, configured retry policy applied where classified temporary, no duplicate rows on recovery | P0 | Not run | — |
| SEC-08 | Cause permanent settlement mapping error or bundle definition validation failure | Manual/review state; no blind scheduled mutation, correct mapping then explicit retry | P0 | Not run | — |
| SEC-09 | Fail a posting stage and retry after correction; fail bank match after successful clearing; inspect journal IDs | Completed posting/clearing stays intact; retry resumes only failed stage | P0 | Not run | — |
| SEC-10 | Trigger final exhaustion, recovery and email-delivery failure for new operation; configure operation filters | Existing notifications and history honor settings; mail failure does not rerun successful business transaction | P1 | Not run | — |
| SEC-11 | Run concurrent manual requests and cron on same store; run separate store simultaneously | Per-instance locking, stable source IDs, no duplicate entries; independent store proceeds | P0 | Not run | — |
| SEC-12 | Try reimporting exact balance rows after a successful posting and after historical designation | Unique settlement rows and journal links; no second bank debit, payment or fee entry | P0 | Not run | — |

### Current native bundle and optional BoM integration (19.0.6.0)
| ID | Test procedure | Expected result | Priority | Result | Evidence / defect ID |
|---|---|---|---|---|---|
| BOM-01 | Install module in database without Manufacturing; import fixed bundle, approve and import two kits | Component-line path works; `shopify.bundle.component` retains exact Shopify mappings; no dependency on mrp | P0 | Not run | — |
| BOM-02 | In same database select Create or validate kit BoM | Clear message that Manufacturing is required; no unfinished BoM or stock change | P1 | Not run | — |
| BOM-03 | Install mrp; create existing compatible phantom BoM (1 keyboard, 1 mouse, 2 cables) for exact parent, then approve | Existing BoM referenced; no new BoM, no edits to existing BoM or its lines | P0 | Not run | — |
| BOM-04 | Enable explicit BoM creation, sign in with appropriate managers, click creation for parent without BoM | One native phantom BoM with correct parent/company/variant, component UoMs and 1/1/2 quantities; repeat does not duplicate BoM | P0 | Not run | — |
| BOM-05 | Disable BoM creation; request create when missing | Block explicit creation; no new mrp.bom or child lines | P1 | Not run | — |
| BOM-06 | Use conflicting BoM with 3 cables or multiple applicable BoMs | Mapping approval/creation routes to review; original BoM preserved | P0 | Not run | — |
| BOM-07 | Map a nested kit component or component marked as virtual bundle parent | Hold unsupported nesting; no double kit explosion | P0 | Not run | — |
| BOM-08 | Reimport unchanged definition and then changed remote definition | No duplicate parent or component references; changed definition returns to review; historical order-line snapshots stay intact | P0 | Not run | — |
| BOM-09 | Test normal SO for BoM parent in Odoo separately from Shopify bundle order | Native Odoo behavior still works; Shopify component sales lines do not create another stock-demanding parent or price | P0 | Not run | — |
| BOM-10 | Change optional native BoM manually after approval; request approval/validation again | Conflicting composition is detected on validation; no automatic overwrite | P0 | Not run | — |
| BOM-11 | Import bundle with same SKU in two stores but different external variant and quantity | Mapping resolved using store and exact variant; no SKU-only cross-store assignment | P0 | Not run | — |
| BOM-12 | Select warehouse A and calculate availability, repeat for B and after reservation | Free component stock minus safety stock used, no virtual parent stock adjustment, recalc on demand only | P0 | Not run | — |
| BOM-13 | Compare component order financial allocation before/after shipment, return/refund and retry | Totals match Shopify, original exact line identities preserved and no duplicate parent invoice, credit or stock movement | P0 | Not run | — |
| BOM-14 | Disable bundle feature and import ordinary non-bundle order; test current bundle with toggle disabled separately | Ordinary workflow unchanged. Disabled bundle behavior must not be treated as supported; check no unexpected stock or financial duplicate | P0 | Not run | — |

### Known limitations and future architecture — not current automated acceptance
| ID | Feature / verification | Current status and expected safe outcome |
|---|---|---|
| FUT-01 | Replace `shopify.bundle.component` with native `mrp.bom.line` | Proposed only. Requires explicit design decision about mandatory mrp vs optional extension, migrated mappings, and existing customer upgrades. |
| FUT-02 | Upgrade after future model removal | Not run / not applicable to 19.0.6.0. Verify data migration, no orphan references, no lost historical bundle snapshots and no deleted native BoM. |
| FUT-03 | Foreign-currency payout, split/partial customer settlement and combined/split bank deposit | Manual review, no automatic guessed matching or write-off. |
| FUT-04 | Automatic lost-dispute reclassification and failed payout reversal | Manual approved accounting; source status alone must not create entries. |
| FUT-05 | Continuous bundle inventory recomputation and shared-component allocation | On-demand availability only; no automatic parent stock export or pooled allocation. |
| FUT-06 | Configurable/third-party bundle and parent-kit delivered-quantity invoice | Unsupported unless exact approved mapping and currently implemented component-line strategy applies. |
| FUT-07 | Fully autonomous bank reconciliation from suspense | Requires actual bank statement and native transit counterpart; missing/ambiguous counterpart remains review. |

## Release sign-off
- [ ] Clean install, upgrade, all P0 and P1 applicable cases executed on Odoo 19 staging.
- [ ] No unresolved financial duplicate, cross-company access, inventory duplication, retry replay, or Owl view errors.
- [ ] Known limitations communicated and verified to fail safely without unintended side effects.
- [ ] Finance sign-off: payout, fee, refund, chargeback and bank journal entries reconcile to source evidence.
- [ ] Warehouse sign-off: component order demand, delivery, backorders, returns, quantities and optional BoM verified.
- [ ] Developer/QA lead sign-off with defect references, deployment rollback plan and production configuration review.
