"""Preserve historical business data while normalizing obsolete transient wizard options."""
def migrate(cr, version):
    """Route old transient choices to the supported unified export operation."""
    cr.execute("UPDATE shopify_operations SET import_operations='export_products' WHERE import_operations IN ('update_product_details','update_prices')")
