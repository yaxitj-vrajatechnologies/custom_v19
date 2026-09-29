# -*- coding: utf-8 -*-pack
{

    # App information
    'name': 'UPS shipping odoo integration | Odoo UPS Integration | UPS API Integration with Odoo | UPS Carrier Integration Odoo | Odoo UPS Connector | Odoo UPS Shipping Integration',
    'category': 'Website',
    'version': '19.0.1.0',
    'summary': '''At 𝗩𝗿𝗮𝗷𝗮 𝗧𝗲𝗰𝗵𝗻𝗼𝗹𝗼𝗴𝗶𝗲𝘀, we continue to innovate as a globally renowned 𝘀𝗵𝗶𝗽𝗽𝗶𝗻𝗴 𝗶𝗻𝘁𝗲𝗴𝗿𝗮𝘁𝗼𝗿 𝗮𝗻𝗱 𝗢𝗱𝗼𝗼 𝗰𝘂𝘀𝘁𝗼𝗺𝗶𝘇𝗮𝘁𝗶𝗼𝗻 𝗲𝘅𝗽𝗲𝗿𝘁. Our widely accepted shipping connections are made to easily interface with Odoo, simplifying everything from creating labels to tracking shipments—all from a single dashboard. We’re excited to introduce UPS Odoo Connectors your one stop solution for seamless global shipping management, now available on the Odoo App Store! At Vraja Technologies, we continue to be at the forefront of Odoo shipping integrations, ensuring your logistics run smoothly across countries. Users also search using these keywords Vraja Odoo Shipping Integration, Vraja Odoo shipping Connector, Vraja Shipping Integration, Vraja shipping Connector, UPS Odoo Shipping Integration, UPS Odoo shipping Connector, UPS Shipping Integration, UPS shipping Connector, UPS vraja technologies, Odoo UPS.
UPS Shipping Label,UPS Tracking Number,UPS Rate Calculation,Odoo Real-Time Shipping Rates,Shipping Cost Automation,UPS Address Validation,International Shipping,UPS Customs Forms,Export Documentation,HS Code Shipping
Cross-Border Shipping,Odoo Duty & Tax Calculation
The UPS Shipping Odoo Integration seamlessly connects your Odoo ERP with UPS (United Parcel Service) to automate the complete shipping lifecycle—from rate calculation and label generation to tracking and delivery confirmation.
This module is designed for eCommerce, B2B, manufacturing, wholesale, and logistics-driven businesses that need a reliable, scalable, and fully automated UPS shipping solution inside Odoo.
With real-time UPS APIs, this integration eliminates manual shipping steps and ensures accurate costs, faster fulfillment, and improved customer experience.
Works seamlessly with Odoo Inventory
Supports:
Pick → Pack → Ship workflow
Multi-warehouse operations
Auto-create shipments from delivery orders
Ideal for high-volume fulfillment teams
Display UPS shipping methods on Odoo Website
Show real-time shipping rates to customers
Improve checkout accuracy and transparency
Configure UPS credentials per company
Map UPS services to Odoo delivery methods
Set default packaging, weight units, and dimensions
Supports multi-company environments
Vraja Shipping Integration''',
    'license': 'OPL-1',

    # Dependencies
    'depends': ['delivery','stock','stock_delivery','sale_management'],

    # Views
    'data': [
        'security/ir.model.access.csv',
        'data/delivery_ups.xml',
        'data/ir_crone.xml',
        'view/res_company.xml',
        'view/delivery_carrier.xml',
        'view/sale_order.xml',
        'view/stock_picking.xml',
    ],
    # Odoo Store Specific
    'images': ['static/description/cover.gif'],

    # Author
    'author': 'Vraja Technologies',
    'website': 'http://www.vrajatechnologies.com',
    'maintainer': 'Vraja Technologies',

    # Technical
    'demo': [],
    'installable': True,
    'application': True,
    'auto_install': False,
    'live_ups_url': 'https://www.vrajatechnologies.com/contactus',
    'price': '75',
    'currency': 'EUR',

}
# version changelog
#18.0
