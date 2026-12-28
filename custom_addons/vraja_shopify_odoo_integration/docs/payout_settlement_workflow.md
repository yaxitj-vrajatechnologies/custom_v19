# Shopify Payments payouts and settlements (19.0.6.0)

## Setup and workflow
1. Configuration > Instance > Shopify Payments & Settlements (accounting manager). Enable read-only Shopify Payments integration, set opening date, scheduled import interval and individually opt into payout, balance and dispute import.
2. Use Operations wizard > Import Shopify Payments payouts, then Import settlement transactions. The shared Settlement and Bundle Jobs list shows pending/completed/failed requests. Cron executes queued jobs every five minutes; configured failures use existing Business Retries. Import is independent of posting.
3. Settlements > Payouts: inspect payout status, net source totals, gross receipts, signed refunds/fees/dispute deductions, unmatched rows and discrepancies. Review each payout. Mark already manually accounted historical payouts before any approval. Approve new payouts individually only after reviewing source history.
4. Configure and validate general journal, reconcilable Shopify clearing and bank transit, fee expense, dispute receivable or loss, dispute fee, reserve and adjustment accounts. Existing customer payment methods must already use the specified clearing account. Enable posting and clearing independently. Do not post earlier periods or already reconciled transactions.
5. Queue settlement accounting, then clearing reconciliation, then bank match. Optional automatic accounting scheduler handles individually approved payouts only, with each stage's enablement switch. Posting is native Odoo general journal entries. No new customer receipt, credit note or bank deposit is created.

## Example in company currency
| Source | Gross | Fee | Net |
|---|---:|---:|---:|
| Receipt | 1000 | 30 | 970 |
| Refund | -100 | 0 | -100 |
| Dispute withdrawal | -50 | 0 | -50 |
| Payout | | | 820 |

Existing clearing receipt +1000 and refund -100 remain unchanged. Fee journal: debit fee expense 30, credit clearing 30. Dispute: debit dispute receivable/loss 50, credit clearing 50. Payout transfer: debit transit 820, credit clearing 820. The precisely linked clearing journal items sum to zero. Native bank matching clears transit only once actual bank evidence exists.

## Controls
Exact Shopify order and source transaction references only; source payment must have a posted matching clearing journal item. Source rows are unique per store/reference; payment line allocation unique. No guessing of splits. Changed posted source rows or new rows after posting are flagged. Unknown types, currencies, ambiguous mappings, missing source records and mismatched amounts block posting. TRANSFER source rows excluded from payout sums; failed/canceled movements held for review. Signed fees and dispute reversals book opposite effects. No automated write-off or artificial customer payment.

## Implementation limitations
Automatic accounting limited to company currency and one exact whole clearing item per receipt/refund (split/partial/multi-currency settlement allocation requires manual native Odoo accounting). No automatic foreign-currency conversion, tax on fees, combined/split bank allocation, dispute-loss reclassification or failed payout reversal. Separate dispute status is imported; only actual balance rows book deductions/recoveries. No automatic dispute evidence submission. Payout-level posting is atomic; if a row fails, no partial journal entries are committed. Import jobs page source results; payout dates use documented issued_at filtering; balance/dispute imports enumerate remote history and filter locally (high-volume incremental cursor/checkpoint optimization pending). Settlement posting and bank operations must be tested on staging before production.
