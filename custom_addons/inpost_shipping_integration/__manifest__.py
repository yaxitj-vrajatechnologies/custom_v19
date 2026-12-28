# -*- coding: utf-8 -*-
{

    # App information
    'name': 'InPost Shipping Integration | InPost Global API Shipping Integration',
    'category': 'Website',
    'version': '19.0.3.2',
    'summary': '''At 𝗩𝗿𝗮𝗷𝗮 𝗧𝗲𝗰𝗵𝗻𝗼𝗹𝗼𝗴𝗶𝗲𝘀, we continue to innovate as a globally renowned 𝘀𝗵𝗶𝗽𝗽𝗶𝗻𝗴 𝗶𝗻𝘁𝗲𝗴𝗿𝗮𝘁𝗼𝗿 𝗮𝗻𝗱 𝗢𝗱𝗼𝗼 𝗰𝘂𝘀𝘁𝗼𝗺𝗶𝘇𝗮𝘁𝗶𝗼𝗻 𝗲𝘅𝗽𝗲𝗿𝘁. Our widely accepted shipping connections are made to easily interface with Odoo, simplifying everything from creating labels to tracking shipments—all from a single dashboard. We’re excited to introduce InPost Odoo Connectors your one stop solution for seamless global shipping management, now available on the Odoo App Store! At Vraja Technologies, we continue to be at the forefront of Odoo shipping integrations, ensuring your logistics run smoothly across countries. Users also search using these keywords Vraja Odoo Shipping Integration, Vraja Odoo shipping Connector, Vraja Shipping Integration, Vraja shipping Connector, InPost Odoo Shipping Integration, InPost Odoo shipping Connector, InPost Shipping Integration, InPost shipping Connector, InPost vraja technologies, Odoo InPost, InPost shipping, InPost Poland, InPost Global API, InPost Paczkomat, InPost Parcel Locker, InPost Courier.
        vraja_shipping_solution''',
    'license': 'OPL-1',
    'description': '',

    # Author
    'author': 'Vraja Technologies',
    'website': 'https://www.vrajatechnologies.com',
    'maintainer': 'Vraja Technologies',

    # Dependencies
    'depends': ['delivery', 'stock', 'stock_delivery', 'website_sale'],
    'external_dependencies': {'python': [], 'bin': []},

    # Views
    'data': [
        'security/ir.model.access.csv',
        'data/ir_cron.xml',
        'views/res_company.xml',
        'views/delivery_carrier.xml',
        'views/sale_order.xml',
        'views/stock_picking.xml',
    ],

    # Odoo Store Specific
    'images': ['static/description/cover.gif'],

    # Technical
    'demo': [],
    'installable': True,
    'application': True,
    'auto_install': False,
    'live_test_url': 'https://www.vrajatechnologies.com/contactus',
    'price': '199',
    'currency': 'EUR',

}
# version changelog
