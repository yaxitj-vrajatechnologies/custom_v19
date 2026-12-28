"""Bounded, sanitized diagnostics shared by transport and business operations."""
import json
import re
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps

_context = ContextVar('shopify_diagnostic_context', default={})
SENSITIVE = re.compile(r'token|secret|password|authorization|cookie|email|phone|address|first.?name|last.?name|customer|billing|shippingaddress|card|bank|iban|accountnumber|image|binary|originalsource|resourceurl|parameters|description|note', re.I)


def sanitize(value, secrets=(), key='', depth=0):
    """Remove sensitive keys, binary data, URL credentials and quoted free-text values."""
    if depth > 12:
        return '[depth limit]'
    if SENSITIVE.search(key) or key.lower() in ('name', 'value', 'url'):
        return '[redacted]'
    if isinstance(value, dict):
        return {str(k): sanitize(v, secrets, str(k), depth+1) for k,v in list(value.items())[:200]}
    if isinstance(value, (list,tuple)):
        return [sanitize(v,secrets,key,depth+1) for v in value[:200]]
    if isinstance(value, bytes):
        return '[binary omitted]'
    if isinstance(value,str):
        truncated = len(value) > 4000
        for secret in secrets:
            if secret:
                value=value.replace(str(secret),'[redacted]')
        value = value[:4000]
        value=re.sub(r'https?://[^\s<>]+','[URL omitted]',value)
        value=re.sub(r'[\w.+-]{1,128}@[\w.-]{1,128}\.[A-Za-z]{2,24}', '[email omitted]',value)
        value=re.sub(r'(?i)(bearer\s+|shpat_|shpca_|shpss_)[A-Za-z0-9._-]+','[credential omitted]',value)
        if key in ('message','local_error'):
            value=re.sub(r'([\"\']).*?\1','[quoted value omitted]',value)
        return value + (' [truncated]' if truncated else '')
    return value if value is None or isinstance(value,(bool,int,float)) else '[unsupported value]'


def formatted(value, secrets=(), limit=32768):
    """Format bounded structured diagnostics without including raw binary bodies."""
    text=json.dumps(sanitize(value,secrets),ensure_ascii=False,indent=2)
    return text if len(text)<=limit else text[:limit]+'\n[diagnostic truncated]'


def metadata():
    """Return the current operation context without changing it."""
    return {key:value for key,value in _context.get().items() if key != '_diagnostic_events'}


@contextmanager
def operation_context(**values):
    """Carry original job identity across nested API calls and savepoint rollback."""
    token=_context.set(dict(_context.get(),**values))
    try:
        yield
    finally:
        _context.reset(token)


def operation_logged(method):
    """Audit direct operation failures, including validation before an API request."""
    @wraps(method)
    def wrapped(self,*args,**kwargs):
        if self._name == 'shopify.operations':
            self = self.with_context(shopify_manual_import=True)
        store=getattr(self,'instance_id',False)
        if not store or len(store)!=1:
            return method(self,*args,**kwargs)
        with operation_context(source_model=self._name,source_id=self.id if len(self)==1 else 0,
                               operation=getattr(self,'import_operations',False) or method.__name__):
            try:
                return method(self,*args,**kwargs)
            except Exception as error:
                store._graphql_audit({'local_error':str(error),'exception_type':type(error).__name__,
                    'status':'local_failure','request':None,'response':None,
                    'message':'Operation failed; see transport entries for any preceding API calls.'})
                raise
    return wrapped


def remember_event(event):
    """Keep bounded request/response references on the original business log as well."""
    events=_context.get().get('_diagnostic_events')
    if events is not None:
        events.append(event)
        del events[:-20]
