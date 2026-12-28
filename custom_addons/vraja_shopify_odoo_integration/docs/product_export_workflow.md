# Product export and update
1. Set instance, canonical store URL, access token, currency-matched pricelist
   and explicit publication IDs if using publish/unpublish.
2. Select existing listing(s) using the original product export wizard, or select
   templates in Operations > Export / Update Products. The wizard prepares
   instance-specific listings/items and creates persistent outbound jobs.
3. Go to Shopify > Process > GraphQL Outbound Jobs. Process pending jobs or
   enable the scheduled outbound processor. Separate selective price, metadata,
   and image operations are available. The original wizard also allows selecting
   price/images and disabling detail updates.
4. Existing Shopify mapping is used first, then exact unique SKU lookup, then
   deterministic export handle derived from database identity, store and template.
   New product uses productSet only for creation. Existing products use
   non-destructive mutations, never deleting remote variants or unrelated tags.
   Existing option structure must match; missing option values and compatible
   missing variants can be added. Up to 3 options/100 variants are supported.
5. Price comes from instance pricelist; compare-at price uses listing field.
   New products require valid price. Product/variant IDs and inventory item IDs
   are saved after retrieving remote details.
6. Images use JPEG/PNG staged upload and a stable hash marker in media alt
   text; the main image, existing listing images and variant images are included.
   Variant media associations are checked before appending. Processing state
   must be READY; retry later if processing. No automatic media deletion.
7. Publishing requires explicit Web/POS publication IDs. The existing publish
   choices map to configured channels; other publications are not changed.
   New product without explicit publishing starts draft.

```mermaid
flowchart LR
  A[Odoo listing] --> B[Outbound job]
  B --> C[Mapping / SKU / recovery handle]
  C --> D[Create or non-destructive update]
  D --> E[Refresh variant IDs]
  E --> F[Media and publication]
  F --> G[Completed log]
  D --> H[Failed job: review and retry]
```


## Phase 3 update (19.0.3.0)

Product exports remain unchanged; Phase 3 stock ownership checks now gate inventory export.
