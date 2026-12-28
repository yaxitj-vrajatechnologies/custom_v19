"""Pure retry policy and shared failure boundary (no ORM declarations)."""
import logging
import math
import random
from .client import GraphQLError
from .alerts import report, safe_message

_logger = logging.getLogger(__name__)
TEMPORARY = {'connectivity', 'throttle', 'server', 'contention'}
TARGETS = {
    'shopify.settlement.job': ('other','settlement'),
    'product.data.queue.line': ('product_import', 'product'),
    'customer.data.queue.line': ('customer_import', 'customer'),
    'order.data.queue.line': ('order_import', 'order'),
    'inventory.data.queue.line': ('inventory_export', 'inventory'),
    'shopify.graphql.inbound.job': ('other', 'inbound'),
    'shopify.graphql.outbound.job': ('other', 'outbound'),
    'shopify.graphql.inventory.adjustment': ('inventory_import', 'adjustment'),
    'sale.order': ('invoice', 'workflow'),
}


def classify(error, outbound=False):
    """Classify structured transport errors and SQL retryable contention without parsing raw payloads."""
    if not error:
        return 'none'
    if outbound:
        return 'uncertain'
    kind = getattr(error, 'retry_category', None)
    if kind:
        return kind
    if getattr(error, 'pgcode', None) in ('40001', '40P01', '55P03'):
        return 'uncertain' if outbound else 'contention'
    if outbound:
        return 'uncertain'
    return 'manual'


def delay_seconds(attempt, initial, maximum, multiplier, strategy, jitter=False, retry_after=0, random_value=None):
    """Return bounded exponential or fixed delay; server minimum may exceed local cap."""
    base = initial * 60
    cap = maximum * 60
    if strategy == 'exponential':
        for _ in range(max(0, min(attempt - 1, 1000))):
            base = min(cap, base * multiplier)
            if base >= cap:
                break
    base = min(cap, base)
    if jitter:
        sample = random.random() if random_value is None else random_value
        base = min(cap, base * (1 + .2 * min(1, max(0, sample))))
    return math.ceil(max(base, retry_after or 0))


def outcome(instance, operation, reference, target, error=False, log=False, outbound=False):
    """Record the processing result outside the failed savepoint, then notify once."""
    retry = False
    try:
        with instance.env.cr.savepoint():
            retry = instance.env['shopify.retry.record']._capture(instance, operation, str(reference), target, error, log, outbound)
            final = not retry or (retry.state not in ('scheduled', 'waiting', 'queued', 'processing', 'verification') or not retry.next_retry)
            if retry and retry.state == 'exhausted' and not instance.retry_alert_exhaustion:
                final = False
    except Exception:
        _logger.exception('Could not record Shopify retry metadata for instance %s', instance.id)
        final = True
    instance._graphql_audit({'status': 'business_failure' if error else 'business_success',
        'operation': operation, 'reference': str(reference), 'source_model': target._name,
        'source_id': target.id, 'local_error': str(error) if error else None,
        'exception_type': type(error).__name__ if error else None,
        'retry_state': retry.state if retry else 'manual',
        'next_retry': str(retry.next_retry) if retry and retry.next_retry else None,
        'message': 'Business result; transport attempts are logged separately.'})
    report(instance, operation, reference, safe_message(str(error) if isinstance(error, (GraphQLError, str)) else type(error).__name__, instance) if error else False, log, final=final)


def managed(target):
    """Find a retry-owned target so ordinary processors cannot bypass its schedule."""
    retry_id = target.env.context.get('shopify_retry_id')
    if retry_id and target.env.su:
        record = target.env['shopify.retry.record'].browse(retry_id).exists()
        if record and record.state == 'processing' and record.target_model == target._name and record.target_id == target.id:
            return False
    return bool(target.env['shopify.retry.record'].search_count([
        ('target_model', '=', target._name), ('target_id', '=', target.id),
        ('state', 'not in', ['recovered'])], limit=1))
