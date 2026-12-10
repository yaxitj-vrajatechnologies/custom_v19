# -*- coding: utf-8 -*-

import logging
from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)


class PaymentProvider(models.Model):
    _inherit = 'payment.provider'

    @api.model
    def _get_compatible_providers(
        self, company_id, partner_id, amount, currency_id=None, force_tokenization=False,
        is_express_checkout=False, is_validation=False, report=None, **kwargs
    ):
        # Odoo 19: the core method already filters on company, state, published flag, country,
        # maximum amount, currency, tokenization and express checkout, and fills the availability
        # `report`. The old domain-based copy is no longer needed (and is out of sync with 19), so
        # the multi-invoice payment simply goes through the standard logic.
        return super()._get_compatible_providers(
            company_id, partner_id, amount, currency_id=currency_id,
            force_tokenization=force_tokenization, is_express_checkout=is_express_checkout,
            is_validation=is_validation, report=report, **kwargs
        )
