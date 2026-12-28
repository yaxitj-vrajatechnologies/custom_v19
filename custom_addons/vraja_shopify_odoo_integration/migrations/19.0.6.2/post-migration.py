"""Normalize known Shopify address identifiers without merging or deleting contacts."""
def migrate(cr, version):
    """Remove only the known MailingAddress GID wrapper; preserve all partner rows."""
    cr.execute("""UPDATE res_partner
        SET shopify_address_id = substring(shopify_address_id from '^gid://shopify/MailingAddress/([0-9]+)')
        WHERE shopify_instance_id IS NOT NULL
          AND shopify_address_id ~ '^gid://shopify/MailingAddress/[0-9]+(\\?[^#]*)?$'""")
