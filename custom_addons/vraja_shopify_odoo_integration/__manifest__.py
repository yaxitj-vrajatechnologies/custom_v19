# -*- coding: utf-8 -*-
{

    # App information
    'name': 'Shopify Odoo Integration | Shopify Odoo Connector | Odoo Shopify Connector | Shopify to Odoo Sync | Vraja Shopify',
    'category': 'eCommerce',
    'version': '19.0.6.2',
    'summary': '''Powerful Shopify–Odoo Connector to sync products, orders, customers, inventory, payments, and fulfillment in real time.
    Shopify is a complete e-commerce platform that lets you start, grow, and manage a business. By Connecting Shopify with Odoo Say no to spending lots of time by Automate almost all Oper sations like Import/Export Products and Collections, Import Customers, Import/Update Orders, Publish/Unpublish Products and Collections, etc. Analyze marketplaces with the help of Detailed Reports and Comparison to grow your business.
    Centralized Inventory Management,Order Management,Customer data management,Product Management,Accounting
    Merge & Supervise Shopify Activities in Odoo through the Implementation of Shopify Integration.
    Shopify odoo, Shopify Odoo Connector, Shopify Odoo Integration, Shopify Odoo Shopify Connector PRO, Shopify Connector, Odoo Multi-Channel Sale, Shopify Connector,Shopify Integration,E-commerce Integration,Shopify Odoo Sync,E-commerce Platform Integration,Odoo Shopify Module,Shopify bridge for odoo,multi channel ecommerce
Shopify Odoo Product Sync , Shopify Order Sync Odoo, Shopify Customer Sync Odoo, Shopify Inventory Sync Odoo, Shopify Price Sync Odoo, Shopify Fulfillment Sync Odoo
vraja_ecommerce_integrations
Shopify Multi Store Odoo Connector,Shopify Multi Company Odoo,Shopify Multi Currency Odoo Integration
Shopify REST API Odoo,Shopify Webhook Integration Odoo,Shopify GraphQL API Odoo,Odoo Shopify API Connector,Shopify Custom Integration Odoo
Best Shopify Odoo Connector,Sync Shopify orders to Odoo ERP,Shopify fulfillment automation Odoo,Shopify inventory sync with Odoo
Shopify ERP Integration for Odoo | Odoo Shopify Commerce Automation | Odoo Shopify Webhook | Shopify API Bridge for Odoo
vraja_ecommerce_solution''',
    'license': 'OPL-1',
    'description': '',

    # Author
    'author': 'Vraja Technologies',
    'website': 'https://www.vrajatechnologies.com',
    'maintainer': 'Vraja Technologies',

    # Dependencies
    'depends': ['delivery', 'sale_stock', 'sale_management', 'account', 'stock_delivery', 'mail'],
    'external_dependencies': {'python': ['requests'], 'bin': []},

    # Views
    'data': [
        'security/ir.model.access.csv',
        'wizard/shopify_operations.xml',
        'data/product_product.xml',
        'data/ir_cron.xml',
        'security/ir_rule.xml',
        'wizard/prepare_product_for_export_shopify_instance.xml',
        'wizard/export_product_to_shopify.xml',
        'views/order_workflow_automation.xml',
        'views/shopify_location.xml',
        'views/shopify_payment_gateway.xml',
        'views/shopify_financial_status_configuration.xml',
        'views/shopify_log.xml',
        'views/shopify_log_line.xml',
        'data/ir_sequence.xml',
        'views/order_data_queue.xml',
        'views/shopify_product_listing.xml',
        'views/shopify_product_listing_item.xml',
        'views/product_data_queue.xml',
        'views/inventory_data_queue.xml',
        'views/sale_order.xml',
        'views/ir_cron.xml',
        'views/res_partner.xml',
        'views/stock_picking.xml',
        'views/shopify_instance_integration.xml',
        'views/customer_data_queue.xml',
        'views/delivery_carrier.xml',
        'views/shopify_product_image.xml',
        'views/account_move.xml',
        'views/shopify_graphql_outbound_job.xml',
        'views/shopify_graphql_inbound_job.xml',
        'views/shopify_graphql_refund.xml',
        'views/shopify_graphql_return.xml',
        'views/shopify_graphql_inventory_adjustment.xml',
        'data/shopify_alert_operation.xml',
        'data/mail_template.xml',
        'views/shopify_failure_alert.xml',
        'views/shopify_retry_record.xml',
        'views/shopify_settlement_bundle.xml',
        'views/menu_item.xml',
    ],
    'assets': {'web.assets_frontend': []},

    # Odoo Store Specific
    'images': ['static/description/cover.gif'],

    # Technical
    'demo': [],
    'installable': True,
    'application': True,
    'auto_install': False,
    'live_test_url': 'https://www.vrajatechnologies.com/contactus',
    'price': '135',
    'currency': 'EUR',

}
# version changelog
