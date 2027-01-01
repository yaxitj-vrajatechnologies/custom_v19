import logging
import requests
from datetime import timedelta
from odoo import _, models, fields
from odoo.exceptions import ValidationError

_logger = logging.getLogger("correos")

CORREOS_SANDBOX_URL = "https://api1.correospre.es"


class ResCompany(models.Model):
    _inherit = 'res.company'

    use_correos_shipping_provider = fields.Boolean(copy=False, string="Use Correos Shipping Provider?",
                                                help="Enable this to use the Correos shipping integration for this company.",
                                                default=False)
    correos_api_url = fields.Char(
        string="API URL", copy=False, default=CORREOS_SANDBOX_URL,
        help="Address of all Correos requests. The token is requested from the same environment.\n"
             "Sandbox: https://api1.correospre.es\n"
             "Production: https://api1.correos.es")
    correos_api_client_id = fields.Char(
        string="Client ID", copy=False,
        help="Client ID of your application in Correos ID, used to get the token. Sandbox and production have "
             "different ones. Correos must activate it.")
    correos_api_client_secret = fields.Char(string="Client Secret", copy=False,
                                            help="Client Secret of your application in Correos ID. Correos shows it "
                                                 "only once.")
    correos_preregister_client_id = fields.Char(
        string="Preregister Product Client ID",
        help="Client ID of your application in the Correos developer portal. Request access for this application to "
             "the APIs you use: preregister, labels, trackpub (tracking), units (offices), terminals (Citypaq) and "
             "expclidocs (proof of delivery).")
    correos_preregister_client_secret = fields.Char(
        string="Preregister Product Client Secret", help="Client Secret that belongs to the Preregister Client ID.")
    correos_contract_number = fields.Char(string="Contract Number", copy=False,
                                          help="Number of your transport contract with Correos (8 characters).")
    correos_client_number = fields.Char(string="Client Number", copy=False,
                                        help="Your customer number at Correos (at most 10 characters).")
    correos_labeller_code = fields.Char(string="Labeller Code", copy=False,
                                        help="4 character code that Correos assigned to your contract.")
    correos_scope = fields.Char(
        string="Token Scopes", default='AP3 LBS RCG',
        help="Permissions requested with the token, separated by a space. Default: AP3 LBS RCG.\n"
             "Add ECD to download the proof of delivery, but only after Correos has linked ECD to your Client ID: "
             "otherwise Correos may refuse the token.")
    correos_cod_iban = fields.Char(
        string="Cash on Delivery IBAN", size=42, copy=False,
        help="Bank account where Correos pays the collected amounts, for example ES9121000418450200051332. Required "
             "for cash on delivery.")
    correos_signatory_name = fields.Char(
        string="Signatory Name", help="Name of the person who signs the customs documents DCAF and DDP.")
    correos_signatory_dni = fields.Char(
        string="Signatory DNI/NIE", help="Identity document of the person who signs the customs documents DCAF and "
                                         "DDP.")
    correos_authorisation_token = fields.Char(
        string="Authorisation Token", copy=False,
        help="Filled by the button Generate Access Token and renewed automatically when it expires.")
    correos_token_expiry = fields.Datetime(
        string="Token Expiry", copy=False, readonly=True,
        help="Correos tokens are valid for 30 minutes. A new one is requested automatically after this time.")

    def write(self, vals):
        if {'correos_api_url', 'correos_api_client_id', 'correos_api_client_secret', 'correos_scope'} & set(vals):
            # The old token belongs to the previous login data
            vals = dict(vals, correos_authorisation_token=False, correos_token_expiry=False)
        return super().write(vals)

    def _correos_get_api_url(self):
        return (self.sudo().correos_api_url or '').strip().rstrip('/')

    def generate_correos_refresh_token_using_cron(self, ):
        for credential_id in self.search([]):
            try:
                if credential_id.use_correos_shipping_provider:
                    credential_id.generate_correos_authorisation_token()
            except Exception as e:
                _logger.info("Getting an error in Generate Token request Odoo to correos: {0}".format(e))

    def generate_correos_authorisation_token(self):
        if self._correos_get_api_url() == CORREOS_SANDBOX_URL:
            url = "https://apioauthcid.correospre.es/Api/Authorize/Token"
        else:
            url = "https://apioauthcid.correos.es/Api/Authorize/Token"
        payload = {
            'scope': ' '.join((self.correos_scope or 'AP3 LBS RCG').split()),
            'grant_type': 'client_credentials',
            'client_id': (self.correos_api_client_id or '').strip(),
            'client_secret': (self.correos_api_client_secret or '').strip(),
        }
        headers = {
            'Content-Type': 'application/x-www-form-urlencoded'
        }
        try :
            _logger.info(url)
            response_data = requests.request("POST", url, headers=headers, data=payload, timeout=60)
            _logger.info(response_data)
            if response_data.status_code in [200,201]:
                response_json_data =response_data.json()
                if response_json_data.get('idToken'):
                    self.write({
                        'correos_authorisation_token': response_json_data.get('idToken'),
                        # The token is valid for 30 minutes
                        'correos_token_expiry': fields.Datetime.now() + timedelta(minutes=25),
                    })
                    return {
                        'effect': {
                            'fadeout': 'slow',
                            'message': "Yeah! Authentication Token Retrieved successfully!!",
                            'img_url': '/web/static/img/smile.svg',
                            'type': 'rainbow_man',
                        }
                    }
                else:
                    raise ValidationError(response_data.text)
            else:
                raise ValidationError(response_data.text or "HTTP %s" % response_data.status_code)
        except requests.exceptions.RequestException as error:
            _logger.warning("Correos connection error on %s: %s", url, error)
            raise ValidationError(_("Odoo could not connect to Correos. Check the internet connection and the API URL "
                                    "on the company (tab 'Correos Configuration'): %s", url))
        except Exception as e:
            raise ValidationError(e)
