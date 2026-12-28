# Shopify Odoo 19 — reported import issues, 19.0.6.2 QA candidate

This update is based on the 19.0.6.1 QA candidate. It corrects source-confirmed causes in the reported product, customer, bundle and order paths. It is not a claim that the reported customer database has passed live testing. The technical addon name remains vraja_shopify_odoo_integration.

## Changes by reported issue

| Issue | Source finding and change | Required retest |
| --- | --- | --- |
| Bundle buttons show GraphQLError | A combined check treated disabled bundles, inactive store, wrong company and store contention as one technical exception. Each now produces a distinct standard Odoo UserError dialog. Approval/BoM/availability validation also uses user-facing dialogs. No opt-in or access restriction is bypassed. | Enable Native Bundles on the correct active instance; select its company. Approve valid mappings, validate/create a compatible kit BoM, select a mapped location and calculate availability. Separately test each disabled/missing prerequisite. |
| HTML tags in description | Both native sales description and listing description now convert Shopify HTML to readable plain text, preserving line breaks and entities. | Import `<p>This is the test product created on 21 december</p>`; both plain description fields show the sentence without markup. |
| Missing product images | Native template/variant images were updated only for newly created templates. Existing non-shared templates now refresh their first image, and variant mappings write variant-specific images. Download failures retain the actual error in diagnostics. | Enable Sync Images; import and re-import a product with a main image and variant images. Confirm both native Odoo and connector images. Test a failed image download. |
| Only four of 24 internal references | Every supplied nonempty Shopify variant SKU is now copied to the matched native variant when permitted. Blank Shopify SKUs produce a warning naming the remote variant; no synthetic SKU is invented. | Set 24 distinct SKUs on the 24 Shopify variants, import, and compare all mappings/default_code fields. A second test with blank Shopify SKUs must explain the blanks. The exact cause in the reported store still requires its payload/mappings. |
| Same-SKU product does not update | The old path linked an existing SKU but mostly updated connector metadata. Non-shared native product names/descriptions and uniform product prices now update; supplied SKU/barcode and supported weight update too. Per-variant prices continue through the configured instance pricelist. | Create an Odoo product with the same SKU and a different price/name/description; import, confirm the same native record is updated. Test multi-variant prices using the configured pricelist. |
| Product and stock require separate imports | New instance option **Import stock with products** prepares counts for that product's variants as part of queue processing. Exact inventory-item/location snapshots avoid scanning the entire catalog for every product. | Enable the option; configure Shopify-owned import/controlled stock locations. Import product and inspect Inventory Adjustments. Apply counts through existing inventory approval. No unapproved physical quantity write is added. |
| Queue records show only IDs | Customer discovery now requests displayName/firstName/lastName, including explicit-ID discovery. Product titles remain fetched. Processed customer lines refresh their display name; queue line display names use name and embedded columns have clear labels. | Import by date and ID; verify Customer Name/Product Name and separate stable Shopify ID columns. Re-import old records to refresh labels. |
| Customer addresses and tags | Default address now lives on the parent; only additional addresses create children. Shopify tags append native contact tags without deleting Odoo-only tags. Known MailingAddress GIDs are normalized to numeric IDs, including a targeted upgrade migration. Same address is reused where safely identifiable. | New customer with one address: one parent with address/email/phone. New customer with three total addresses: parent default plus two children. Verify VIP/Manager and re-import idempotency. Existing historical children are preserved. |
| Custom item name differs | GraphQL LineItem.title is now fetched and used for the Odoo line description, falling back to name. | Import a custom service and a custom shippable item with distinctive titles; compare exact descriptions and configured product mappings. |
| Generic workflow error; empty log tabs | Queue summary/error lines previously contained no payloads, while transport diagnostics lived elsewhere. The exact clicked queue log now includes sanitized captured requests/responses and local error details, for successful and failed attempts. UserError text is preserved in workflow warnings rather than replaced by a generic exception type. Independent audit logs remain for rollback survival. | Fail an order workflow using a known missing journal/account/configuration. Open the queue's warning/error line as administrator. Confirm actual local message, request/response tabs and diagnostic details. Fix and retry without duplicating the order. Test a local error before HTTP to confirm explicit no-request/no-response notices. |
| New order customer lacks full details | Order imports use the corrected customer importer: parent default address, contacts, additional addresses and tags. Order invoice/delivery addresses reuse matching addresses safely. | Import an order for a customer not yet in Odoo, then compare parent contact, tags and billing/delivery addresses. |
| Gift-card-only paid order not discovered/created | Shopify can mark nonshipping orders fulfilled/closed. Discovery now considers paid candidates and checks fulfilled candidates' line shipping requirements. The order importer allows eligible nonshipping digital orders while preserving financial/test/cancellation policy. Any import returning no sale now fails with an explicit reason rather than marking the queue completed. | Create a paid gift-card-only order, import by date and ID, and confirm one sale using the instance gift product and the original title. Repeat import; no duplicate. Also test a fulfilled physical order: it must not be imported as an unshipped sale. |

## Configuration and intentional boundaries

1. Upgrade the existing addon on staging; do not uninstall it. Keep a database, filestore and original-code backup.
2. Bundle actions require Native Bundles enabled, active instance, allowed company and appropriate manager roles. Creating a missing BoM still requires explicit BoM creation permission and Manufacturing. The code does not automatically enable these settings.
3. Existing **Sync Images** settings are respected. Enable this on the instance to request media during product import. The update does not silently flip existing customer configuration.
4. **Import stock with products** is a new default-off opt-in. It means one Odoo action; Shopify may require several paginated/API calls. Counts are prepared, not automatically applied. Existing ownership, reservation, lot/serial and manager protections remain.
5. A product template linked to another Shopify store is protected from native global-detail/image overwrite. Its store-specific listing and permitted pricelist update instead, with an explanation. Multi-variant prices require the correct instance pricelist; a single template list price cannot represent arbitrary independent variant prices.
6. Blank Shopify SKUs are reported, not fabricated. Compare the source variants if the 24-variant case still has missing references.
7. Existing duplicate/historical child contacts are not deleted or merged automatically. Such records may already be linked to orders/invoices. The migration only normalizes recognized address IDs; it does not change unrelated opaque IDs.
8. Diagnostic request/response fields remain administrator-only and redacted. The queue log includes the latest 20 captured events, with bounded payload text; independent per-attempt audit logs retain the broader HTTP history subject to retention. Local Odoo workflow failures are separate from a successful Shopify API response; no API error is invented.
9. Expanded paid-order discovery may perform extra reads to distinguish fulfilled digital orders from physical shipments. Test throughput on a large store.
10. Gift-card sale-line mapping is not complete gift-card balance/redemption/liability management. Existing configured accounting workflow remains in force.

## Automated validation

- **81 standalone tests passed**; 82 unittest entries include one skipped Odoo module.
- New standalone cases cover plain HTML text, line breaks/entities, address-ID normalization, customer labels/discovery, digital versus physical orders and diagnostic attachment/bounds.
- Python compilation and XML parsing passed.
- **Eight Odoo ORM tests are supplied but not run here.** Four new cases exercise same-SKU native updates, all 24 variant SKUs, parent address/tags and bundle error dialogs; four earlier cases cover retry/deletion/log controls.
- No Odoo 19 runtime or customer staging database is available in this workspace. No live Shopify test-store calls, database migration or UI click-through validation were performed. Image downloads, product variant creation, financial workflows and stock application need staging acceptance.

Standalone command from addon root: `python3 -m unittest discover -s tests`.

Odoo staging command: `odoo-bin -d TEST_DB -u vraja_shopify_odoo_integration --test-enable --test-tags /vraja_shopify_odoo_integration --stop-after-init`.

## Release acceptance checklist

Record tester/date, actual result, instance/company, Shopify reference, Odoo record and log IDs for each row. All live/ORM results below remain **Not run**.

- [ ] B01 Three bundle buttons with valid mappings; then disabled bundle, wrong company, inactive instance, busy store and incompatible BoM.
- [ ] P01 Description imports without HTML tags; Unicode, entities and multiline descriptions remain readable.
- [ ] P02 First import and re-import refresh main/variant images with Sync Images enabled; disabled setting has an explanation.
- [ ] P03 All 24 mapped variants retain 24 supplied SKUs; missing/duplicate SKU cases report useful reasons.
- [ ] P04 Existing unique-SKU product updates without creating a duplicate; shared multi-store template remains protected.
- [ ] P05 Single-price product and differing variant prices reflect the configured currency/pricelist. Verify attribute price extras and custom price rules on the client database.
- [ ] S01 Combined product/stock import prepares only that product's mapped stock counts; apply separately and verify reservations/ownership protections.
- [ ] S02 Missing stock location or unavailable level preserves the product import and records the stock preparation error.
- [ ] C01 Queue display names appear on date and explicit-ID imports for customers/products.
- [ ] C02 One customer address stays on parent; three total addresses produce parent plus two additional children on a fresh import.
- [ ] C03 VIP/Manager tags imported; unrelated Odoo tags preserved; repeated import does not create duplicate tags/contacts.
- [ ] C04 Upgrade normalizes known MailingAddress IDs, preserves historic children and linked documents, and does not rewrite other Shopify identifier types.
- [ ] O01 Custom item and gift-card line descriptions match Shopify title and use the correct instance products.
- [ ] O02 New order customer includes name/email/phone/default address/tags and correct invoice/delivery references.
- [ ] O03 Deliberate workflow UserError is readable on the exact clicked error log with sanitized request/response details; success log also contains payloads.
- [ ] O04 Paid digital gift-card-only order imports by normal date scan and ID; second import keeps a single sale.
- [ ] O05 Fulfilled physical orders stay out of unshipped staging; excluded/cancelled/test/refunded policy cases never show completed with no sale.
- [ ] R01 Repeat prior retry, fulfillment, refund, settlement, multi-company and security regressions before release.

## Deployment and rollback

Use the same technical addon folder. Upgrade on a restored staging database first. Review new settings and execute the acceptance cases before production. The 19.0.6.2 post-migration normalizes only known Shopify MailingAddress identifiers on mapped contacts; back up the database before upgrade. Rollback requires matching database/filestore/code restoration and reconciliation of any Shopify-side writes or independently committed audit entries.
