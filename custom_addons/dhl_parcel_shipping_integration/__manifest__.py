# -*- coding: utf-8 -*-
{

    # App information
    'name': 'DHL Parcel(UK) Shipping Integration || DHL Parcel UK Shipping Integration || DHL Parcel United Kingdom',
    'category': 'Website',
    'version': '19.0.1.0',
    'summary': '''At 𝗩𝗿𝗮𝗷𝗮 𝗧𝗲𝗰𝗵𝗻𝗼𝗹𝗼𝗴𝗶𝗲𝘀, we continue to innovate as a globally renowned 𝘀𝗵𝗶𝗽𝗽𝗶𝗻𝗴 𝗶𝗻𝘁𝗲𝗴𝗿𝗮𝘁𝗼𝗿 𝗮𝗻𝗱 𝗢𝗱𝗼𝗼 𝗰𝘂𝘀𝘁𝗼𝗺𝗶𝘇𝗮𝘁𝗶𝗼𝗻 𝗲𝘅𝗽𝗲𝗿𝘁. Our widely accepted shipping connections are made to easily interface with Odoo, simplifying everything from creating labels to tracking shipments—all from a single dashboard. We’re excited to introduce DHL Parcel(UK) Odoo Connectors your one stop solution for seamless global shipping management, now available on the Odoo App Store! At Vraja Technologies, we continue to be at the forefront of Odoo shipping integrations, ensuring your logistics run smoothly across countries. Users also search using these keywords Vraja Odoo Shipping Integration, Vraja Odoo shipping Connector, Vraja Shipping Integration, Vraja shipping Connector, DHL Parcel(UK) Odoo Shipping Integration, DHL Parcel(UK) Odoo shipping Connector, DHL Parcel(UK) Shipping Integration, DHL Parcel(UK) shipping Connector, DHL Parcel(UK) vraja technologies, Odoo DHL Parcel(UK).
        vraja_shipping_solution United Kingdom shipping integrations by Vraja  DHL parcel vraja technologies, dhl vraja technologies''',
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
    'data': ['view/res_company.xml',
     'view/delivery_carrier_view.xml',
     'view/stock_picking_view.xml',
     'view/res_country.xml',
     'data/dhl_parcel_credential_cron.xml'],
    'assets': {'web.assets_frontend': []},

    # Odoo Store Specific
    'images': ['static/description/cover.gif'],

    # Technical
    'demo': [],
    'installable': True,
    'application': True,
    'auto_install': False,
    'live_test_url': 'https://www.vrajatechnologies.com/contactus',
    'price': '99',
    'currency': 'EUR',

}
# version changelog

# Preserved original comments
# Part of Odoo. See LICENSE file for full copyright and licensing details.
