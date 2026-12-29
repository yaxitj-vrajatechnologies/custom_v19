import base64
import json
import logging
from datetime import timedelta

import requests

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

INPOST_STAGE_URL = 'https://stage-api.inpost-group.com'


class ResCompany(models.Model):
    _inherit = 'res.company'

    use_inpost_shipping_provider = fields.Boolean(
        string="Use InPost Shipping Provider?", default=False, copy=False,
        help="Enable this to use the InPost (Global API) shipping integration for this company.")
    inpost_client_id = fields.Char(string="InPost Client ID", copy=False, groups='base.group_system',
                                   help="Client ID of your API client in the InPost Merchant Portal. The test and "
                                        "the production environment have different ones.")
    inpost_client_secret = fields.Char(string="InPost Client Secret", copy=False, groups='base.group_system',
                                       help="Client Secret that belongs to the Client ID.")
    inpost_organization_id = fields.Char(
        string="InPost Organization ID", copy=False, groups='base.group_system',
        help="ID of your organization at InPost, for example 5f2504e0-4f89-11e9-8646-d663bd873d93. You find it in "
             "the InPost Merchant Portal or receive it from InPost. It is not the Client ID or the Client Secret: with "
             "a wrong value InPost answers 'Resource not found' (404).")
    inpost_eori_number = fields.Char(
        string="InPost EORI Number", size=16, copy=False,
        help="Customs registration number of your company, for example GB205672212000 (at most 16 characters). "
             "Mandatory for shipments that need a full customs declaration, for example from Great Britain to "
             "Ireland.")
    inpost_api_url = fields.Char(
        string="InPost API URL", default=INPOST_STAGE_URL,
        help="Address of all InPost requests: token, shipments, labels, points and tracking.\n"
             "Test: https://stage-api.inpost-group.com\n"
             "Production: https://api.inpost-group.com")
    inpost_tracking_url = fields.Char(
        string="InPost Tracking URL", default='https://inpost.pl/sledzenie-przesylek?number=',
        help="Web page where the customer follows the parcel. The tracking number is added at the end. You can change "
             "it, or leave it empty to show no tracking link.")
    inpost_scope = fields.Char(
        string="InPost Scopes",
        default='openid api:points:read api:shipments:read api:shipments:write api:tracking:read api:returns:read '
                'api:returns:write',
        help="Permissions requested with the token, separated by a space. They must be enabled by InPost for your "
             "Client ID. If InPost answers invalid_scope, remove the ones you do not have. Leave it empty to send "
             "no scope.")
    inpost_access_token = fields.Char(
        string="InPost Access Token", copy=False, readonly=True, groups='base.group_system',
        help="Token used by every InPost request. It is filled by the button Generate Token and renewed by the "
             "scheduled action 'InPost: Refresh Access Token'.")
    inpost_access_token_expiry = fields.Datetime(
        string="Access Token Expiry", copy=False, readonly=True, groups='base.group_system',
        help="Date and time until which the InPost access token is valid.")

    def write(self, vals):
        token_fields = {'inpost_client_id', 'inpost_client_secret', 'inpost_api_url', 'inpost_scope'}
        if token_fields & set(vals):
            # The old token belongs to the previous login data
            vals = dict(vals, inpost_access_token=False, inpost_access_token_expiry=False)
        return super().write(vals)

    # ------------------------------------------------------------------
    # InPost requests
    # ------------------------------------------------------------------

    def _inpost_request(self, method, url, **kwargs):
        """ Send a request to InPost and return its answer. Every HTTP error shows the message of InPost """
        try:
            response = requests.request(method, url, timeout=60, **kwargs)
        except requests.exceptions.Timeout:
            raise UserError(_("InPost did not answer in time. Please try again."))
        except (requests.exceptions.MissingSchema, requests.exceptions.InvalidSchema, requests.exceptions.InvalidURL):
            raise UserError(_("The InPost URL is not valid: %s", url))
        except (requests.exceptions.RequestException, UnicodeError) as error:
            _logger.warning("InPost connection error on %s: %s", url, error)
            raise UserError(_("Odoo could not connect to InPost. Please check the internet connection and the InPost "
                              "URL: %s", url))
        if response.status_code < 300 and response.content.startswith(b'%PDF'):
            # The Returns API sends the label as a PDF file and not inside a JSON answer
            return {'label': base64.b64encode(response.content).decode()}
        try:
            result = response.json() if response.content else {}
        except ValueError:
            result = None
        if response.status_code < 300 and result is not None:
            return result if isinstance(result, dict) else {'items': result}

        _logger.info("InPost answer %s on %s %s: %s", response.status_code, method, url, response.text)
        if response.status_code < 300:
            raise UserError(_("InPost sent an answer that Odoo cannot read. Please check the InPost API URL: %s", url))

        # Error: show the most detailed message of the answer
        result = result if isinstance(result, dict) else {}
        errors = result.get('errors')
        message = result.get('message')
        details = result.get('details')
        if isinstance(message, str) and message.startswith('{'):
            # The Location API answers with a JSON text: {"status": 400, "key": "...", "error": "Post code not found."}
            try:
                message = json.loads(message).get('error') or message
            except ValueError:
                pass
        if errors and isinstance(errors, dict):
            # {"destination.pointId": ["outside_of_serviceable_area"]}
            message = "\n".join(
                "%s: %s" % (field, ", ".join(map(str, error)) if isinstance(error, list) else error)
                for field, error in errors.items())
        elif errors and isinstance(errors, list):
            message = "\n".join(map(str, errors))
        elif details and isinstance(details, dict):
            # Returns API: {"shipment": [{"sender": [{"email": ["The value has an invalid format."]}]}]}
            lines, values = [], [('', details)]
            while values:
                field, value = values.pop(0)
                if isinstance(value, dict):
                    values += [("%s.%s" % (field, key) if field else key, item) for key, item in value.items()]
                elif isinstance(value, list):
                    values += [(field, item) for item in value]
                else:
                    lines.append("%s: %s" % (field, value))
            message = "\n".join(lines) or message
        else:
            message = (message or result.get('detail') or result.get('error_description') or result.get('title')
                       or result.get('error') or "HTTP %s %s" % (response.status_code, response.reason or ''))
        raise UserError(str(message))

    def _inpost_generate_token(self):
        """ Generate the access token and store it on the company. All other requests use the stored token """
        self.ensure_one()
        company = self.sudo()
        data = {
            'grant_type': 'client_credentials',
            'client_id': (company.inpost_client_id or '').strip(),
            'client_secret': (company.inpost_client_secret or '').strip(),
        }
        if company.inpost_scope:
            data['scope'] = " ".join(company.inpost_scope.split())
        url = (company.inpost_api_url or '').strip().rstrip('/') + '/oauth2/token'
        result = company._inpost_request('POST', url, data=data, headers={'Accept': 'application/json'})
        if not result.get('access_token'):
            raise UserError(_("InPost did not return an access token: %s", json.dumps(result)))
        expires_in = result.get('expires_in')
        company.write({
            'inpost_access_token': result['access_token'],
            'inpost_access_token_expiry': fields.Datetime.now() + timedelta(
                seconds=expires_in if isinstance(expires_in, int) else 599),
        })

    def action_inpost_generate_token(self):
        self.ensure_one()
        self._inpost_generate_token()
        return {
            'effect': {
                'type': 'rainbow_man',
                'fadeout': 'slow',
                'message': _("Yeah! Access Token Generated successfully."),
                'img_url': '/web/static/img/smile.svg',
            },
        }

    @api.model
    def _cron_inpost_refresh_token(self):
        """ Runs every 5 minutes, because InPost tokens are valid for about 10 minutes only """
        companies = self.sudo().search([('use_inpost_shipping_provider', '=', True), ('inpost_client_id', '!=', False),
                                        ('inpost_client_secret', '!=', False), ('inpost_api_url', '!=', False)])
        for company in companies:
            try:
                company._inpost_generate_token()
            except UserError as error:
                _logger.warning("InPost token of the company %s was not renewed: %s", company.name, error)
