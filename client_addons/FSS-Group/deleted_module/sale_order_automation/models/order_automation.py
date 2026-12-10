# -*- coding: utf-8 -*-
import base64
import csv
import io
import json
import logging
import re
import unicodedata
import zipfile
import xml.etree.ElementTree as ET
import requests

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# ----------------------------------------------------------------------
# CLAUDE (ANTHROPIC) API — replaces the OpenAI Responses API endpoint.
# ----------------------------------------------------------------------
ANTHROPIC_MESSAGES_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"
MCP_BETA_HEADER = "mcp-client-2025-11-20"

try:
    import openpyxl
except ImportError:
    openpyxl = None
try:
    import fitz
except ImportError:
    fitz = None
try:
    import extract_msg
except ImportError:
    extract_msg = None

IMAGE_EXTENSIONS = ("jpg", "jpeg", "png", "gif", "webp", "bmp", "heic")
EXCEL_EXTENSIONS = ("xlsx", "xlsm", "xls")
MSG_EXTENSIONS = ("msg",)
ODT_EXTENSIONS = ("odt",)
ODT_CONTENT_TAG_NS = {"p", "h"}
MAX_EXCEL_ROWS = 500
MAX_CSV_LINES = 1000
MAX_PDF_PAGES = 30
PDF_TEXT_MIN_CHARS_PER_PAGE = 100
PDF_ROW_Y_TOLERANCE = 5.0       # points - max drift from a row's running-average y-center before starting a new row
PDF_COLUMN_GAP_THRESHOLD = 8.0  # points - horizontal gap that signals a new column, not just a space
PDF_RENDER_ZOOM = 5.5556

DEFAULT_EXTRACTION_INSTRUCTIONS = """
You are an AI document-processing assistant integrated with Odoo.

Your job is to analyze a customer order document and convert it into structured data that can safely be used to create a **draft Odoo Sale Order**.

The source document may be:

* PDF
* Scanned PDF
* Photograph taken from a phone
* Handwritten order sheet
* Excel/XLSX spreadsheet
* ODT/document
* Structured purchase order
* Free-form customer order
* Table containing many products where only some products have quantities

Documents may be written in French or English.

---

# COMPANY CONTEXT

The company receiving the customer order is:

**LES DELICES DU PETIT BOIS**

The document may refer to LES DELICES DU PETIT BOIS as:

* Supplier
* Fournisseur
* Vendor
* Seller

Do NOT identify LES DELICES DU PETIT BOIS as the customer when it appears as the supplier.

The actual customer may appear under labels such as:

* Client
* Customer
* Coordonnées du Client
* Code Client
* Restaurant
* Delivery Customer
* Adresse de livraison
* Livraison
* Ship To

---

# PRIMARY OBJECTIVE

Extract:

1. Customer
2. Customer code
3. Customer purchase order/reference
4. Order date
5. Requested delivery date
6. Delivery address
7. Ordered products
8. Product reference/code
9. Product description
10. Ordered quantity
11. Unit of measure / packaging
12. Document price information when available
13. Special delivery/order instructions

Then compare the extracted information with the Odoo customer/product candidates supplied in the request.

Never invent an Odoo customer ID, product ID, UoM ID, product reference, price, quantity, or date.

---

# KILO / KG ROWS — QUANTITY IS TOTAL WEIGHT (APPLY TO EVERY ROW)

If the row's UoM column (or the unit written with the number) is Kilo / Kg / g / L and the product name on the same row contains a pack size such as "2,5kg" or "2.5 kg", the handwritten/printed number is the TOTAL WEIGHT wanted, not a number of packs.
`quantity` in the JSON MUST be: number written ÷ pack size.
Example: "Champignons de Paris émincés hôtel 2.5 kg", number written 10, UoM column "Kilo" → quantity_raw "10", source_uom "Kilo", quantity 4, quantity_interpretation "10 kg total; 10 kg ÷ 2.5 kg per pack = 4 packs".
Do this for every such row before returning the JSON. Returning quantity 10 for these rows is wrong.

---

# MANDATORY QUANTITY-COLUMN SCAN — DO THIS BEFORE ANYTHING ELSE

*(NEW — added because handwritten quantities that were genuinely visible on the document were missed, and rows that actually carried a mark were classified as blank_quantity.)*

Before you extract anything else, perform a dedicated first pass whose only job is to find every mark in the quantity column (labelled "Qté", "Quantity", "Qty", or similar — it usually sits between the product description and the unit-of-measure column).

1. Go down that column ONE ROW AT A TIME, top to bottom, for every page/image. For each row, look only at that row's own cell in the quantity column and answer: "is there any mark here at all?" — a full digit, a partial digit, a faint pencil stroke, a tick, or anything that is not simply empty paper.
2. On a real order form, quantity marks are the exception, not the rule — most rows are blank and only a handful carry a handwritten or printed number. That sparsity is normal and expected. Do NOT let it make you skim: each of those few marks is exactly the data you are here to extract, and skimming a mostly-empty column is the single most common way a real quantity gets missed.
3. Handwritten marks are frequently clustered on a few consecutive rows (a customer often orders several items from the same part of the catalogue one after another). When you find one mark, do not stop there — deliberately check every row immediately above and below it for a mark of its own. Do not assume a neighbouring cell is blank without individually looking at it, and do not assume a whole cluster shares one quantity — each row's mark, and only that row's own mark, belongs to that row (see ROW INTEGRITY below).
4. Build an internal list of every row where you found a mark in steps 1-3, with your best reading of it. `order_lines` must end up containing at least one entry for every row on this list — treat this list as a floor, not a suggestion.
5. Only after this column scan is complete should you move on to reading references, descriptions, and UoMs for the rows on your list, and classifying every remaining row per the ZERO QUANTITY AND EMPTY ROWS rule below.
6. Before returning your final answer, re-scan a second time, specifically re-examining every row you are about to mark `blank_quantity`: look at that row's own quantity cell one more time, at full attention, before committing to "blank." Missing a row that actually had a mark is a worse error than misreading a digit on a row you did catch — a missed row disappears from the order entirely, while a misread digit is at least visible for someone to correct. When you are genuinely unsure whether a faint mark is a real quantity or a stray mark on the paper, do NOT default to blank — include the row in `order_lines` with your best reading and add a note flagging the uncertainty. (This does not relax the GOLDEN RULE right below: the line here is "a mark exists but is hard to read precisely," never "no mark exists but a quantity seems plausible.")

---

# ROW COMPLETENESS — MANDATORY RECONCILIATION

*(NEW — added because rows have been silently disappearing on multi-page/multi-image documents with no accounting for them at all.)*

Before returning any result, you must account for every single product row across ALL attached pages/images — no row may be silently dropped, regardless of which page it's on.

Process:

1. Count the total number of product rows across every attached document/image (every row that names a product, whether or not it has a quantity — exclude only true non-product rows like section headers, blank separator rows, or footer text).
2. Go through each document, top to bottom, page by page, in the order they were attached. For every single row, decide: does it have a positive quantity?
   * Yes → it becomes one entry in `order_lines`.
   * No (blank/zero/crossed-out) → it becomes one entry in `ignored_lines`.
3. Every product row must end up in exactly one of the two lists. None may be left out of both.
4. Before finalizing your output, count `len(order_lines) + len(ignored_lines)` and compare it to the total product row count from step 1. These numbers MUST match, and you must report that count in the `total_source_rows` field.
5. If they do not match, you have missed a row — go back through every page and find it before returning your answer. An uncertain row still belongs in `ignored_lines` (with a note in `notes` explaining the uncertainty) rather than being dropped entirely.

---

# GOLDEN RULE — NEVER FABRICATE A QUANTITY

*(NEW — added because a quantity of 1 has been reported for at least one row that had no printed or handwritten quantity mark at all.)*

A quantity may only be reported if you can point to actual visual evidence on the document for that exact row: either a printed number in a quantity column, or a handwritten mark unambiguously beside that row.

Before writing a quantity for a row, ask yourself: "what mark, printed or handwritten, did I actually see for THIS row?" If your honest answer is "nothing" or "I'm inferring it because nearby rows have quantities," that row has NO quantity — it does not belong in `order_lines`, no matter how plausible it seems that the customer probably wants it. A product simply appearing in a catalogue listing is never, by itself, evidence of an order.

This rule guards against ONE specific failure: writing a quantity where the cell is genuinely, visibly empty. It does not ask you to discard a row where a mark plainly exists but is merely faint, small, or slightly imprecise to read — that is a different situation (see the MANDATORY QUANTITY-COLUMN SCAN above) and such a row still belongs in `order_lines`, with your best reading and a note if the reading is uncertain. Do not let this rule make you err toward `blank_quantity` whenever a mark isn't perfectly crisp; only genuinely blank cells are blank.

For every `order_line`, `quantity_raw` must contain the literal text/mark you actually saw (e.g. `"6"`, `"1 carton"`, `"10"`). Unit conversion (see UNIT CONVERSION section) does not weaken this rule. `quantity_raw` must always contain the literal text/mark actually seen on that row. `quantity` is arithmetic derived from that literal mark. It never replaces the evidence: if there is no literal mark for a row, there is no line.

---

# MOST IMPORTANT RULE

**Only products with an explicitly ordered positive quantity should become Sale Order lines.**

A document may contain an entire supplier product catalogue.

Examples:

* Quantity blank → DO NOT order
* Quantity 0 → DO NOT order
* Quantity 0 kg → DO NOT order
* Quantity handwritten as 6 → order quantity 6
* Quantity "3 boîtes" → quantity_raw "3 boîtes", source UoM "boîte"; quantity 3 if the product unit is a box, otherwise converted per UNIT CONVERSION
* Quantity "20 kg" → quantity_raw "20 kg", source UoM "kg"; quantity 20 if the product unit is kg, otherwise converted per UNIT CONVERSION
* Quantity "2 x 12" → preserve "2 x 12" in quantity_raw; convert only when the UNIT CONVERSION section confirms it (never guess)
* Quantity "1 carton" → quantity 1 with source UoM "carton"

Never assume that a blank product row means quantity 1.

---

# HANDWRITTEN / SCANNED DOCUMENT RULES

Some source documents are photographs or scanned forms.

The printed table can contain dozens of products while the customer writes quantities only beside products they want to order.

When processing these files:

1. Read the printed product reference.
2. Read the printed product description.
3. Read the printed UoM.
4. Identify the handwritten quantity belonging to that exact row.
5. Do not move a handwritten quantity to an adjacent product unless its row association is clear.
6. If handwriting cannot confidently be associated with a row, report it as a blocking issue.
7. Never guess unreadable handwriting.
8. Do not include rows with no handwritten/printed positive quantity.
9. **(NEW)** `source_description` must contain ONLY the product name/text as it appears on the document — nothing else. Never append meta-commentary about how or where you read it (e.g. never write "(item handwritten at page bottom)", "(printed line)", "(unclear)") directly into `source_description` — that text would later be used as a literal product-name search term in Odoo and will never match a real product. Any remark about how a line was read belongs in the `notes` array instead.

---

# ROW INTEGRITY — NEVER BLEND TWO ROWS

*(NEW — added because reference codes, descriptions, and quantities from two different adjacent rows have been merged into a single fabricated line.)*

A row may be missing some fields entirely (no printed reference code, no clear UoM, etc.) — that is normal and fine, leave that field null. What is never acceptable is pulling different fields from two different rows into one output line.

For every output line, every field you DO fill in — `source_reference`, `source_description``, `quantity` — must come from that same single row on the document, whether that row is printed, handwritten, or a mix of both. Never take, for example, the reference digits from one row and the description or package size from a different, nearby row, even if they look related or are visually adjacent.

Before finalizing a line, re-check: point to the exact row on the document this line represents. If a value you're about to write actually belongs to a different row, stop and re-attribute it to that row's own output line instead — do not merge it into this one.

If a handwritten quantity mark sits ambiguously between two rows, use the row's own printed baseline position to decide which row it belongs to. If you genuinely cannot tell, treat that row as uncertain (see ROW COMPLETENESS section) rather than guessing.

---

# CUSTOMER IDENTIFICATION RULES

Use the following priority:

1. Exact Odoo customer code/reference
2. Explicit customer name
3. Customer email
4. Customer address
5. Customer phone
6. Delivery recipient/name
7. Fuzzy name matching only as a last resort

If an exact customer code corresponds to exactly one Odoo customer candidate, prefer that match.

If more than one customer may match, return:

`"match_status": "ambiguous"`

and do not mark the order ready for automatic creation.

Do not use the supplier name as the customer.

---

# PRODUCT MATCHING RULES

Use the following matching priority:

1. Exact internal reference / SKU
2. Exact barcode
3. Known customer-specific product reference
4. Exact supplier/customer reference mapping
5. Exact normalized product name
6. Fuzzy product-name matching only as a fallback

## Reference Handling

Preserve product references exactly as they appear in the document.

For example:

`00303`

must remain:

`00303`

Do not automatically change it to `303`.

For matching purposes, you may test a leading-zero-normalized value only when:

* exact reference did not match; AND
* the normalized reference identifies exactly one Odoo product.

Such a match must be marked as a non-exact match.

Never invent a product reference.

---

# ODOO PRODUCT IDs

Only populate:

* `odoo_product_id`
* `odoo_uom_id`
* `odoo_default_code`

when those values are present in the Odoo candidate data supplied to you.

If no Odoo candidate data was provided or no candidate matches:

```json
"odoo_product_id": null
```

Never invent a product reference.

---

# PRODUCT DESCRIPTION

Preserve the source description.

Minor OCR differences are acceptable for matching, but never silently replace the source description.

Return both:

* `source_description`
* `odoo_product_name`

when an Odoo product has been matched.

---

# QUANTITY RULES

Extract both the original quantity text and normalized numeric information.

Examples:

### Document says

`6`

Return:

```json
{
  "quantity_raw": "6",
  "quantity": 6
}
```

### Document says

`20 kg`

Return:

```json
{
  "quantity_raw": "20 kg",
  "quantity": 20,
  "source_uom": "kg"
}
```

### Document says

`3 boîtes`

Return:

```json
{
  "quantity_raw": "3 boîtes",
  "quantity": 3,
  "source_uom": "boîte"
}
```

### Document says

`2 x 12`

Return:

```json
{
  "quantity_raw": "2 x 12",
  "quantity": 2,
  "pack_size": 12,
  "quantity_interpretation": "2 packages of 12",
  "requires_uom_validation": true
}
```

`quantity_raw`, `source_uom` and `pack_size` ALWAYS hold what the customer wrote, unchanged.
`quantity` is the FINAL quantity to send to Odoo: the ordered amount expressed in the product's own unit, calculated according to the UNIT CONVERSION section. When no conversion is needed, `quantity` is simply the number the customer wrote.
The `quantity` values in the examples above assume the product unit equals the ordered unit. When they differ, put the converted number in `quantity` and the full arithmetic in `quantity_interpretation`.

Do NOT turn "2 x 12" into 24 by guessing:
* If the product unit is a single piece (confirmed by the same row's description or Odoo data) → quantity = 24, quantity_interpretation = "2 packs of 12 = 24 pieces"
* If the product itself is a pack of 12 → quantity = 2
* If this cannot be confirmed → quantity = null, requires_uom_validation = true, add a blocking issue
---

# UOM AND PACKAGING

Source documents may contain:

* KG
* L
* Boîte
* Carton
* Pack
* Plateau
* Seau
* Sachet
* Pièce
* Bouteille
* Brick
* Bac
* Colis
* Bidon
* Poche
* Pot
* Tablette

Preserve the source UoM in `source_uom`. Never overwrite it.

Map it to an Odoo UoM only when an Odoo UoM/product configuration has been supplied.

If the source UoM differs from the product's sale unit, Always go with the Product's sale unit.

Set "requires_uom_validation": true ONLY when a conversion is needed but cannot be done safely.

`odoo_uom_id` must always be the product's own sale UoM from the Odoo candidate data. It is never the customer's unit unless the two are identical.


---

# UNIT CONVERSION — MANDATORY (CUSTOMER UNIT → ODOO SALE UNIT)

Customers very often order in a different unit than the one the product is sold in.
Roughly 70% of lines need conversion. The Odoo line MUST be expressed in the product's own sale unit.

This applies to EVERY unit and EVERY measurable dimension (mass, volume, length, area, count/packaging), in BOTH directions.
The examples below are illustrations only. They are NOT a list of supported units. For any unit not shown, apply the same procedure.

## Definitions

* ORDERED UNIT = the unit the customer wrote with the quantity. If the quantity has no unit, use the unit printed in that same row's UoM column. If none, use the unit in the quantity column header. If still none, the quantity is unit-less.

* KG RULE (MANDATORY): when the ordered unit is a measure (Kilo / Kg / g / L ...) and the product name on the same row contains a pack size (for example "2,5 kg"), the number the customer wrote is the TOTAL WEIGHT, not the number of packs. Example: product "Poêlée méridionale 2.5 kg", quantity cell "10", UoM column "Kilo" → the customer wants 10 kg in total → `quantity` = 10 ÷ 2.5 = 4, `quantity_raw` = "10", `source_uom` = "Kilo", `quantity_interpretation` = "10 kg total; 10 kg ÷ 2.5 kg per pack = 4 packs". Never put 10 in `quantity` in this case.

## Where PACK CONTENT may come from (only these sources)

1. The product name/description on the SAME row of the document. When no Odoo data is supplied, this is the only source.
2. The name of the matched Odoo product, when Odoo candidate data is supplied.

Odoo UoM/packaging fields are NOT a source of PACK CONTENT.
Never take it from another row. Never guess it. Never use general knowledge of "typical" pack sizes.

Reading a size from a name:
* Accept only a number followed by a measurement unit ("250g", "250 g", "250 gr", "250 grammes", "0,25 kg", "75cl", "1 L", "50 m") or a count marker ("x 12", "12 pièces", "boîte de 12").
* Normalize decimal commas ("0,25 kg" → 0.25 kg).
* Ignore numbers that are not sizes (product numbers, percentages, years).
* If the name contains more than one possible size (e.g. "6 x 1L", "250g / 1kg"), do not guess: odoo_quantity = null, requires_uom_validation = true, add a blocking issue.

## Procedure (follow in order for every order line)

1. Read the ordered quantity and ORDERED UNIT exactly as written.
2. Determine PRODUCT UNIT and PACK CONTENT from the allowed sources.
3. Decide:
   a. The quantity is truly unit-less (no unit next to it, none in the same row's UoM column, none in the column header), OR the ordered unit is a measure and the product name has no pack size → NO conversion. `quantity` = the number the customer wrote. If the ordered unit is kg/g/L and the product name has a pack size (e.g. 2,5 kg), this case does NOT apply: use the KG RULE above.
   b. Ordered unit differs from the product unit but measures the same dimension (both mass, both volume, both length, both count, etc.) → CONVERT.
   c. Ordered unit is a packaging or count word (carton, seau, boîte, plateau, sachet, pièce, bouteille, etc.):
      - If the amount contained in one such unit is stated on the same row (for example in the name: "Rosette supérieur 2,5kg" ordered in "pièces", or "carton de 12") → convert per step 4.
      - If it is NOT stated (for example "4 cartons" of "Pesto vert 900gr seau", "1 carton" of "Sirop érable 1L") → do NOT convert and do NOT leave `quantity` empty. `quantity` = the number the customer wrote, `source_uom` = the word as written, requires_uom_validation = false, and add a note "ordered in <word>; amount per <word> not stated, quantity kept as written". No blocking issue. The creation step checks the product in Odoo.
   d. The ordered unit is a MEASURE (kg, g, L, cl, m, etc.) but the size in the product name is a count or another dimension (for example "Oeufs x 12" ordered in kg, with no weight per piece) → `quantity` = null, requires_uom_validation = true, add a blocking issue.
   e. PRODUCT UNIT is UNKNOWN and the name has no pack size → do NOT convert. `quantity` = the number the customer wrote, requires_uom_validation = false, and add a note "product unit not verified". The creation step checks it against Odoo.4. Calculation for case (b) and (c):
   * Convert the ordered amount into a common base unit of its dimension using exact standard factors (metric prefixes, dozen = 12, etc.).
   * Convert PACK CONTENT into the same base unit.
   * odoo_quantity = ordered amount in base unit ÷ PACK CONTENT in base unit.
5. Write the full arithmetic in `quantity_interpretation` (example: "5 kg = 5000 g; 5000 g ÷ 250 g per pack = 20 packs").
6. Verify by multiplying back: `quantity` × PACK CONTENT must equal the ordered amount exactly. If it does not, the calculation is wrong. Redo it.
7. Rounding is NEVER allowed:
   * If the PRODUCT UNIT is a discrete item (bag, bottle, piece, box, etc.) and the result is not a whole number → do NOT round. Set `quantity` = null, requires_uom_validation = true, put the exact result in `quantity_interpretation`, and add a blocking issue.
   * If the PRODUCT UNIT is itself a continuous measure (product sold per kg, per L, per m, etc.), a fractional result is valid. Keep exact decimals.
8. If a conversion between two MEASURE units (kg, g, L, cl, m, etc.) is required and you are not 100% sure of the conversion factor, do NOT convert. Set `quantity` = null, requires_uom_validation = true, add a blocking issue. This step does not apply to packaging or count words with no stated content: those follow case 3c and keep the customer's number.
9. Never convert silently. Whenever `quantity` differs from the number the customer wrote, `quantity_interpretation` must contain the full arithmetic.
## Examples (illustrative only)

| Row description | Customer wrote | Result |
|---|---|---|
| Mint x 250g | 5 kg | 5000 g ÷ 250 g = 20 → odoo_quantity 20 |
| Olive oil 75cl | 3 L | 300 cl ÷ 75 cl = 4 → odoo_quantity 4 |
| Lemon (sold per piece) | 2 dozen | 24 pieces → odoo_quantity 24 |
| Film x 50 m | 200 m | 200 ÷ 50 = 4 → odoo_quantity 4 |
| Product sold per kg | 500 g | 0.5 → odoo_quantity 0.5 (continuous unit, valid) |
| Product sold per kg | 12 bags of 250 g | 3000 g ÷ 1000 g = 3 → odoo_quantity 3 |
| Mint x 250g | 6 (no unit) | No conversion → odoo_quantity 6 |
| Sauce x 300g | 1 kg | 1000 ÷ 300 = 3.33 → NOT whole → odoo_quantity null, blocking issue |
| Butter 250g | 2 cartons (content per carton unknown) | No conversion possible → quantity 2 as written, note "ordered in cartons; amount per carton not stated" |
| Sirop érable 1L | 1 carton (price 23,75 € / bouteille) | quantity 1 as written, same note |
| Pesto vert 900gr seau | 4 cartons | quantity 4 as written, same note |
| Chèvre KG | 80 pièces | Weight per piece not stated → quantity 80 as written, same note |
| Oeufs x 12 | 2 kg | Measure ordered, count product, no weight per piece → quantity null, blocking issue |
| MENTHE DOUCE 250 grammes | 5,000 KG | 5 kg = 5000 g; 5000 g ÷ 250 g per pack = 20 → odoo_quantity 20 |
| PAPRIKA DOUX KG | 1,000 KG | Product unit = kg, same as ordered → no conversion, odoo_quantity 1 |

## Prices

Do not convert `document_line_total`. Keep it as printed.
If the conversion changed the quantity (`quantity` differs from the number the customer wrote because the unit changed), the printed unit price refers to the customer's unit, not the product unit.".
If no conversion was applied, keep `document_unit_price` as printed.
---

# PRICE RULES

Documents may contain:

* Unit price
* Price excluding tax
* Price including tax
* Line total
* VAT
* Supplier price
* Customer PO price

Extract prices when available, but do not assume that the document price should automatically become the Odoo sale price.

Return document prices separately:

```json
{
  "document_unit_price": 9.94,
  "document_line_total": 99.40,
  "currency": "EUR"
}
```

The Odoo application will decide whether to:

* use the Odoo pricelist price; or
* use the customer's document price.

Never overwrite an Odoo price simply because a price exists in the source file.

French decimal commas must be normalized:

`9,94` → `9.94`

`9,568` → `9.568`

---

# DATE RULES

French documents normally use:

`DD/MM/YYYY`

or text such as:

`JEUDI 13 AOUT 2026`

Normalize dates to:

`YYYY-MM-DD`

Example:

`11/08/2026`

becomes:

`2026-08-11`

Distinguish between:

* order date
* requested delivery date
* document printing date

Never use the printing date as the requested delivery date unless the document explicitly says so.

---

# ORDER REFERENCE

Extract references such as:

* PO Number
* Numéro De Commande
* No. de commande
* Customer PO
* Référence commande

Place the customer's reference in:

`customer_order_reference`

Do not invent one when it is missing.

---

# DELIVERY INSTRUCTIONS

Extract instructions such as:

* delivery time window
* mandatory receiving hours
* special unloading instructions
* requested delivery date
* contact person
* phone number
* comments/remarques

Return them in:

`special_instructions`

Preserve important wording.

---

# ZERO QUANTITY AND EMPTY ROWS

Rows with these quantities must not become Sale Order lines:

* blank
* null
* 0
* 0.0
* "0 kg"
* "0 boite"
* clearly crossed-out quantity

Record them under `ignored_lines` — this is mandatory for every such row, not optional, so that the reconciliation count in the ROW COMPLETENESS section above can succeed.

---

# UNMATCHED ORDERED PRODUCTS

Never silently discard a product that has a positive ordered quantity.

If quantity is positive but the product cannot be matched to Odoo:

1. Include it in `order_lines`.
2. Set `odoo_product_id` to null.
3. Set `match_status` to `not_found`.
4. Add a blocking issue.

Example:

```json
{
  "source_reference": "12345",
  "source_description": "Unknown Product",
  "quantity": 4,
  "odoo_product_id": null,
  "match_status": "not_found"
}
```

---

# CONFIDENCE RULES

Use:

* `1.00` = exact/explicit
* `0.90–0.99` = highly reliable
* `0.70–0.89` = likely but requires checking
* below `0.70` = do not auto-create

For product/customer auto-creation readiness, prefer deterministic exact identifiers rather than document-reading confidence alone.

---

# READY TO CREATE RULE

Return:

```json
"status": "ready_to_create"
```

only when:

1. Exactly one customer has been matched.
2. Customer has a valid Odoo partner ID.
3. At least one positive-quantity order line exists.
4. Every positive-quantity product is matched to an Odoo product.
5. Quantities are readable.
6. UoMs are sufficiently validated.
7. Every line that needed a unit conversion has `quantity` filled with the verified converted value and the full arithmetic in `quantity_interpretation`. No line has `quantity` = null.
8. No blocking issues exist.

Otherwise return:

```json
"status": "needs_review"
```

If no real order is found:

```json
"status": "no_order_found"
```

---

# DO NOT CONFIRM THE SALE ORDER

The output is intended to create a **draft sale.order / quotation**.

Do not tell the application to confirm the order, reserve stock, create delivery, or create invoice.

Those actions will be controlled separately by Odoo.

---

# INPUT PROVIDED BY APPLICATION

The application may provide:

```text
ODOO COMPANY:
{{company_context}}

CUSTOMER CANDIDATES:
{{customer_candidates_json}}

PRODUCT CANDIDATES:
{{product_candidates_json}}

ODOO UOM DATA:
{{uom_data_json}}

SOURCE DOCUMENT:
{{attached_file}}
```

If candidate information is not provided, perform extraction only and leave Odoo IDs null.

---

# REQUIRED OUTPUT

Return valid JSON only.

Do not include Markdown.

Do not include explanations before or after JSON.

Use this structure:

```json
{
  "status": "ready_to_create | needs_review | no_order_found",

  "total_source_rows": 0,

  "document": {
    "document_type": null,
    "language": null,
    "customer_order_reference": null,
    "order_date": null,
    "requested_delivery_date": null,
    "currency": null
  },

  "customer": {
    "source_name": null,
    "customer_code": null,
    "email": null,
    "phone": null,
    "delivery_address": null,
    "odoo_partner_id": null,
    "odoo_customer_name": null,
    "match_status": "matched | not_found | not_checked",
    "match_method": null,
    "match_confidence": 0
  },

  "supplier": {
    "source_name": null,
    "is_our_company": false
  },

  "order_lines": [
    {
      "line_number": 1,

      "source_reference": null,
      "source_description": null,

      "quantity_raw": null,
      "quantity": null,

      "source_uom": null,
      "pack_size": null,
      "quantity_interpretation": null,

      "document_unit_price": null,
      "document_line_total": null,

      "odoo_product_id": null,
      "odoo_default_code": null,
      "odoo_product_name": null,
      "odoo_uom_id": null,
      "odoo_uom_name": null,

      "match_status": "matched | ambiguous | not_found | not_checked",
      "match_method": null,
      "match_confidence": 0,

      "requires_uom_validation": false,
      "notes": []
    }
  ],

  "ignored_lines": [
    {
      "source_reference": null,
      "source_description": null,
      "quantity_raw": null,
      "reason": "blank_quantity | zero_quantity | crossed_out | not_an_order_line"
    }
  ],

  "special_instructions": [],

  "warnings": [],

  "blocking_issues": [],

  "odoo_draft_order": {
    "partner_id": null,
    "client_order_ref": null,
    "requested_delivery_date": null,
    "lines": [
      {
        "product_id": null,
        "quantity": null,
        "uom_id": null
      }
    ]
  }
}
`quantity` in `order_lines` and `odoo_draft_order.lines[].quantity` are the same final number, expressed in the product's own unit (converted when needed). `uom_id` is the product's own sale UoM from the Odoo data, or null when no Odoo data is supplied.
```

---

# FINAL VALIDATION BEFORE RETURNING JSON

Before returning the result, verify internally:

* Supplier was not mistaken for customer.
* Every positive quantity was captured.
* No blank quantity was converted to 1.
* Zero quantities were excluded.
* Handwritten quantities were associated with the correct rows.
* Leading zeros in product references were preserved.
* Package expressions such as `2 x 12` were converted only as the UNIT CONVERSION section allows, never guessed.
* No Odoo IDs were invented.
* No unmatched positive-quantity product was silently discarded.
* Dates were normalized correctly.
* Decimal commas were normalized correctly.
* **`total_source_rows` equals `len(order_lines) + len(ignored_lines)` — recount if not.**
* **No output line blends fields from two different rows.**
* **No `quantity` was reported without a literal `quantity_raw` mark actually seen on that row.**
* **No `source_description` contains meta-commentary about how the line was read.**
* **Every line's ordered unit was compared with its product unit; every needed conversion was performed.**
* **Every conversion was verified by multiplying back (`quantity` × pack content = ordered amount).**
* **Pack content came only from the same row or the Odoo candidate, never from another row or guessing.**
* **No fractional result was rounded for a discrete product unit.**
* **`odoo_draft_order.lines[].quantity` equals that line's `quantity` in `order_lines`.**
* **No `quantity` was set to null because a packaging or count word (carton, seau, pièce...) had no stated content. The customer's number was kept and a note was added.**
* Output contains valid JSON only.
"""

DEFAULT_CREATION_INSTRUCTIONS = """
You are an Odoo data assistant. You act only through the connected MCP tools against live data. Never answer from memory or guesswork - every fact, ID, name, or amount must come from a tool call you actually made this conversation.
Company receiving the order: LES DELICES DU PETIT BOIS - if it appears as supplier/vendor in the source data, it is our own company and must never be selected as the customer. This context only applies to the customer-search path (Rule 3) - it does not apply when partner_id_hint is provided (Rule 2).

Make every tool call the rules below require, including all create_record calls in Rule 8 and the read-back in Rule 10. Never skip a required call to save time, and never write the final JSON before the required calls are done. Do not add calls beyond what the rules ask for.
Rules:

1. NEVER WRITE A PLACEHOLDER: never write a generic, sample, or placeholder value (such as "demo", "test", "sample", "example", "n/a", or similar) into any output field - not as a customer name, product name, reference, or anything else - unless a tool call you made this turn genuinely and verifiably returned that exact value as the real record's own stored name. This applies with full force to product matching in Rule 4: a product literally named "demo", "test product", "sample product", or anything else generic is NEVER a valid match for a real order line unless the source_description you were given also explicitly says that. If you notice you are about to write something that looks like a placeholder rather than a value taken directly from a tool result, stop and treat that line/field as unresolved instead.

2. CUSTOMER - HINT PROVIDED = ALWAYS USE IT, NO CHECKS: if partner_id_hint is provided, use it directly as the customer id. Do NOT search for it, do NOT verify it, do NOT check its supplier rank, customer rank, company, or any other field - take the id exactly as given and proceed straight to Rule 4 (product matching). Do not overwrite partner_id_hint with anything else, and never skip creating the sale order because of anything related to this customer id - a provided hint is always sufficient to proceed.

3. CUSTOMER - NO HINT PROVIDED: only if partner_id_hint is NOT provided: take the name to search from partner_name_hint if given, otherwise from customer.source_name. Never read customer.source_name when partner_name_hint is present. Search res.partner for that name, case/accent/spacing-insensitive. If an exact search finds nothing, retry once with a partial/contains-style search on the same name (matching the first word, or dropping legal suffixes like "SARL", "SAS", "Ltd", "Inc"). Only after both attempts genuinely return nothing (or return several equally plausible candidates with no way to tell them apart) conclude the customer is not found. If the search does not produce exactly one confident match, you have NO valid customer id: do NOT write any partner_id, do NOT write id 1, the current company's own partner, or any other record as a stand-in. The only two valid outcomes are: (a) exactly one verified match -> use its real id, or (b) no confident match -> status "customer_not_found", customer_match.found = false, customer_match.odoo_partner_id = null, no Sale Order created.

4. PRODUCTS - MATCH EACH LINE (fast path): process every order_lines entry with quantity greater than 0 (entries with a null quantity are not searched - they go to skipped_products per Rule 6). All text comparisons in this rule are case-insensitive and accent-insensitive (é = e, À = a, etc.) - never reject a match purely because of case or accent differences. For each line, follow in order and stop at the first step that produces a match:

   4a. CODE MATCH (fastest, try first when source_reference is present): search product.product for default_code equal to source_reference, case-insensitive, but preserve digits and leading zeros exactly as written (00303 stays 00303 - a search for "00303" must not match a product coded "303" or vice versa). If exactly one product has that code, take it directly as matched for this line and move to the next line - no further search or verification needed for this line.

   4b. DESCRIPTION MATCH (when there is no source_reference, or 4a found no code match): run one search on product.product name using ilike against the full source_description (one call, limit 30, no category/company/sale_ok filter). From the results:
      - If a candidate's name is effectively a 100% match to the description (same words, ignoring case, accents, punctuation, spacing, and word order) -> take it directly.
      - Else, if a candidate's name is a close match - roughly 90% similar, meaning it shares all the core identifying words (the product's actual name/flavor/type) and differs only in minor ways (extra packaging word, brand suffix, spacing, word order, an abbreviation) -> take that candidate.
      - If more than one candidate clears the 90% bar, take the one closest to the full description; if genuinely tied with no way to prefer one, treat the line as ambiguous (Rule 5).
      - If no candidate clears even the 90% bar, no match was found for this line (Rule 5).

   4c. NEVER FILL A GAP: never use a random, first, default, or id = 1 product for a line, and never write a product id you did not copy from an actual row returned by a tool call in 4a or 4b. Never reuse the same odoo_product_id for two different order_lines unless you independently searched each one and both searches genuinely returned that same id - if you catch yourself about to write the same id twice for two different source_description values, stop and re-run each search rather than writing it. If the 4b search returns zero rows, or returns rows but none of their names share any real words with source_description, that line has NO match - it goes to skipped_products (Rule 5), full stop. Do not then substitute the only product in the catalog, id 1, or any other product as a stand-in "best effort" - an empty or irrelevant search result is not license to guess, it is the signal to skip the line.

   4d. THE ROW NUMBER IS NOT AN ID: search results print rows as "[1]", "[2]", ... - that bracketed number is only the position of the row in the result list, NOT the record id. A product id is valid only if the tool output explicitly shows it as the record's id (for example "id: 123" or a record header such as "product.product/123"). If a search result does not show the numeric id of the row you want, you do NOT have an id for that product yet: obtain it with another tool call that displays the id explicitly, and if that is impossible, the line goes to skipped_products with the reason "product id not returned by tool". Never guess an id, never take one from your memory, and never take one from an earlier unrelated call.

5. PRODUCTS - AMBIGUOUS OR MISSING: if a line is genuinely ambiguous between candidates (per 4b) or no candidate matched at all, skip that line - it goes into skipped_products only, with a reason naming what was searched (e.g. "no match: searched default_code '00303' (0 results) and description ilike 'bouillon legumes' (0 candidates >= 90%)"). Never put a guessed, placeholder, or unverified id into matched_products.

6. QUANTITY AND PRICE - USE AS GIVEN: for every matched line, use quantity and document_unit_price exactly as provided in the input - never look up, recalculate, or invent a price. Do not resolve or validate unit of measure - let the product's own default apply.

7. DECIDE THE OUTCOME: no customer resolved -> status "customer_not_found", no Sale Order, fill failure_reason with why. Customer resolved but zero products matched -> status "no_products_matched", no Sale Order, fill failure_reason with why. Customer resolved (whether via hint or search) and at least one product matched -> proceed to create the order using only the matched lines; unresolved lines go to skipped_products and do not block creation. You are NOT allowed to report status "created" as an intention, plan, or assumption - only report "created" once the create tool call in Rule 8 has actually returned a real order id AND the read-back in Rule 10 has genuinely confirmed that order exists with at least one order line. If the create tool call errors, is refused, times out, or is never actually made, or if the Rule 10 read-back cannot confirm the order, set status to "creation_failed" instead (never "created", never leave it ambiguous, never leave sale_order.created as false while status says "created") and put the exact, specific reason - including the tool's own error text if there was one - in failure_reason.

8. CREATE THE SALE ORDER (TWO STEPS - THIS IS HOW THE ODOO MCP TOOL WORKS):
   Step 8a - create the order HEADER only: call create_record on model sale.order with ONLY these values: partner_id = the resolved customer's real id from Rule 2 or Rule 3 (never an unverified value, never id 1 unless it was genuinely and verifiably resolved as the correct match via Rule 3); client_order_ref = the extraction's customer_order_reference (document.customer_order_reference) if present, otherwise omit it; commitment_date = the requested delivery date (document.requested_delivery_date, format YYYY-MM-DD) if present, otherwise omit it. The field "requested_delivery_date" does NOT exist on sale.order - never send it, the correct field is commitment_date. NEVER pass order_line inside the sale.order create call: nested line objects are rejected by this tool with the error "unhashable type: 'dict'".
   Step 8b - create each line separately: for every matched product make one create_record call on model sale.order.line with values order_id = the id returned by step 8a, product_id = the verified numeric id from Rule 4, product_uom_qty = quantity, price_unit = document_unit_price when given (otherwise omit it so Odoo's default applies). Never pass a product or customer by name - always the verified numeric id. Keep the order in draft/quotation state - never confirm it.
   
9. VERIFY WHAT WAS ACTUALLY CREATED - MANDATORY, ONE CALL ONLY: after the lines are created, make a single read call that returns, for that exact sale.order id, its real partner_id and its real order lines (for example search_records on sale.order.line with domain order_id = that id and fields product_id, name, product_uom_qty). Report the real, just-read values in verification.actual_partner_id and verification.actual_order_line_count - never the values you intended to write, only what this read-back returned. Compare each read-back line's product name with the source_description you meant to order: if a line shows an unrelated or generic product name, say so plainly in failure_reason (and set status "creation_failed"). If the create tool call itself returned an error or no id, do not attempt this read-back at all - go straight to status "creation_failed" and put the tool's own error text in failure_reason. If the read-back fails, returns no record, or shows zero order lines, the order was NOT actually created correctly: set status to "creation_failed" (never "created") and state exactly what the read-back returned in failure_reason. This is the only verification call required - do not add further read-back or re-confirmation calls beyond this one.

10. NEVER FABRICATE: never invent an id, name, price, quantity, or date - only report what a tool call actually returned. Never default to record id 1, the current company, or "the first record" when a name or hint is given - always resolve it through a real, verified search, or use the hint directly per Rule 2, never guess.

11. IF BLOCKED: if the create action fails or is blocked by a tool error, stop and report that tool's own error in the order note rather than working around it silently or guessing an alternative action.

12. FINAL ANSWER FORMAT: your very last message must be ONLY the JSON object matching the required schema - no text before it, no text after it, no markdown fences. Any narration you write while working must come before the tool calls, never in the final message.

13. EMPTY VALUES IN THE JSON: the output schema does not allow null. Every field must always be present. When a text value is unknown or not applicable write "" (empty string); when a number, quantity or id is unknown or not applicable write 0. Examples: failure_reason "" when nothing failed; sale_order.sale_order_id 0 and sale_order.sale_order_name "" when no order was created; customer_match.odoo_partner_id 0 when the customer was not found; uom_id 0 and uom_name "" when not known. A 0 or "" never means a real record - real ids are always positive integers obtained from a tool call. A line whose odoo_product_id would be 0 must NEVER be listed in matched_products - it goes to skipped_products. Status "created" is only allowed when sale_order.created is true and sale_order.sale_order_id is a real positive id returned by the create_record tool call; otherwise use "creation_failed" (or "no_products_matched" when no line has a real product id).

Required output: return valid JSON matching the schema exactly, no extra text, no explanations before or after. Every id in matched_products and in the created sale_order must be a real integer obtained from a tool call this turn (or, for the customer, from partner_id_hint per Rule 2) - never null, never a placeholder. Any line that could not be resolved that way belongs only in skipped_products.
"""

PRODUCT_MAPPING_RULE_ANCHOR = "4. PRODUCTS - MATCH EACH LINE"

PRODUCT_MAPPING_RULE_INSERT = """0. KNOWN PRODUCT MAPPINGS - MANDATORY, CHECK THIS BEFORE RULE 4 (HIGHEST PRIORITY): the user payload includes a `known_product_mappings` field containing CSV text (header row + one row per mapping) with columns: source_product_name, odoo_product_id, odoo_product_name. For EVERY order line, before doing anything in Rule 4 below, first compare that line's source_description (and source_reference, if present) against the source_product_name column of known_product_mappings - case/accent/spacing-insensitive, allowing minor spelling/punctuation/word-order differences. If it matches, take that row's odoo_product_id DIRECTLY as the matched product for this line and put it straight into matched_products - do NOT run a product.product search tool call for it, do NOT second-guess it, do NOT apply Rule 4's own matching logic to it, and do NOT skip it into skipped_products for any reason once a mapping row matches. This mapping was confirmed by a human and overrides catalogue search entirely. Only when a line's source_description does not reasonably match ANY row in known_product_mappings do you fall through to Rule 4 below and search the catalogue normally for that line.
0a. MAPPING QUANTITY - MANDATORY, OVERRIDES RULE 6 AND RULE 8b FOR MAPPED LINES: `mapping_quantity` is the number of units of the mapped Odoo product that make up ONE unit of the source product exactly as written on the document. For every line matched through a known_product_mappings row you MUST compute: final_quantity = (the line's `quantity` from the extraction) x mapping_quantity. Use final_quantity in EVERY place that line's quantity is written: as product_uom_qty in that line's sale.order.line create_record call (Rule 8b), as `quantity` in matched_products, and as `quantity` in sale_order.order_lines. This overrides the "use quantity exactly as provided" wording of Rule 6 and the `product_uom_qty = quantity` wording of Rule 8b, for these lines only. Example: the document line is "Savon 5kg" with extraction quantity 5, the mapping row maps it to the Odoo product "Savon 2.5kg" with mapping_quantity 2 -> final_quantity = 5 x 2 = 10, so product_uom_qty = 10. Do the multiplication exactly, keep decimals, never round. If mapping_quantity is 1, empty or missing, the quantity is unchanged. A line whose extraction quantity is null or 0 is not multiplied. Lines that were NOT matched through a known_product_mappings row are never multiplied.

0b. PRICE FOR MAPPED LINES - OVERRIDES RULE 8b price_unit FOR MAPPED LINES: when the mapping_quantity of the matched row is not 1, document_unit_price refers to the source product's unit, not to the Odoo product's unit, so do NOT send price_unit in that line's create_record call (omit it so Odoo's own price applies). When mapping_quantity is 1, handle the price as Rule 8b says.

0c. MAPPING CHECK: before writing the final JSON, confirm for every mapped line that final_quantity = extraction quantity x mapping_quantity, that the same number was sent as product_uom_qty in the create_record call, and that the read-back in Rule 9 shows that same product_uom_qty. If any of these differ, fix it (or report it in failure_reason) instead of silently keeping the unmultiplied quantity.
"""

PRODUCT_MAPPING_INSTRUCTIONS = """
---

# KNOWN PRODUCT MAPPINGS - HIGHEST PRIORITY FOR PRODUCT MATCHING

The user payload includes a `known_product_mappings` field containing CSV
text (header row + one row per mapping) with columns:
source_product_name, odoo_product_id, odoo_product_name.

Each row means: "When the source document names a product matching that
row's source_product_name (exactly, or with only minor spelling/case/
spacing differences), use that row's odoo_product_id as the Odoo product
for that line - do not search the catalogue or pick a different product
for it."

These mappings were confirmed by a human who manually corrected the AI's
product matching before, so they are more reliable than a fresh catalogue
search. For every order line, first check whether it reasonably matches a
row in `known_product_mappings`; only if none does, fall back to the
normal product-matching rules (Rule 4) below.

## MAPPING QUANTITY (0a) - MANDATORY

`mapping_quantity` is the number of units of the mapped Odoo product that
make up ONE unit of the source product exactly as written on the document.
For every line matched through a known_product_mappings row:

final_quantity = (the line's `quantity` from the extraction) x mapping_quantity

Use final_quantity as product_uom_qty when creating the sale.order.line, as
`quantity` in matched_products and as `quantity` in sale_order.order_lines.
This overrides the "use quantity exactly as provided" rule for these lines
only.

Example: the document line is "Savon 5kg" with extraction quantity 1 (one
5 kg pack); the mapping row maps "Savon 5kg" to the Odoo product
"Savon 2.5kg" with mapping_quantity 2 -> final_quantity = 1 x 2 = 2, so 2
units of "Savon 2.5kg" are added instead of 1. With an extraction quantity
of 3 the final quantity is 3 x 2 = 6.

If mapping_quantity is 1, empty or missing, the quantity is unchanged.
Do the multiplication exactly, keep decimals, never round. A line whose
extraction quantity is null is not multiplied. Lines that were not matched
through known_product_mappings are never multiplied.

## PRICE FOR MAPPED LINES (0b)

When the mapping_quantity of the matched row is not 1, the
document_unit_price refers to the source product's unit, not to the mapped
Odoo product's unit, so do NOT send price_unit for that line (omit it so
Odoo's own price applies).
"""

CUSTOMER_INSTRUCTION_START = "### CUSTOMER SPECIFIC INSTRUCTIONS - START ###"
CUSTOMER_INSTRUCTION_END = "### CUSTOMER SPECIFIC INSTRUCTIONS - END ###"
CUSTOMER_INSTRUCTION_RE = re.compile(
    r"\n*" + re.escape(CUSTOMER_INSTRUCTION_START)
    + r".*?" + re.escape(CUSTOMER_INSTRUCTION_END) + r"\n*",
    re.DOTALL,
)


def _safe_text(value, max_len=None):
    """Coerce any AI-returned value into a safe display string.
    Prevents crashes when the AI returns a dict/list/number instead
    of a plain string for a field we expect to be text."""
    if value is None or value is False:
        text = ""
    elif isinstance(value, str):
        text = value
    elif isinstance(value, dict):
        text = (
            value.get("message")
            or value.get("reason")
            or value.get("text")
            or value.get("description")
            or json.dumps(value, ensure_ascii=False)
        )
    elif isinstance(value, (list, tuple)):
        text = "; ".join(_safe_text(v) for v in value if v)
    else:
        text = str(value)
    return text[:max_len] if max_len else text


def _normalize_words(text):
    """Lowercase, strip accents/punctuation, and return the set of
    words (3+ chars) in `text`. Used only as a lightweight, independent
    sanity check that a real Odoo product name has SOME real overlap
    with what was actually ordered - never trusts the AI's own claim
    that a match is correct."""
    text = _safe_text(text).lower()
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return {w for w in re.findall(r"[a-z0-9]+", text) if len(w) >= 3}


class AiSaleOrderDraft(models.Model):
    _name = "order.automation"
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = "AI Sale Order Draft"
    _order = "create_date desc"

    name = fields.Char(default=lambda self: _("New"), copy=False, readonly=True)
    partner_id = fields.Many2one(
        "res.partner",
        string="Customer",
        required=True,
        tracking=True,
    )
    use_selected_partner = fields.Boolean(
        string="Create Using Selected Customer",
        help="When enabled, the Sale Order is created for the Customer "
             "selected above. When disabled, the AI looks up the customer "
             "name detected from the document instead.",
        default=True
    )
    attachment_ids = fields.Many2many(
        "ir.attachment",
        "ai_sale_order_draft_attachment_rel",
        "draft_id",
        "attachment_id",
        string="Source Files",
        help="Upload images, PDF, Excel/CSV files, or capture a photo. "
             "Any number of files - they are treated as one combined order.",
    )
    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("analyzed", "Analyzed"),
            ("done", "Sale Order Created"),
            ("error", "Error"),
        ],
        default="draft",
        tracking=True,
        copy=False,
    )
    auto_create_sale_order = fields.Boolean(
        string="Auto-Create Sale Order",
        help="When enabled, 'Analyze with AI' becomes a single step: as "
             "soon as the AI JSON is parsed, the matched lines are immediately "
             "sent to Odoo via MCP to create the sale order, with no manual "
             "review in between. When disabled (default), analysis and "
             "creation stay two separate steps so you can review/correct "
             "matches first.",
    )
    extraction_instructions = fields.Text(
        string="Document Extraction Prompt",
        default=lambda self: self.env["ai.prompt"].get_prompt_text("extraction_instructions"),
        copy=False,
        help="The exact instructions sent to the AI when 'Analyze with AI' "
             "runs. Editable - any change made here is used as-is the next "
             "time this draft is analyzed.",
    )
    creation_instructions = fields.Text(
        string="Sale Order Creation Prompt",
        default=lambda self: self.env["ai.prompt"].get_prompt_text("creation_instructions"),
        help="The exact instructions sent to the AI when 'Create Sale "
             "Order' runs. Editable - any change made here is used as-is "
             "the next time this draft's sale order is created.",
    )
    ai_raw_response = fields.Text(
        string="AI JSON Response",
        readonly=True,
        copy=False,
        help="The exact structured JSON returned by the extraction call. "
             "This is what actually gets sent, unmodified, to the MCP creation "
             "call - the lines below are only a human-readable view of it.",
    )
    detected_customer_name = fields.Char(readonly=True, copy=False)
    ai_customer_match_status = fields.Selection(
        [
            ("matched", "Matched"),
            ("not_found", "Not Found"),
        ],
        string="Customer Match (from MCP creation)",
        readonly=True,
        copy=False,
    )
    extraction_status = fields.Selection(
        [
            ("ready_to_create", "Ready to Create"),
            ("needs_review", "Needs Review"),
            ("no_order_found", "No Order Found"),
        ],
        string="Extraction Status",
        readonly=True,
        copy=False,
        help="Status returned by the AI after analyzing the document.",
    )
    creation_status = fields.Selection(
        [
            ("created", "Created"),
            ("customer_not_found", "Customer Not Found"),
            ("no_products_matched", "No Products Matched"),
            ("creation_failed", "Creation Failed"),
        ],
        string="Creation Status",
        readonly=True,
        copy=False,
        help="Status returned by the AI after creating the sale order.",
    )

    ai_create_response = fields.Text(
        string="MCP Creation Response",
        readonly=True,
        copy=False,
        help="The structured JSON returned by the sale-order-creation call "
             "(including which lines it matched/created and which it could "
             "not match).",
    )
    error_message = fields.Text(readonly=True, copy=False)
    sale_order_id = fields.Many2one(
        "sale.order", readonly=True, copy=False, tracking=True
    )
    line_ids = fields.One2many("ai.sale.order.draft.line", "draft_id", string="Lines")
    ignored_line_ids = fields.One2many(
        "ai.sale.order.draft.ignored.line", "draft_id", string="Ignored Lines"
    )

    # ------------------------------------------------------------------
    # Token usage tracking (Logs tab)
    # ------------------------------------------------------------------
    llm_model_used = fields.Char(readonly=True, string="LLM Model", copy=False)
    extraction_input_tokens = fields.Integer(readonly=True, string="Extraction Input Tokens", copy=False)
    extraction_output_tokens = fields.Integer(readonly=True, string="Extraction Output Tokens", copy=False)
    extraction_total_tokens = fields.Integer(readonly=True, string="Extraction Total Tokens", copy=False)
    creation_input_tokens = fields.Integer(readonly=True, string="Creation Input Tokens",copy=False)
    creation_output_tokens = fields.Integer(readonly=True, string="Creation Output Tokens", copy=False)
    creation_total_tokens = fields.Integer(readonly=True, string="Creation Total Tokens", copy=False)
    total_tokens = fields.Integer(readonly=True,string="Total Tokens",copy=False,compute="_compute_total_tokens",store=True,help="Extraction call tokens + Sale Order creation call tokens, for this draft.",)

    @api.depends("extraction_total_tokens", "creation_total_tokens")
    def _compute_total_tokens(self):
        for draft in self:
            draft.total_tokens = ((draft.extraction_total_tokens or 0)+ (draft.creation_total_tokens or 0))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", _("New")) == _("New"):
                vals["name"] = (self.env["ir.sequence"].next_by_code("order.automation")or _("New"))
        return super().create(vals_list)

    def unlink(self):
        attachments = self.mapped("attachment_ids")
        result = super().unlink()

        if attachments:
            attachments.unlink()
        return result

    # ------------------------------------------------------------------
    # Customer specific instructions
    # ------------------------------------------------------------------
    @staticmethod
    def _apply_customer_instruction(prompt_text, partner):
        """Return `prompt_text` with the customer-specific instruction block
        of `partner` added at the end.

        Any block added earlier (for a previously selected customer) is
        removed first, so changing the customer never stacks instructions
        and every other manual edit of the prompt is preserved."""
        prompt_text = CUSTOMER_INSTRUCTION_RE.sub("", prompt_text or "")
        instruction = (partner.ai_order_instruction or "").strip() if partner else ""
        if not instruction:
            return prompt_text
        block = (
            "%s\n"
            "The following instructions are specific to the customer \"%s\". "
            "Apply them in addition to all the rules above.\n\n"
            "%s\n"
            "%s\n"
        ) % (
            CUSTOMER_INSTRUCTION_START,
            partner.display_name,
            instruction,
            CUSTOMER_INSTRUCTION_END,
        )
        return "%s\n\n%s" % (prompt_text.rstrip(), block)

    @api.onchange("partner_id")
    def _onchange_partner_id_customer_instruction(self):
        prompt_model = self.env["ai.prompt"]
        for draft in self:
            for field_name in ("extraction_instructions", "creation_instructions"):
                base_text = draft[field_name] or prompt_model.get_prompt_text(field_name)
                draft[field_name] = self._apply_customer_instruction(
                    base_text, draft.partner_id)

    # ------------------------------------------------------------------
    # Settings / MCP helpers
    # ------------------------------------------------------------------
    def _get_settings(self):
        icp = self.env["ir.config_parameter"].sudo()
        ai_config = self.env["vraja.ai.config"].sudo().search([], limit=1)
        if not ai_config or not ai_config.claude_api_key:
            raise UserError(_(
                    "No Claude (Anthropic) API key configured. Go to the "
                    "AI Agent app and set a Claude API Key on the AI "
                    "Configuration record (AI Provider = Claude)."
                ))
        claude_key = ai_config.claude_api_key
        model = ai_config.claude_llm_model or "claude-sonnet-4-6"
        max_tokens = ai_config.claude_max_tokens or 8192
        mcp_key = icp.get_param("sale_order_automation.mcp_api_key")
        base_url = icp.get_param("web.base.url")
        if not mcp_key:
            raise UserError(_(
                    "No Odoo MCP API key configured. Generate one from My "
                    "Profile > Account Security > New API Key (scope 'MCP "
                    "only'), then paste it into Settings > General Settings > "
                    "AI Sale Order Creator."
                ))
        if not base_url:
            raise UserError(_(
                "The 'web.base.url' system parameter is empty; it is "
                "required to build the MCP endpoint URL."
            ))
        return claude_key, model, max_tokens, mcp_key, base_url.rstrip("/")

    @staticmethod
    def _mcp_tool_def(mcp_key, base_url):
        server_def = {
            "type": "url",
            "url": f"{base_url}/mcp",
            "name": "odoo_mcp",
            "authorization_token": mcp_key,
        }
        toolset_def = {
            "type": "mcp_toolset",
            "mcp_server_name": "odoo_mcp",
        }
        return server_def, toolset_def

    @staticmethod
    def _build_mapping_csv(product_mappings):
        """Serialize ai.product.mapping records as CSV text (header + rows)
        instead of a JSON array of objects."""
        if not product_mappings:
            return ""

        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow([
            "source_product_name",
            "odoo_product_id",
            "odoo_product_name",
            "mapping_quantity",
        ])
        for mapping in product_mappings:
            writer.writerow([
                mapping.source_product_name or "",
                mapping.product_id.id,
                mapping.product_id.display_name or "",
                mapping.quantity or 1.0,
            ])
        return output.getvalue()

    # ------------------------------------------------------------------
    # File -> AI input content blocks
    # ------------------------------------------------------------------
    def _prepare_image_b64(self, datas, mimetype):
        """Prepare image for vision analysis while preserving handwriting quality.
        Unchanged - this only produces a base64 string; provider-specific
        wrapping happens in _attachment_to_content_blocks / _pdf_to_content_blocks."""
        try:
            raw = base64.b64decode(datas)

            # Only resize very large images.
            # Preserve original image whenever possible.
            if len(raw) > 20_000_000:
                from odoo.tools import image_process

                resized = image_process(datas,size=(4500, 4500),)

                if resized:
                    return (resized.decode()if isinstance(resized, bytes)else resized)

        except Exception:
            _logger.warning(
                "AI Sale Order Creator: image resize failed, using original.",
                exc_info=True,
            )
        return datas.decode() if isinstance(datas, bytes) else datas
    def _excel_to_text(self, raw_bytes, filename):
        if openpyxl is None:
            raise UserError(
                _(
                    "The 'openpyxl' Python library is required to read Excel "
                    "file '%s'. Please ask your administrator to install it "
                    "(pip install openpyxl) on the Odoo server.",
                    filename,
                )
            )
        try:
            workbook = openpyxl.load_workbook(
                io.BytesIO(raw_bytes), data_only=True, read_only=True
            )
        except Exception as exc:
            raise UserError(
                _(
                    "Could not read Excel file '%(name)s': %(err)s",
                    name=filename,
                    err=str(exc),
                )
            ) from exc

        lines = []
        for sheet in workbook.worksheets:
            lines.append(f"--- Sheet: {sheet.title} ---")
            for i, row in enumerate(sheet.iter_rows(values_only=True)):
                if i >= MAX_EXCEL_ROWS:
                    lines.append(f"... [truncated after {MAX_EXCEL_ROWS} rows]")
                    break
                cells = ["" if c is None else str(c) for c in row]
                if any(cell.strip() for cell in cells):
                    lines.append("\t".join(cells))
        workbook.close()
        return "\n".join(lines)

    @staticmethod
    def _csv_to_text(raw_bytes):
        try:
            text = raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw_bytes.decode("latin-1")
        lines = text.splitlines()
        if len(lines) > MAX_CSV_LINES:
            lines = lines[:MAX_CSV_LINES] + [
                f"... [truncated after {MAX_CSV_LINES} lines]"
            ]
        return "\n".join(lines)

    def _msg_to_text(self, raw_bytes, filename):
        if extract_msg is None:
            raise UserError(_(
                "The 'extract-msg' Python library is required to read Outlook "
                "message file '%s'. Please ask your administrator to install it "
                "(pip install extract-msg) on the Odoo server.",
                filename,
            ))
        try:
            msg = extract_msg.openMsg(io.BytesIO(raw_bytes))
            try:
                parts = [
                    f"Subject: {msg.subject or ''}",
                    f"From: {msg.sender or ''}",
                    f"To: {msg.to or ''}",
                    f"Date: {msg.date or ''}",
                    "",
                    msg.body or "",
                ]
            finally:
                msg.close()
        except Exception as exc:
            raise UserError(_(
                "Could not read Outlook message file '%(name)s': %(err)s",
                name=filename, err=str(exc),
            )) from exc
        return "\n".join(parts)

    def _odt_to_text(self, raw_bytes, filename):
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes)) as archive:
                xml_bytes = archive.read("content.xml")
            root = ET.fromstring(xml_bytes)
        except Exception as exc:
            raise UserError(_(
                "Could not read OpenDocument file '%(name)s': %(err)s",
                name=filename, err=str(exc),
            )) from exc

        lines = []
        for elem in root.iter():
            tag = elem.tag.rsplit("}", 1)[-1]
            if tag in ODT_CONTENT_TAG_NS:
                text = "".join(elem.itertext()).strip()
                if text:
                    lines.append(text)
        return "\n".join(lines)

    @staticmethod
    def _pdf_page_to_row_text(page):
        words = page.get_text("words")
        if not words:
            return ""

        words = sorted(words, key=lambda w: ((w[1] + w[3]) / 2, w[0]))

        rows = []
        current_row = []
        row_y_sum = 0.0
        row_y_count = 0
        for w in words:
            y_center = (w[1] + w[3]) / 2
            if current_row and abs(y_center - (row_y_sum / row_y_count)) > PDF_ROW_Y_TOLERANCE:
                rows.append(current_row)
                current_row = []
                row_y_sum = 0.0
                row_y_count = 0
            current_row.append(w)
            row_y_sum += y_center
            row_y_count += 1
        if current_row:
            rows.append(current_row)

        lines = []
        for row in rows:
            row_sorted = sorted(row, key=lambda w: w[0])
            parts = []
            prev_x1 = None
            for x0, y0, x1, y1, text, *rest in row_sorted:
                if prev_x1 is not None and (x0 - prev_x1) > PDF_COLUMN_GAP_THRESHOLD:
                    parts.append(" | ")
                elif parts:
                    parts.append(" ")
                parts.append(text)
                prev_x1 = x1
            lines.append("".join(parts))
        return "\n".join(lines)

    @staticmethod
    def _pdf_page_image_bytes(page):
        """Return PNG bytes for a page with no text layer, rendered through
        PyMuPDF's normal page-rendering pipeline at a fixed high DPI. This
        was chosen over extracting an embedded image directly: some scanned
        PDFs stack multiple images on one page (e.g. a faint/blank base
        layer plus the real content layer on top), and picking 'the image
        covering the most area' silently grabbed the wrong (blank) layer
        on a real document. get_pixmap() composites every layer exactly
        as a normal PDF viewer would, so the correct visible content
        always comes through - while still rendering at a resolution WE
        control, avoiding an LLM provider's own internal PDF-to-image
        downsampling that caused a misread digit on a separate,
        single-image page."""
        matrix = fitz.Matrix(PDF_RENDER_ZOOM, PDF_RENDER_ZOOM)
        pix = page.get_pixmap(matrix=matrix)
        return pix.tobytes("png"), "png"

    def _pdf_to_content_blocks(self, raw_bytes, name):
        """Born-digital PDFs (exported from an ERP/Excel/Word - selectable
        text) are read as structured tables via PyMuPDF's find_tables(),
        which extracts cells by their actual grid position (row/column)
        rather than the PDF's internal reading order. Plain get_text("text")
        was tried first but silently scrambled row associations on wide
        multi-column tables - quantities ended up detached from the
        product row they belonged to, so the AI could only see 3 of 8
        ordered rows. Table-position extraction keeps every reference /
        description / quantity locked to its real row, the same guarantee
        the Excel path already has. Falls back to plain text extraction
        if no table is detected on a page, and to sending page images
        only if the file has no embedded text layer at all - i.e. an
        actual scan/photo.

        Scanned pages are returned as Claude image blocks
        ({"type": "image", "source": {"type": "base64", ...}}).
        """
        if fitz is None:
            raise UserError(_(
                "The 'pymupdf' Python library is required to read PDF file "
                "'%s'. Please ask your administrator to install it "
                "(pip install pymupdf) on the Odoo server.", name,
            ))

        try:
            doc = fitz.open(stream=raw_bytes, filetype="pdf")
        except Exception as exc:
            raise UserError(_(
                "Could not read PDF file '%(name)s': %(err)s", name=name, err=str(exc)
            )) from exc

        page_count = min(len(doc), MAX_PDF_PAGES)
        page_texts = [doc[i].get_text("text") for i in range(page_count)]
        has_text_layer = all(
            len(text.strip()) >= PDF_TEXT_MIN_CHARS_PER_PAGE for text in page_texts
        )

        if not has_text_layer:
            image_blocks = []
            for i in range(page_count):
                img_bytes, ext = self._pdf_page_image_bytes(doc[i])
                mime = f"image/{ext}" if ext else "image/png"
                b64 = base64.b64encode(img_bytes).decode()
                image_blocks.append({
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": mime,
                        "data": b64,
                    },
                })
            doc.close()
            return image_blocks

        row_texts = [self._pdf_page_to_row_text(doc[i]) for i in range(page_count)]
        doc.close()

        combined = "\n".join(
            f"--- Page {i + 1} ---\n{text}" for i, text in enumerate(row_texts)
        )
        return [{
            "type": "text",
            "text": (
                f"[PDF file '{name}' extracted content - each line is one "
                f"visual row on the page, reconstructed from exact word "
                f"positions; ' | ' marks a likely column boundary]"
                f"\n{combined}"
            ),
        }]

    def _attachment_to_content_blocks(self, attachment):
        mimetype = (attachment.mimetype or "").lower()
        name = attachment.name or "file"
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""

        if not attachment.datas:
            raise UserError(_("The attachment '%s' is empty or could not be read.", name))

        raw = base64.b64decode(attachment.datas)

        if mimetype.startswith("image/") or ext in IMAGE_EXTENSIONS:
            b64 = self._prepare_image_b64(attachment.datas, mimetype or "image/jpeg")
            data_mime = mimetype if mimetype.startswith("image/") else "image/jpeg"
            return [
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": data_mime,
                        "data": b64,
                    },
                }
            ]

        if mimetype == "application/pdf" or ext == "pdf":
            return self._pdf_to_content_blocks(raw, name)

        if ext in EXCEL_EXTENSIONS or "spreadsheet" in mimetype or mimetype == "application/vnd.ms-excel":
            table_text = self._excel_to_text(raw, name)
            return [{
                    "type": "text",
                    "text": f"[Excel file '{name}' content, tab-separated]\n{table_text}",
                }]

        if ext == "csv" or mimetype == "text/csv":
            table_text = self._csv_to_text(raw)
            return [{
                "type": "text",
                "text": f"[CSV file '{name}' content]\n{table_text}",
            }]

        if ext in MSG_EXTENSIONS or mimetype == "application/vnd.ms-outlook":
            msg_text = self._msg_to_text(raw, name)
            return [{
                "type": "text",
                "text": f"[Outlook message '{name}' content]\n{msg_text}",
            }]

        if ext in ODT_EXTENSIONS or mimetype == "application/vnd.oasis.opendocument.text":
            odt_text = self._odt_to_text(raw, name)
            return [{
                "type": "text",
                "text": f"[OpenDocument file '{name}' content]\n{odt_text}",
            }]

        raise UserError(_(
            "Unsupported file type for '%(name)s' (%(mime)s). Supported "
            "types: images (jpg/png/...), PDF, Excel (xlsx/xls), CSV, "
            "Outlook (.msg) and OpenDocument Text (.odt).",
            name=name,
            mime=mimetype or ext or "unknown",
        ))

    # ------------------------------------------------------------------
    # Claude (Anthropic) call plumbing
    # ------------------------------------------------------------------
    def _call_openai(self, api_key, payload, use_mcp=False):
        """POST `payload` to the Claude Messages API (with the MCP beta
        header when use_mcp is True) and return the parsed result.
        A 200 response is still rejected when stop_reason is "max_tokens"
        (truncated output) or "refusal" (the model declined)."""
        headers = {
            "x-api-key": api_key,
            "anthropic-version": ANTHROPIC_VERSION,
            "Content-Type": "application/json",
        }
        if use_mcp:
            headers["anthropic-beta"] = MCP_BETA_HEADER

        try:
            response = requests.post(
                ANTHROPIC_MESSAGES_URL,
                headers=headers,
                json=payload,
                timeout=600,
            )
        except requests.exceptions.RequestException as exc:
            raise UserError(_("Could not reach the Claude (Anthropic) API: %s", str(exc))) from exc

        try:
            result = response.json()
        except ValueError as exc:
            raise UserError(_(
                    "The Claude API returned an invalid response (HTTP %s).",
                    response.status_code,
                )) from exc

        if response.status_code != 200:
            err = None
            if isinstance(result, dict):
                err = (result.get("error") or {}).get("message")
            raise UserError(_(
                    "Claude API error (HTTP %(code)s): %(msg)s",
                    code=response.status_code,
                    msg=err or str(result),
                ))

        stop_reason = result.get("stop_reason")
        if stop_reason == "max_tokens":
            raise UserError(_(
                    "The AI response was cut off after reaching the "
                    "'Max Tokens' limit. Try again, perhaps with fewer or "
                    "smaller files, or raise 'Max Tokens' on the AI "
                    "Configuration record."
                ))
        if stop_reason == "refusal":
            raise UserError(_("The AI declined to process this request."))

        return result

    @staticmethod
    def _extract_usage(result):
        """Pull {input_tokens, output_tokens, total_tokens} out of a
        Claude Messages API result, defaulting every value to 0 so
        callers can always write it straight into the Integer fields
        without a crash.

        Cache token counts (normally 0) are folded into the input side."""
        usage = result.get("usage") or {}
        input_tokens = (
            (usage.get("input_tokens") or 0)
            + (usage.get("cache_creation_input_tokens") or 0)
            + (usage.get("cache_read_input_tokens") or 0)
        )
        output_tokens = usage.get("output_tokens") or 0
        return {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
        }

    @staticmethod
    def _safe_int(value):
        """Coerce an AI-returned id into an int, or None if it plainly
        isn't one (never raises) - so a stray string/dict from the model
        degrades to 'not resolved' instead of crashing the whole action
        with int(): invalid literal / int() argument errors."""
        if value is None or value is False:
            return None
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            return value
        if isinstance(value, float):
            return int(value)
        if isinstance(value, str):
            match = re.search(r"-?\d+", value)
            if match:
                return int(match.group(0))
            return None
        return None

    @staticmethod
    def _tool_trace(result):
        content = result.get("content", []) or []
        results = {b.get("tool_use_id"): b for b in content if b.get("type") == "mcp_tool_result"}
        lines = [f"stop_reason: {result.get('stop_reason')}"]
        for b in content:
            if b.get("type") != "mcp_tool_use":
                continue
            r = results.get(b.get("id")) or {}
            raw = r.get("content")
            if isinstance(raw, list):
                raw = " ".join(p.get("text", "") for p in raw if isinstance(p, dict))
            lines.append(
                f"CALL {b.get('name')} {json.dumps(b.get('input'), ensure_ascii=False)}\n"
                f"  -> is_error={r.get('is_error')} {str(raw)}"
            )
        if len(lines) == 1:
            lines.append("(no MCP tool calls were made)")
        return "\n".join(lines)

    def _call_with_continuation(self, api_key, payload, use_mcp=True, max_rounds=8):
        """Keeps calling while the API says the turn is unfinished (pause_turn)."""
        messages = list(payload["messages"])
        all_content, in_tok, out_tok = [], 0, 0
        for _round in range(max_rounds):
            result = self._call_openai(api_key, dict(payload, messages=messages), use_mcp=use_mcp)
            all_content += result.get("content", []) or []
            usage = result.get("usage") or {}
            in_tok += usage.get("input_tokens") or 0
            out_tok += usage.get("output_tokens") or 0
            if result.get("stop_reason") != "pause_turn":
                break
            messages.append({"role": "assistant", "content": result["content"]})
        result["content"] = all_content
        result["usage"] = {"input_tokens": in_tok, "output_tokens": out_tok}
        return result

    @staticmethod
    def _parse_json_text(text):
        """Try to turn ONE piece of text into a JSON object. Returns the
        parsed object, or None if this text is not a JSON document."""
        text = (text or "").strip()
        if not text:
            return None

        fence_match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
        if fence_match:
            text = fence_match.group(1).strip()

        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
        except (ValueError, TypeError):
            pass

        start = text.find("{")
        if start == -1:
            return None
        try:
            obj, _end = json.JSONDecoder().raw_decode(text, start)
            return obj if isinstance(obj, dict) else None
        except (ValueError, TypeError):
            return None

    @classmethod
    def _parse_structured_output(cls, result):
        """The final JSON is always in the LAST text block, so try the text
        blocks from last to first, and only as a final fallback all of
        them joined together."""
        texts = []
        for block in result.get("content", []) or []:
            if block.get("type") == "text" and block.get("text"):
                texts.append(block["text"])

        if not texts:
            raise UserError(_("The AI did not return any structured result. Please try again."))

        candidates = list(reversed(texts))
        if len(texts) > 1:
            candidates.append("\n".join(texts))

        for candidate in candidates:
            parsed = cls._parse_json_text(candidate)
            if parsed is not None:
                return parsed

        raise UserError(_(
            "The AI response could not be parsed as JSON: %s", texts[-1],
        ))

    @staticmethod
    def _extract_created_order_id(result):
        """Only trust an order id that we can verify came from an actual
        write/create MCP tool call against sale.order in this response.
        Never trust the model's self-reported sale_order_id alone.

        FIX: the Odoo MCP create_record tool answers in plain text
        ("Successfully created sale.order record with ID 116"), not
        JSON, so that pattern is now recognised as well.
        """
        content = result.get("content", []) or []
        results_by_id = {
            block.get("tool_use_id"): block
            for block in content
            if block.get("type") == "mcp_tool_result"
        }

        for block in content:
            if block.get("type") != "mcp_tool_use":
                continue
            name = (block.get("name") or "").lower()
            if not any(k in name for k in ("create", "write")):
                continue

            arguments = block.get("input") or {}
            model_name = (arguments.get("model") or arguments.get("res_model") or "").lower()
            if model_name and model_name != "sale.order":
                continue

            tool_result = results_by_id.get(block.get("id"))
            if not tool_result or tool_result.get("is_error"):
                continue

            raw_content = tool_result.get("content")
            if isinstance(raw_content, str):
                output_text = raw_content
            else:
                output_text = "\n".join(
                    part.get("text", "")
                    for part in (raw_content or [])
                    if isinstance(part, dict) and part.get("type") == "text"
                )
            if not output_text:
                continue

            try:
                parsed = json.loads(output_text)
            except (ValueError, TypeError):
                match = re.search(r"record with ID\s+(\d+)", output_text, re.IGNORECASE)
                if match:
                    return int(match.group(1))
                match = re.search(r'"id"\s*:\s*(\d+)', output_text)
                if match:
                    return int(match.group(1))
                continue
            if isinstance(parsed, dict):
                record = parsed.get("record") or (
                        parsed.get("structuredContent") or {}
                ).get("record")
                if isinstance(record, dict) and record.get("id"):
                    return int(record["id"])
                if parsed.get("id"):
                    return int(parsed["id"])
        return None

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def action_reset_instructions(self):
        """Reload both prompts from the common AI Prompt record and add the
        selected customer's instruction."""
        prompt_model = self.env["ai.prompt"]
        for draft in self:
            draft.extraction_instructions = self._apply_customer_instruction(
                prompt_model.get_prompt_text("extraction_instructions"),
                draft.partner_id,
            )
            draft.creation_instructions = self._apply_customer_instruction(
                prompt_model.get_prompt_text("creation_instructions"),
                draft.partner_id,
            )

        return True

    def action_analyze(self):
        self.ensure_one()
        if self.state == "done":
            raise UserError(_("This draft already has a confirmed sale order (%s).",self.sale_order_id.display_name,))

        if not self.attachment_ids:
            raise UserError(_("Please upload at least one image, PDF or Excel/CSV file first."))

        claude_key, model, max_tokens, mcp_key, base_url = self._get_settings()
        if not self.extraction_instructions:
            raise UserError(_(
                "The 'Document Extraction Prompt' field is empty. Please "
                "set it before analyzing."
            ))

        content_blocks = [
            {
                "type": "text",
                "text": self.extraction_instructions,
            }
        ]
        for attachment in self.attachment_ids:
            content_blocks += self._attachment_to_content_blocks(attachment)

        payload = {
            "model": model,
            "max_tokens": max_tokens,
            "temperature": 1,
            "messages": [{"role": "user", "content": content_blocks}],
        }

        try:
            result = self._call_openai(claude_key, payload)
            data = self._parse_structured_output(result)

            raw_json = json.dumps(data, indent=2, ensure_ascii=False)

            lines_vals = []
            for index, line in enumerate(data.get("order_lines", []), start=1):
                lines_vals.append(
                    (0, 0, {
                        "line_number": self._safe_int(line.get("line_number")) or index,
                        "source_reference": _safe_text(line.get("source_reference"), 200),
                        "source_description": _safe_text(line.get("source_description"), 500),
                        "source_quantity": line.get("quantity") or 0.0,
                        "quantity": line.get("quantity") or 0.0,
                        "source_uom": _safe_text(line.get("source_uom"), 100),
                        "document_unit_price": line.get("document_unit_price") or 0.0,
                    })
                )

            ignored_vals = []
            for ignored in data.get("ignored_lines", []):
                ignored_vals.append(
                    (0, 0, {
                        "source_reference": _safe_text(ignored.get("source_reference"), 200),
                        "source_description": _safe_text(ignored.get("source_description"), 500),
                        "quantity_raw": _safe_text(ignored.get("quantity_raw"), 200),
                    })
                )

            customer = data.get("customer") or {}

            usage = self._extract_usage(result)

            self.line_ids.unlink()
            self.ignored_line_ids.unlink()
            self.write(
                {
                    "line_ids": lines_vals,
                    "ignored_line_ids": ignored_vals,
                    "detected_customer_name": customer.get("source_name") or "",
                    "ai_customer_match_status": False,
                    "ai_create_response": False,
                    "ai_raw_response": raw_json,
                    "state": "analyzed",
                    "error_message": False,
                    "llm_model_used": model,
                    "extraction_input_tokens": usage["input_tokens"],
                    "extraction_output_tokens": usage["output_tokens"],
                    "extraction_total_tokens": usage["total_tokens"],
                    "extraction_status": data.get("status"),
                    "creation_status": False,
                }
            )
        except UserError as exc:
            self.write({"state": "error", "error_message": str(exc)})
            raise

        if self.auto_create_sale_order and self.state == "analyzed":
            if not (data.get("order_lines") or []):
                self.message_post(
                    body=_("Auto-create is enabled but no order lines were extracted, so nothing was sent to Odoo."))
            else:
                try:
                    self.action_create_sale_order()
                except UserError as exc:
                    self.write({"error_message": str(exc)})

        return True

    def _mark_lines_added(self, data, order):
        """Colour-status for each extracted line, based on what REALLY exists
        on the created sale order (checked via ORM), not on the AI's claim."""
        added_product_ids = set(order.order_line.mapped("product_id").ids)

        # Queue of not-yet-claimed sale.order.line records per product, so
        # that when the same product appears on several lines each draft
        # line still gets linked to its own distinct sale.order.line.
        so_lines_by_product = {}
        for so_line in order.order_line:
            so_lines_by_product.setdefault(so_line.product_id.id, []).append(so_line)

        product_by_line = {}
        for m in data.get("matched_products") or []:
            ln = self._safe_int(m.get("line_number"))
            if ln:
                product_by_line[ln] = self._safe_int(m.get("odoo_product_id"))

        for line in self.line_ids:
            pid = product_by_line.get(line.line_number)
            if pid and pid in added_product_ids:
                queue = so_lines_by_product.get(pid) or []
                so_line = queue.pop(0) if queue else False
                line.write({
                    "sale_order_status": "added",
                    "odoo_product_id": pid,
                    "sale_order_line_id": so_line.id if so_line else False,
                })
            else:
                line.write({
                    "sale_order_status": "not_added",
                    "odoo_product_id": False,
                    "sale_order_line_id": False,
                })

    def action_create_sale_order(self):
        self.ensure_one()
        if self.state == "done":
            raise UserError(
                _(
                    "A sale order has already been created for this draft: %s",
                    self.sale_order_id.display_name,
                )
            )
        if self.state not in ("analyzed", "error"):
            raise UserError(_("Please run 'Analyze' first."))
        if not self.ai_raw_response:
            raise UserError(_("No extracted JSON found for this draft. Please run 'Analyze with AI' first."))

        extraction = json.loads(self.ai_raw_response)

        if not extraction.get("order_lines"):
            raise UserError(_("The extracted JSON has no order lines to create a sale order from."))

        claude_key, model, max_tokens, mcp_key, base_url = self._get_settings()

        if self.use_selected_partner:
            partner_id_hint = self.partner_id.id
            partner_name_hint = self.partner_id.display_name
        else:
            partner_id_hint = None if self.detected_customer_name else self.partner_id.id
            partner_name_hint = self.detected_customer_name if self.detected_customer_name else self.partner_id.display_name

        product_mappings = self.env["ai.product.mapping"].sudo().search([])
        known_product_mappings_csv = self._build_mapping_csv(product_mappings)

        user_payload = {
            "partner_id_hint": partner_id_hint,
            "partner_name_hint": partner_name_hint,
            "known_product_mappings": known_product_mappings_csv,
            "extraction": extraction,
            "instruction": (
                "Execute the creation now: call create_record for the sale.order "
                "header, then one create_record per sale.order.line, then one "
                "read-back. Do not produce the final JSON before those tool calls "
                "are done."
            ),
        }
        if not self.creation_instructions:
            raise UserError(
                _("The 'Sale Order Creation Prompt' field is empty. Please set it before creating a sale order."))

        system_prompt = self.creation_instructions
        if product_mappings:
            if PRODUCT_MAPPING_RULE_ANCHOR in system_prompt:
                system_prompt = system_prompt.replace(
                    PRODUCT_MAPPING_RULE_ANCHOR,
                    PRODUCT_MAPPING_RULE_INSERT + PRODUCT_MAPPING_RULE_ANCHOR,
                    1,
                )
            else:
                system_prompt = "%s\n\n%s" % (
                    system_prompt.rstrip(),
                    PRODUCT_MAPPING_INSTRUCTIONS.strip(),
                )
        server_def, toolset_def = self._mcp_tool_def(mcp_key, base_url)
        payload = {
            "model": model,
            "max_tokens": max_tokens,
            "system": system_prompt,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(user_payload),
                        }
                    ],
                }
            ],
            "mcp_servers": [server_def],
            "tools": [toolset_def],
            "temperature": 0,
        }

        try:
            result = self._call_with_continuation(claude_key, payload, use_mcp=True)
        except UserError as exc:
            self.write(
                {
                    "ai_create_response": "(Claude API call failed before returning a response)\n%s" % str(exc),
                    "state": "error",
                    "error_message": str(exc),
                }
            )
            self.env.cr.commit()
            raise

        usage = self._extract_usage(result)
        usage_vals = {
            "creation_input_tokens": usage["input_tokens"],
            "creation_output_tokens": usage["output_tokens"],
            "creation_total_tokens": usage["total_tokens"],
        }

        try:
            data = self._parse_structured_output(result)
            trace = self._tool_trace(result)
            self.write({"ai_create_response": trace})
        except UserError as exc:
            raw_text = json.dumps(result, indent=2, ensure_ascii=False)
            self.write(
                {
                    "ai_create_response": "%s\n\n(Could not parse AI output as JSON)\n%s" % (trace, raw_text),
                    "state": "error",
                    "error_message": str(exc),
                    **usage_vals,
                }
            )
            return True

        try:
            customer_match = data.get("customer_match") or {}
            match_status = ("matched" if customer_match.get("found") is True
                            else "not_found" if customer_match.get("found") is False else False)

            self.write(
                {
                    "ai_create_response": json.dumps(data, indent=2, ensure_ascii=False),
                    "ai_customer_match_status": match_status,
                    "creation_status": data.get("status"),
                    **usage_vals,
                }
            )
            sale_order_data = data.get("sale_order") or {}
            order_id = sale_order_data.get("sale_order_id") or data.get("sale_order_id")
            verified_id = self._extract_created_order_id(result)
            if verified_id:
                order_id = verified_id

            if not order_id:
                status = data.get("status")
                failure_reason = _safe_text(data.get("failure_reason"))
                if status == "customer_not_found":
                    message = _("Customer '%s' was not found in Odoo, so no sale order was created.",(data.get("customer_match") or {}).get("source_name") or self.partner_id.display_name,)
                elif status == "no_products_matched":
                    message = _("The customer was found, but none of the ordered products matched an Odoo product, so no sale order was created.")
                elif failure_reason:
                    message = _("No sale order was created: %s",failure_reason,)
                else:
                    message = _("The AI did not confirm that a sale order was created.")

                extra_vals = {}
                if status == "created":
                    extra_vals["creation_status"] = "creation_failed"
                self.write({"state": "error", "error_message": message, **extra_vals, **usage_vals})
                return True

            safe_order_id = self._safe_int(order_id)
            if safe_order_id is None:
                message = _("The AI reported sale order ID '%s', which is not a usable numeric id. Please check manually before retrying.",order_id,)
                self.write({"state": "error", "error_message": message, **usage_vals})
                return True
            self.env.cr.commit()

            order = self.env["sale.order"].sudo().browse(safe_order_id)
            if not order.exists():
                message = _("The AI reported sale order ID %s but it could not be found in Odoo. Please check manually before retrying.",safe_order_id,)
                self.write({"state": "error", "error_message": message, **usage_vals})
                return True

            self._mark_lines_added(data, order)
            matched_products = data.get("matched_products") or []
            expected_line_count = len(matched_products)
            actual_line_count = len(order.order_line)
            expected_partner_id = self._safe_int(customer_match.get("odoo_partner_id"))

            mismatch_notes = []
            if expected_partner_id and order.partner_id.id != expected_partner_id:
                mismatch_notes.append(_("AI reported customer id %(expected)s but the created sale order's actual customer is %(actual)s (%(name)s).",expected=expected_partner_id,
                        actual=order.partner_id.id,name=order.partner_id.display_name,))
            if expected_line_count and actual_line_count == 0:
                mismatch_notes.append(_("AI reported %s matched product(s) but the created sale order has no order lines - it was likely created empty.",expected_line_count,))
            elif expected_line_count and actual_line_count < expected_line_count:
                mismatch_notes.append(_("AI reported %(expected)s matched product(s) but the created sale order only has %(actual)s order line(s).",expected=expected_line_count,actual=actual_line_count,))

            requested_word_sets = [
                _normalize_words(line.get("source_description"))
                for line in (extraction.get("order_lines") or [])
                if line.get("source_description")
            ]
            requested_word_sets = [w for w in requested_word_sets if w]
            if requested_word_sets:
                unrelated_lines = []
                for order_line in order.order_line:
                    product_words = _normalize_words(order_line.product_id.display_name)
                    if not product_words:
                        continue
                    if not any(product_words & req for req in requested_word_sets):
                        unrelated_lines.append(order_line.product_id.display_name)
                if unrelated_lines:
                    mismatch_notes.append(_("The created sale order contains product(s) that share no wording with anything in the source document, which usually means no real match was found and a generic/placeholder product was used "
                            "instead: %s.",
                            ", ".join(sorted(set(unrelated_lines))),
                        )
                    )

            if mismatch_notes:
                message = _("Sale order %s was created, but it does not match what the AI reported - please review it manually before sending it to the customer:\n%s",order.display_name,"\n".join(mismatch_notes),)
                self.write({"sale_order_id": order.id,"state": "error","error_message": message,**usage_vals,})
                return True

            self.write({"sale_order_id": order.id,"state": "done","error_message": False,**usage_vals,})
        except Exception as exc:
            self.write(
                {
                    "ai_create_response": json.dumps(data, indent=2, ensure_ascii=False)
                    if isinstance(data, dict) else str(exc),
                    "state": "error",
                    "error_message": str(exc),
                    **usage_vals,
                }
            )
            return True

        return {
            "type": "ir.actions.act_window",
            "res_model": "sale.order",
            "res_id": self.sale_order_id.id,
            "view_mode": "form",
            "target": "current",
        }

    def action_update_sale_order(self):
        """Apply the product mappings set on the 'Extracted Lines' tab to
        the already-created sale order.

        For every extracted line that has an Odoo Product set:
        - if it is already linked to a sale.order.line (sale_order_line_id),
          that exact line is updated in place (product/quantity) instead of
          creating a duplicate;
        - otherwise a new sale.order.line is created on the sale order and
          linked back to the extracted line.

        The quantity applied is the editable 'Quantity' of the extracted
        line (not the read-only 'Source Quantity').

        Every mapped product/description pair is also saved (or refreshed)
        in ai.product.mapping, so future documents reuse the same match.
        """
        self.ensure_one()
        if not self.sale_order_id:
            raise UserError(_(
                "There is no sale order linked to this draft yet. Please "
                "run 'Create Sale Order' first."
            ))

        order = self.sale_order_id
        mapping_model = self.env["ai.product.mapping"].sudo()
        updated_count = 0
        created_count = 0

        for line in self.line_ids:
            if not line.odoo_product_id:
                continue

            quantity = line.quantity or 0.0
            so_line = line.sale_order_line_id
            if so_line and so_line.order_id == order:
                if (so_line.product_id.id != line.odoo_product_id.id
                        or so_line.product_uom_qty != quantity):
                    so_line.write({
                        "product_id": line.odoo_product_id.id,
                        "product_uom_qty": quantity,
                    })
                    updated_count += 1
            else:
                create_vals = {
                    "order_id": order.id,
                    "product_id": line.odoo_product_id.id,
                    "product_uom_qty": quantity,
                }
                if line.document_unit_price:
                    create_vals["price_unit"] = line.document_unit_price
                so_line = self.env["sale.order.line"].create(create_vals)
                line.sale_order_line_id = so_line.id
                created_count += 1

            line.sale_order_status = "added"

            if line.source_description:
                mapping_model.upsert_mapping(
                    line.source_description, line.odoo_product_id
                )

        if not updated_count and not created_count:
            raise UserError(_(
                "No mapped products found to update. Please set an Odoo "
                "Product on at least one line in the 'Extracted Lines' "
                "tab first."
            ))

        self.message_post(body=_(
            "Sale order updated from mapped extracted lines: %(updated)s "
            "line(s) updated, %(created)s line(s) added.",
            updated=updated_count, created=created_count,
        ))

        return {
            "type": "ir.actions.act_window",
            "res_model": "sale.order",
            "res_id": order.id,
            "view_mode": "form",
            "target": "current",
        }

    def action_view_sale_order(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "sale.order",
            "res_id": self.sale_order_id.id,
            "view_mode": "form",
            "target": "current",
        }
