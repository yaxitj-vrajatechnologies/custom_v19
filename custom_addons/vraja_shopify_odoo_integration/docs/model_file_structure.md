# Model-based file convention — 19.0.3.2

The technical addon remains vraja_shopify_odoo_integration. This is a structural refactor of 19.0.3.1, not a change in business functionality.

Every ORM model (persistent and transient) is defined or extended in exactly one Python file. A model technical name is converted to the filename by replacing dots with underscores. Examples: sale.order -> models/sale_order.py; shopify.product.listing -> models/shopify_product_listing.py; shopify.graphql.refund -> models/shopify_graphql_refund.py; shopify.operations -> wizard/shopify_operations.py.

- All existing 86 model/extension class declarations and their method bodies were preserved, regrouped by technical model. The same-model ordering of inherited classes is retained deliberately to preserve Odoo's super() method chain. Some model files therefore contain multiple extension classes for the same technical model, with distinct descriptive Python class names.
- Shared non-model helpers (transport, queries, queue processing, action helpers, validation and constants) live under graphql/. These files contain no Odoo model declarations.
- Every model's views and actions were regrouped in matching XML filenames. Shared menus remain in views/menu_item.xml; scheduler records in data/ir_cron.xml; sequences in data/ir_sequence.xml; product defaults in data/product_product.xml; record rules in security/ir_rule.xml.
- All original 170 data/view/security/cron XML records, external IDs, contents and noupdate flags are preserved. Manifest load order is adjusted to satisfy local references. Existing Odoo model names, fields, access CSV entries, technical addon name, methods and business configuration are unchanged.
- The bundled Shopify vendor library was left unchanged. It is a non-Odoo-model compatibility dependency, not subject to the ORM file naming convention. No REST code removal was attempted.
- See model_file_mapping.tsv for the original and new class/file locations.

## Validation
39 standalone tests pass: the prior 36 GraphQL/allocation tests and 3 new model structure tests. AST comparison confirmed 86 original class bodies (268 methods) were retained, normalizing descriptive class-name changes and logger identifiers. Static import checks found no unresolved global references. XML structural comparison checked all 170 records and noupdate flags. Live Odoo 19 installation/upgrade and Shopify staging acceptance remain required; no live runtime available.

## Upgrade
Back up the staging database and filestore. Replace the complete existing addon directory with the newly packaged directory (do not merge or leave obsolete Python files or old phase XML files behind). Restart Odoo and upgrade the same module vraja_shopify_odoo_integration to 19.0.3.2. Custom external addons importing internal Python classes or helpers by their old file paths must adjust to the new paths using the mapping. No Odoo technical model or external XML ID renaming is required.
