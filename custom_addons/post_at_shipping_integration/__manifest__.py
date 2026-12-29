# -*- coding: utf-8 -*-
{

    # App information
    'name': '\xd6sterreichische Post (Postat) Shipping Integration',
    'category': 'Website',
    'version': '19.0.1.5',
    'summary': '''At 𝗩𝗿𝗮𝗷𝗮 𝗧𝗲𝗰𝗵𝗻𝗼𝗹𝗼𝗴𝗶𝗲𝘀, we continue to innovate as a globally renowned 𝘀𝗵𝗶𝗽𝗽𝗶𝗻𝗴 𝗶𝗻𝘁𝗲𝗴𝗿𝗮𝘁𝗼𝗿 𝗮𝗻𝗱 𝗢𝗱𝗼𝗼 𝗰𝘂𝘀𝘁𝗼𝗺𝗶𝘇𝗮𝘁𝗶𝗼𝗻 𝗲𝘅𝗽𝗲𝗿𝘁. Our widely accepted shipping connections are made to easily interface with Odoo, simplifying everything from creating labels to tracking shipments—all from a single dashboard. We’re excited to introduce Österreichische Post (Postat) Odoo Connectors your one stop solution for seamless global shipping management, now available on the Odoo App Store! At Vraja Technologies, we continue to be at the forefront of Odoo shipping integrations, ensuring your logistics run smoothly across countries. Users also search using these keywords Vraja Odoo Shipping Integration, Vraja Odoo shipping Connector, Vraja Shipping Integration, Vraja shipping Connector, Österreichische Post (Postat) Odoo Shipping Integration, Österreichische Post (Postat) Odoo shipping Connector, Österreichische Post (Postat) Shipping Integration, Österreichische Post (Postat) shipping Connector, Österreichische Post (Postat) vraja technologies, Odoo Österreichische Post (Postat).
        vraja_shipping_solution Austria shipping integrations by Vraja''',
    'license': 'OPL-1',
    'description': '',

    # Author
    'author': 'Vraja Technologies',
    'website': 'https://www.vrajatechnologies.com',
    'maintainer': 'Vraja Technologies',

    # Dependencies
    'depends': ['delivery', 'stock', 'stock_delivery'],
    'external_dependencies': {'python': [], 'bin': []},

    # Views
    'data': ['security/ir.model.access.csv', 'view/res_company.xml', 'view/delivery_carrier_view.xml',
             'view/stock_picking.xml', 'view/product_template.xml', 'view/sale_order.xml'],
    'assets': {'web.assets_frontend': []},

    # Odoo Store Specific
    'images': ['static/description/cover.gif'],

    # Technical
    'demo': [],
    'installable': True,
    'application': True,
    'auto_install': False,
    'live_test_url': 'https://www.vrajatechnologies.com/contactus',
    'price': '249',
    'currency': 'EUR',

}
# version changelog

# Preserved original comments
# 14.17.02.2021 fix cancel issue (Changes By Shyam)
# 15.0.22.10.2021 add attrs in res company
# 15.0.29.03.22 check error message (send shipping)
#18.0.1.1 - Add collowarticlelist for international order 
#18.0.1.2 - Add CN23 Regarding Parameter and manage that label
#19.0.1.4 - Manage Nill CN23 Regarding Condition
#19.0.1.5 - Add COD, insurance, declared value, pickup location, signature, saturday, sender info, pickup location on the sale order and website and dangerous goods services
