"""Normalize human-facing Shopify values without changing remote identities."""
from html.parser import HTMLParser
from urllib.parse import urlsplit
import re


def plain_description(value):
    """Convert Shopify rich text into Odoo's plain sales-description text."""
    class Text(HTMLParser):
        def __init__(self):
            """Accumulate readable blocks while excluding executable/style content."""
            super().__init__(convert_charrefs=True)
            self.parts=[]
            self.hidden=0
        def handle_starttag(self,tag,attrs):
            """Keep block boundaries and ignore script/style bodies."""
            if tag in ('script','style'): self.hidden+=1
            if tag in ('p','div','br','li','h1','h2','h3') and not self.hidden:self.parts.append('\n')
        def handle_endtag(self,tag):
            """Close ignored content and retain paragraph breaks."""
            if tag in ('script','style'):self.hidden=max(0,self.hidden-1)
            if tag in ('p','div','li') and not self.hidden:self.parts.append('\n')
        def handle_data(self,data):
            """Collect display text only."""
            if not self.hidden:self.parts.append(data)
    parser=Text();parser.feed(value or '')
    return re.sub(r'\n[ \t]*\n+', '\n', ''.join(parser.parts)).strip()


def address_identity(value):
    """Normalize only Shopify MailingAddress GIDs; preserve unknown identifiers."""
    value=str(value or '')
    match=re.fullmatch(r'gid://shopify/MailingAddress/(\d+)(?:\?[^#]*)?',value)
    return match.group(1) if match else value


def customer_label(data):
    """Prefer the customer's display name, preserving ID as a separate field."""
    return data.get('displayName') or ' '.join(filter(None,[data.get('firstName'),data.get('lastName')])) or 'Shopify Customer'


def digital_order(data):
    """Identify nonshipping orders without treating physical fulfilled orders as unshipped."""
    lines=[line for line in data.get('lineItems',[]) if line.get('currentQuantity',0)>0]
    return bool(lines) and all(line.get('requiresShipping') is False for line in lines)
