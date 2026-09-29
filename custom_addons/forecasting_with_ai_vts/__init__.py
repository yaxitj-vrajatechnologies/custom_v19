from . import models


def _post_init_generate_order_export(env):
    """Create the forecast card and generate the initial order export after install."""
    card_obj = env['vraja.ai.card'].sudo()

    card_obj.generate_order_export_xlsx()

    existing_card = card_obj.search([('vraja_common_card_name', '=', 'Forecasting with AI')], limit=1)

    if not existing_card:
        card_obj.create({
            'vraja_common_card_name': 'Forecasting with AI',
            'vraja_common_card_description': 'Generate the Forecasting for the Products with AI.',
            'vraja_common_card_active': True,
            'vraja_common_store': 'ai_forecast',
        })

def _uninstall_forecasting_ai_order_export(env):
    """Remove the forecast dashboard card created by this module on uninstall."""
    card_obj = env['vraja.ai.card'].sudo()

    cards = card_obj.search([('vraja_common_card_name', '=', 'Forecasting with AI')],limit=1)

    if cards:
        cards.unlink()
