# -*- coding: utf-8 -*-
{  # App information
    'name': 'Forecasting AI Order XLSX Export',
    'category': 'Sales',
    'version': '19.0.1.0',
    'sequence': 1,
    'summary': """Generate consolidated Sales and Purchase Orders XLSX files.""",
    'description': """Scheduled XLSX export for confirmed sales and purchase order line data.""",
    'license': 'OPL-1',

    # Dependencies
    'depends': ['sale_management', 'purchase_stock','vraja_ai'],

    'external_dependencies': {
        'python': ['openpyxl', 'requests'],
    },

    # Views
    'data': [
        'security/ir.model.access.csv',
        'views/forecast_queue_views.xml',
        'views/product_forecast_views.xml',
        'data/product_forecast_server_action.xml',
        'data/product_forecast_po_action.xml',
        'data/ir_cron.xml',
    ],

    # Backend assets
    'assets': {
        'web.assets_backend': [
            'forecasting_with_ai_vts/static/src/js/vraja_ai_dashboard_patch.js',
            'forecasting_with_ai_vts/static/src/xml/dashboard_template.xml',
        ],
    },

    # Odoo Store Specific
    'images': ['static/description/cover.gif'],

    # Author
    'author': 'Vraja Technologies',
    'maintainer': 'Vraja Technologies',
    'website': 'www.vrajatechnologies.com',

    #Technical
    'live_test_url': 'http://www.vrajatechnologies.com/contactus',
    'demo': [],
    'installable': True,
    'application': True,
    'auto_install': False,
    'post_init_hook': '_post_init_generate_order_export',
    'uninstall_hook': '_uninstall_forecasting_ai_order_export',
    'price': '',
    'currency': 'EUR',
}
