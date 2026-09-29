# -*- coding: utf-8 -*-
{
    # App information
    "name": "Auto Create Sale Order Through MCP ",
    "category": "Sales",
    "version": "19.0.1.1.0",
    'sequence': 1,
    "summary": """""",

    'license': 'OPL-1',
    'description': """""",

    # Dependencies
    "depends": ["base","ai_app","sale","mail","vraja_ai","mcp_server"],

    # Views
    "data": [
        "security/ir.model.access.csv",
        "data/ir_sequence_data.xml",
        "data/ai_prompt_data.xml",
        "views/order_automation_view.xml",
        "views/ai_product_mapping_view.xml",
        "views/ai_prompt_view.xml",
        "views/res_partner_views.xml",
        "views/res_config_settings_views.xml",
    ],

    "external_dependencies": {
        "python": ["openpyxl","fitz"],
    },

    "assets": {
        "web.assets_backend": [
            "sale_order_automation/static/src/js/many2many_binary_dragdrop.js",
            "sale_order_automation/static/src/scss/many2many_binary_dragdrop.scss",
        ],
    },

    # Odoo Store Specific
    'images': [],

    # Author
    'author': 'Vraja Technologies',
    'maintainer': 'Vraja Technologies',
    'website': 'www.vrajatechnologies.com',
    'live_test_url': 'http://www.vrajatechnologies.com/contactus',

    #Technical
    'demo': [],
    'installable': True,
    'application': True,
    'auto_install': False,
    'price': '',
    'currency': 'EUR',
}
