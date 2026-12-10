# -*- coding: utf-8 -*-
{

    # App information
    'name': 'Packeta Shipping Integration | Zasilkovna Odoo Connector',
    'category': 'Website',
    'version': '19.0.1.0.0',
    'summary': """Packeta (Zasilkovna) shipping integration for Odoo by Vraja Technologies: Packeta pickup points
    and Z-BOX, external carrier pickup points, home delivery, pickup point selection on the website checkout,
    cash on delivery, adult content, delayed delivery, customs declaration, PDF and ZPL labels, carrier labels,
    returns with consign password, shipments, cancel shipment, tracking. Packeta Odoo Connector,
    Zasilkovna Odoo Connector, Packeta Shipping Integration, Packeta Odoo Shipping, Vraja Packeta.""",
    'license': 'OPL-1',

    # Dependencies
    'depends': ['delivery', 'stock', 'stock_delivery', 'sale_stock'],
    'external_dependencies': {'python': ['requests'], 'bin': []},

    # Views
    'data': [
        'security/ir.model.access.csv',
        'views/res_company.xml',
        'views/delivery_carrier_view.xml',
        'views/stock_picking.xml',
        'views/packeta_packet_views.xml',
        'views/packeta_carrier_views.xml',
        'views/packeta_pickup_point_views.xml',
        'wizard/packeta_stored_until_wizard_views.xml',
        'data/ir_cron.xml',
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
    'price': '199',
    'currency': 'EUR',

}
# version changelog
# 19.0.1.0.0 - initial release
