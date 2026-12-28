"""Shared connector utility functions; no Odoo model declarations."""
import base64
import requests
from .client import GraphQLError
from urllib.parse import urlsplit
from datetime import timezone
from dateutil.parser import isoparse


def one(records, description):
    """Reject ambiguous matches rather than silently linking an unrelated record."""
    if len(records) > 1:
        raise GraphQLError('Ambiguous %s mapping; resolve duplicates and retry.' % description)
    return records


def money(data):
    """Extract a Shopify money set in store currency."""
    return float((data or {}).get('shopMoney', {}).get('amount') or 0)


def company_domain(instance):
    """Permit records shared globally or owned by the selected company."""
    return [('company_id', 'in', [False, instance.company_id.id])]


def download_image(url, audit=None):
    """Download only Shopify CDN raster images with bounded size and no redirects."""
    parsed = urlsplit(url or '')
    if parsed.scheme != 'https' or parsed.hostname != 'cdn.shopify.com' or parsed.username or parsed.password:
        raise GraphQLError('Image host is not an approved Shopify CDN.')
    event = {'operation':'image_download','request':{'host':parsed.hostname},'response':None,'status':'no_response'}
    try:
        with requests.get(url, timeout=(5, 20), stream=True, allow_redirects=False) as response:
            event.update(http_status=response.status_code, response={'notice':'Binary image content omitted.'},status='http_failure')
            if response.status_code != 200 or response.headers.get('Content-Type', '').split(';')[0] not in {
                    'image/jpeg', 'image/png', 'image/webp', 'image/gif'}:
                raise GraphQLError('Shopify image unavailable or unsupported.')
            data = bytearray()
            for chunk in response.iter_content(65536):
                data.extend(chunk)
                if len(data) > 10 * 1024 * 1024:
                    raise GraphQLError('Shopify image exceeds 10 MB.')
            event.update(status='success', byte_count=len(data))
            return base64.b64encode(data)
    except requests.RequestException:
        raise GraphQLError('Shopify image download failed.') from None
    finally:
        if audit:
            audit(event)


def remote_date(value):
    """Convert a Shopify ISO date to naive UTC for Odoo."""
    return isoparse(value).astimezone(timezone.utc).replace(tzinfo=None) if value else False
