"""Instance-local Shopify Admin GraphQL transport (no Odoo dependency)."""
import re
import time
import math
from .diagnostics import metadata, sanitize
from contextvars import ContextVar
from contextlib import contextmanager
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import requests


_mutation_trace = ContextVar('shopify_mutation_trace', default=None)


@contextmanager
def trace_mutations():
    """Track whether an outbound business attempt could have changed Shopify."""
    trace = {'sent': False}
    token = _mutation_trace.set(trace)
    try:
        yield trace
    finally:
        _mutation_trace.reset(token)


class GraphQLError(Exception):
    """Safe operational error carrying typed retry classification and minimum delay."""

    def __init__(self, message, retry_category='manual', retry_after=0):
        """Keep safe diagnostics separate from retry policy."""
        super().__init__(message)
        self.retry_category = retry_category
        self.retry_after = retry_after


def retry_after_seconds(value, fallback):
    """Parse numeric or HTTP-date Retry-After; never shorten the server minimum."""
    try:
        result = float(value)
    except (ValueError, TypeError):
        try:
            result = (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds()
        except (ValueError, TypeError, OverflowError):
            result = fallback
    return max(1, result) if math.isfinite(result) else fallback


def shop_host(value):
    """Return the canonical Shopify admin host; reject credentials and arbitrary URLs."""
    parts = urlsplit(value if '://' in (value or '') else 'https://' + (value or ''))
    host = parts.hostname or ''
    if (parts.scheme != 'https' or parts.username or parts.password or parts.port
            or parts.path not in ('', '/') or parts.query or parts.fragment
            or not re.fullmatch(r'[a-z0-9][a-z0-9-]*\.myshopify\.com', host)):
        raise GraphQLError('Use the canonical HTTPS store.myshopify.com URL.')
    return host


def gid(resource, value):
    """Convert a legacy numeric ID to a typed Shopify global ID."""
    value = str(value or '')
    prefix = 'gid://shopify/' + resource + '/'
    if value.startswith(prefix):
        return value
    if not value.isdecimal():
        raise GraphQLError('Invalid Shopify %s reference.' % resource)
    return prefix + value


def legacy_id(value):
    """Preserve numeric IDs for existing mappings; retain opaque IDs verbatim."""
    if not value:
        return False
    value = str(value)
    match = re.fullmatch(r'gid://shopify/[^/]+/(\d+)', value)
    return match.group(1) if match else value


class Client:
    """Execute explicit store-scoped operations with bounded read retries."""

    def __init__(self, host, token, version='2026-10', page_size=25, audit=None):
        """Validate endpoint and retain token only in memory."""
        self.host = shop_host(host)
        if not re.fullmatch(r'20\d{2}-(01|04|07|10)', version or '') or not token:
            raise GraphQLError('Configure a Shopify API version and access token.')
        self.url = f'https://{self.host}/admin/api/{version}/graphql.json'
        self.token = token
        self.page_size = max(1, min(100, page_size))
        self.last_cost = {}
        self.audit = audit

    def execute(self, query, variables=None, mutation=False):
        """Return complete data; retry reads and throttled requests, never ambiguous writes."""
        last = GraphQLError('Shopify connectivity unavailable.', 'connectivity')
        for attempt in range(4):
            delay = min(2 ** attempt, 8)
            started = time.monotonic()
            event = dict(metadata(), request={'query': re.sub(r'"(?:\\.|[^"\\])*"', '"[literal omitted]"', query),
                         'variables': variables or {}}, response=None, attempt=attempt+1,
                         request_at=datetime.now(timezone.utc).isoformat(), mutation=mutation,
                         graphql_operation=(re.search(r'\b(?:query|mutation)\s+(\w+)',query).group(1)
                           if re.search(r'\b(?:query|mutation)\s+(\w+)',query) else (re.search(r'\{\s*(\w+)', query).group(1) if re.search(r'\{\s*(\w+)', query) else 'anonymous')), status='no_response')
            try:
                trace = _mutation_trace.get()
                if mutation and trace is not None:
                    trace['sent'] = True
                response = requests.post(self.url, json={'query': query, 'variables': variables or {}},
                                         headers={'X-Shopify-Access-Token': self.token},
                                         timeout=(10, 60), allow_redirects=False)
                event.update(http_status=response.status_code, correlation_id=response.headers.get('X-Request-ID'),
                             status='http_failure')
                try:
                    event['response'] = response.json()
                except ValueError:
                    event['response'] = {'notice': 'Non-JSON response body omitted.'}
                if response.status_code == 429:
                    delay = retry_after_seconds(response.headers.get('Retry-After'), delay)
                    last = GraphQLError('Shopify request throttled.', 'throttle', delay)
                elif response.status_code >= 500:
                    if mutation:
                        raise GraphQLError('Mutation outcome uncertain after upstream server error.', 'uncertain')
                    last = GraphQLError('Temporary Shopify server error.', 'server')
                elif response.status_code != 200:
                    raise GraphQLError('Shopify HTTP %s; check authorization and API access.' % response.status_code,
                                       'authorization' if response.status_code in (401, 403) else 'manual')
                else:
                    body = event['response']
                    if not isinstance(body, dict):
                        raise GraphQLError('Invalid GraphQL JSON body.', 'uncertain' if mutation else 'manual')
                    self.last_cost = body.get('extensions', {}).get('cost', {})
                    errors = body.get('errors') or []
                    event['status'] = 'graphql_failure' if errors else 'invalid_response'
                    if errors:
                        codes = {error.get('extensions', {}).get('code') for error in errors}
                        if codes == {'THROTTLED'} and not body.get('data'):
                            throttle = self.last_cost.get('throttleStatus', {})
                            deficit = self.last_cost.get('requestedQueryCost', 0) - throttle.get('currentlyAvailable', 0)
                            if throttle.get('restoreRate', 0) > 0:
                                delay = max(delay, deficit / throttle['restoreRate'])
                            last = GraphQLError('Shopify GraphQL throttled.', 'throttle', delay)
                        else:
                            kind = 'uncertain' if mutation else ('authorization' if codes & {'ACCESS_DENIED', 'UNAUTHORIZED'} else 'manual')
                            raise GraphQLError('GraphQL rejected or partially executed the query; check schema and scopes.', kind)
                    elif isinstance(body.get('data'), dict):
                        data = body['data']
                        for value in data.values():
                            if isinstance(value, dict) and value.get('userErrors'):
                                event['status'] = 'user_errors'
                                raise GraphQLError('Shopify mutation returned validation errors; see request/response log.')
                        event['status'] = 'success'
                        return data
                    else:
                        raise GraphQLError('Shopify returned no complete data.', 'uncertain' if mutation else 'manual')
            except (requests.RequestException, ValueError) as error:
                event['exception_type'] = type(error).__name__
                if mutation:
                    raise GraphQLError('Mutation outcome uncertain; reconcile before retrying.', 'uncertain') from None
                last = GraphQLError('Shopify connectivity unavailable.', 'connectivity')
            finally:
                event['duration_ms'] = round((time.monotonic()-started)*1000, 2)
                if self.audit:
                    self.audit(sanitize(event, (self.token,)))
            # Long delays belong to the persistent business scheduler, not a worker sleep.
            if delay > 8 or attempt == 3:
                raise last
            time.sleep(delay)
        raise last

    def pages(self, query, path, variables=None):
        """Yield nodes with strict cursor progression, including nested connections."""
        cursor = None
        while True:
            params = dict(variables or {}, first=self.page_size, after=cursor)
            connection = self.execute(query, params)
            for key in path:
                connection = connection.get(key) if connection else None
            if not connection or 'nodes' not in connection or 'pageInfo' not in connection:
                raise GraphQLError('Missing GraphQL connection; synchronization aborted.')
            yield from connection['nodes']
            info = connection['pageInfo']
            if not info['hasNextPage']:
                break
            next_cursor = info.get('endCursor')
            if not next_cursor or next_cursor == cursor:
                raise GraphQLError('Shopify returned a non-progressing cursor.')
            cursor = next_cursor
