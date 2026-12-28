"""Common failure reporting boundary; callers invoke after their work savepoint."""
import logging
import re

_logger = logging.getLogger(__name__)
OPERATIONS = [
    ('payout_import','Payout import'), ('settlement_import','Settlement import'), ('dispute_import','Dispute import'), ('settlement_post','Settlement accounting'), ('settlement_clear','Settlement clearing'), ('settlement_bank','Bank payout match'), ('bundle_import','Bundle import'),
    ('authorization', 'Authorization'), ('product_import', 'Product import'),
    ('product_export', 'Product export'), ('product_update', 'Product update'),
    ('customer_import', 'Customer import'), ('order_import', 'Unshipped order import'),
    ('shipped_import', 'Shipped order import'), ('cancel', 'Cancelled order import'),
    ('inventory_export', 'Inventory export'), ('inventory_import', 'Inventory import'),
    ('fulfillment', 'Fulfillment export'), ('tracking', 'Tracking update'),
    ('invoice', 'Invoice creation'), ('invoice_post', 'Invoice posting'),
    ('payment', 'Payment registration'), ('reconcile', 'Payment reconciliation'),
    ('refund', 'Refund processing'), ('return', 'Return processing'),
    ('gateway', 'Payment gateway import'), ('risk', 'Order risk'),
    ('scheduled', 'Scheduled action'), ('other', 'Other operation'),
]


def category(message):
    """Classify a failure without copying remote response content."""
    value = str(message or '').lower()
    for key, words in [
        ('authorization', ('401', '403', 'token', 'authorization', 'credential', 'scope')),
        ('throttling', ('429', 'throttl')), ('connectivity', ('network', 'timeout', 'http 5')),
        ('product mapping', ('product', 'sku', 'variant')), ('warehouse mapping', ('warehouse', 'location')),
        ('accounting', ('invoice', 'payment', 'credit', 'reconcil', 'journal')),
        ('configuration', ('configur', 'mapping', 'enable')),
    ]:
        if any(word in value for word in words):
            return key
    return 'validation'


def safe_message(message, instance):
    """Strip credentials and refuse raw payload-like messages for notification content."""
    value = str(message or '').strip()
    for secret in (instance.shopify_pwd, instance.shopify_secret_key, instance.shopify_api_key):
        if secret:
            value = value.replace(secret, '[redacted]')
    if not value or re.search(r'(?i)authorization\s*:|access.token\s*[:=]|bearer\s|[{}<>]|https?://|[\w.+-]+@[\w.-]+', value):
        return 'Processing failed; inspect the restricted transaction log.'
    return value[:500]


def report(instance, operation, reference, error=False, log=False, final=True):
    """Persist an alert or resolve the matching alert without interrupting business processing."""
    if not instance or not instance.graphql_alert_enabled:
        return
    try:
        with instance.env.cr.savepoint():
            instance.env['shopify.failure.alert'].with_company(instance.company_id)._record_result(
                instance, operation, str(reference), error, log, final)
    except Exception:
        _logger.exception('Shopify alert recording failed for instance %s', instance.id)
