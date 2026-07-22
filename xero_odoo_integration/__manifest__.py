# -*- coding: utf-8 -*-pack
{
    # App information
    'name': 'Xero Odoo Integration',
    'category': 'Website',
    'version': '19.0.1.0.0',
    'summary': """Xero Odoo Integration""",
    'license': 'OPL-1',

    # Dependencies
    'depends': ['account','purchase','stock'],

    # Views
    'data': [
        'security/ir.model.access.csv',
        'wizard/xero_operations_view.xml',
        'wizard/xero_instance_view.xml',
        'data/cron.xml',
        'views/xero_partner_map_view.xml',
        'views/xero_account_map_view.xml',
        'views/xero_product_map_view.xml',
        'views/xero_tax_map_view.xml',
        'views/xero_analytic_account_map_view.xml',
        'views/xero_contact_group_view.xml',
        "views/move_data_queue.xml",
        'views/credit_note_data_queue.xml',
        'views/xero_view.xml',
        'views/xero_log_view.xml',
        'views/account_move_view.xml',
        'views/account_payment_view.xml',
        'views/purchase_order_view.xml',
    ],

    # Author
    'author': 'Vraja Technologies',
    'website': 'http://www.vrajatechnologies.com',
    'maintainer': 'Vraja Technologies',

    # Technical
    'demo': [],
    'installable': True,
    'application': True,
    'auto_install': False,
    'live_test_url': 'https://www.vrajatechnologies.com/contactus',
}
