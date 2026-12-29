import logging
import requests
import json
from odoo import models, fields
from odoo.exceptions import ValidationError

_logger = logging.getLogger("correos")


class ResCompany(models.Model):
    _inherit = 'res.company'

    use_correos_shipping_provider = fields.Boolean(copy=False, string="Are You Use Correos Shipping Provider.?",
                                                help="If use Correos shipping provider than value set TRUE.",
                                                default=False)
    correos_api_url = fields.Char(string="API URL", copy=False,default="https://api1.correospre.es")
    correos_api_client_id = fields.Char(string="Client ID",copy=False)
    correos_api_client_secret = fields.Char(string="Client Secret",copy=False)
    correos_preregister_client_id = fields.Char(string="Preregister Product Client ID")
    correos_preregister_client_secret = fields.Char(string="Preregister Product Client Secret")
    correos_contract_number = fields.Char(string="Contract Number",copy=False)
    correos_client_number = fields.Char(string="Client Number",copy=False)
    correos_labeller_code = fields.Char(string="Labeller Code",copy=False)
    correos_authorisation_token = fields.Char(string="Authorisation Token", copy=False)

    def generate_correos_refresh_token_using_cron(self, ):
        for credential_id in self.search([]):
            try:
                if credential_id.use_correos_shipping_provider:
                    credential_id.generate_correos_authorisation_token()
            except Exception as e:
                _logger.info("Getting an error in Generate Token request Odoo to correos: {0}".format(e))

    def generate_correos_authorisation_token(self):
        if self.correos_api_url == "https://api1.correospre.es":
            url = "https://apioauthcid.correospre.es/Api/Authorize/Token"
        else:
            url = "https://apioauthcid.correos.es/Api/Authorize/Token"
        payload = 'scope=AP3 LBS RCG&grant_type=client_credentials&client_id={0}&client_secret={1}'.format(self.correos_api_client_id,self.correos_api_client_secret)
        headers = {
            'Content-Type': 'application/x-www-form-urlencoded'
        }
        try :
            _logger.info(url)
            _logger.info(payload)
            response_data = requests.request("POST", url, headers=headers, data=payload,verify=False)
            _logger.info(response_data)
            if response_data.status_code in [200,201]:
                response_json_data =response_data.json()
                if response_json_data.get('idToken'):
                    self.correos_authorisation_token = response_json_data.get('idToken')
                    return {
                        'effect': {
                            'fadeout': 'slow',
                            'message': "Yeah! Authentication Token Retrieved successfully!!",
                            'img_url': '/web/static/img/smile.svg',
                            'type': 'rainbow_man',
                        }
                    }
                else:
                    raise ValidationError(response_data)
            else:
                raise ValidationError(response_data.text)
        except Exception as e:
            raise ValidationError(e)
