# -*- coding: utf-8 -*-
{

    # App information
    'name': 'Correos Odoo Integration | Spain Shipping Connector',
    'category': 'Website',
    'version': '19.0.1.2',
    'summary': '''Simplify shipping operations in Spain with Correos Shipping Integration for Odoo 20. Connect your Odoo ERP with Correos, Spain\'s national postal service, to manage parcel shipments and organize delivery workflows from a single business platform.
The integration is designed to connect shipping activities with Odoo Sales and Inventory, helping businesses prepare delivery orders, manage carrier information, and reduce repetitive data entry. Instead of handling shipping details separately, fulfillment teams can work with their existing Odoo order information when processing Correos deliveries.
Ideal for Spanish ecommerce stores, retailers, wholesalers, and distribution businesses looking to streamline parcel delivery management, improve order fulfillment efficiency, and simplify everyday logistics operations.
Integrate Correos with Odoo to automate parcel shipping, label generation, and tracking for Spain and international deliveries. Correos is the national postal and parcel delivery service of Spain, operating as one of the largest logistics and last-mile delivery providers in Spain and Southern Europe. Correos specializes in: Domestic parcel delivery International shipping eCommerce last-mile logistics Postal, courier, and express services It is widely trusted by eCommerce businesses, retailers, wholesalers, and public-sector organizations for reliable and cost-effective shipping. Standard parcel shipping Express and priority deliveries Home delivery & business delivery Pickup point and postal office delivery International parcel shipping across Europe and worldwide Spain European Union countries At 𝗩𝗿𝗮𝗷𝗮 𝗧𝗲𝗰𝗵𝗻𝗼𝗹𝗼𝗴𝗶𝗲𝘀, we continue to innovate as a globally renowned 𝘀𝗵𝗶𝗽𝗽𝗶𝗻𝗴 𝗶𝗻𝘁𝗲𝗴𝗿𝗮𝘁𝗼𝗿 𝗮𝗻𝗱 𝗢𝗱𝗼𝗼 𝗰𝘂𝘀𝘁𝗼𝗺𝗶𝘇𝗮𝘁𝗶𝗼𝗻 𝗲𝘅𝗽𝗲𝗿𝘁. Our widely accepted shipping connections are made to easily interface with Odoo, simplifying everything from creating labels to tracking shipments—all from a single dashboard. We’re excited to introduce Correos Odoo Connectors your one stop solution for seamless global shipping management, now available on the Odoo App Store! At Vraja Technologies, we continue to be at the forefront of Odoo shipping integrations, ensuring your logistics run smoothly across countries. Users also search using these keywords Vraja Odoo Shipping Integration, Vraja Odoo shipping Connector, Vraja Shipping Integration, Vraja shipping Connector, vraja_shipping_solution,Spain shipping integrations by Vraja,
Correos Odoo Integration, Correos Spain Shipping Connector, Odoo 20 Correos, Correos API Integration, Correos Shipping Labels Odoo, Odoo Spain Shipping, Correos Parcel Tracking, Correos Postal Service Integration, Correos Delivery Management, Odoo Spanish Ecommerce, Correos International Shipping, Odoo Courier Integration, Correos Logistics Connector''',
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
    'data': ['security/ir.model.access.csv',
     'data/ir_cron.xml',
     'view/res_company.xml',
     'view/sale_order.xml',
     'view/stock_picking.xml',
     'view/delivery_carrier.xml',
     'view/product_template.xml'],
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
# 'security/ir.model.access.csv',
#19.0.1.1 - add condition for autoriation token API URL at company level
#19.0.1.2 - add API tracking, cash on delivery, declared value, insurance, pickup points, proof of delivery, dangerous goods, DCAF / DDP, A4 and XML labels
