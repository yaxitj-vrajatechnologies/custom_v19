# -*- coding: utf-8 -*-pack
{  # App information
    'name': 'Odoo WooCommerce Connector | Odoo WooCommerce Integration | WooCommerce Odoo Connector | WooCommerce to Odoo Sync',
    'category': 'eCommerce',
    'version': '19.0.1.1',
    'summary': """
    WooCommerce is a complete e-commerce platform that lets you start, grow, and manage a business. By Connecting WooCommerce with Odoo Say no to spending lots of time by Automate almost all Operations like Import/Export Products and Collections, Import Customers, Import Orders, Publish/Unpublish Products, etc. Analyze marketplaces with the help of Detailed Reports and Comparison to grow your business.
    Centralized Inventory Management, Order Management, Customer data management, Product Management.
    Merge & Supervise WooCommerce Activities in Odoo through the Implementation of WooCommerce Integration.
    WooCommerce odoo, WooCommerce Odoo Connector, WooCommerce Odoo Integration, WooCommerce Connector PRO, WooCommerce Connector, WooCommerce Integration, E-commerce Integration, WooCommerce Odoo Sync, E-commerce Platform Integration, Odoo WooCommerce Module, WooCommerce bridge for odoo, multi channel ecommerce
vraja_ecommerce_solution
    """,
    'description': """ """,
    'depends': ['delivery', 'sale_stock', 'sale_management', 'account', 'website_sale'],
    'data': [
        'security/ir.model.access.csv',
        'wizard/woocommerce_operations_view.xml',
        'wizard/prepare_product_for_export_woocommerce_instance.xml',
        "wizard/woocommerce_export_product_category.xml",
        'data/product_data.xml',
        'data/cron.xml',
        'data/woocommerce_order_status.xml',
        'views/order_data_queue.xml',
        'views/woocommerce_log.xml',
        'views/woocommerce_instance_integration.xml',
        'views/woocommerce_payment_gateway.xml',
        'views/woocommerce_shipping_method.xml',
        'views/woocommerce_product_listing.xml',
        'views/woocommerce_product_listing_item.xml',
        'views/woocommerce_product_image.xml',
        'views/customer_data_queue.xml',
        'views/woocommerce_product_category.xml',
        'views/woocommerce_product_tags.xml',
        'views/woocommerce_taxes.xml',
        'views/woocomerce_financial_status_configuration.xml',
        'views/woocommerce_order_workflow_automation.xml',
        'views/product_data_queue.xml',
        'views/woocommerce_inventory_data_queue.xml',
        'views/menu_item.xml',
        'views/res_partner_view.xml',
        'views/sale_order.xml',
        'views/account_tax.xml',
        'views/delivery_carrier.xml',
        'views/product_product.xml',
        'views/product_template.xml',
        'views/account_move_view.xml',
        'views/stock_picking.xml'
    ],

    'images': ['static/description/cover.gif'],
    'author': 'Vraja Technologies',
    'maintainer': 'Vraja Technologies',
    'website': 'https://www.vrajatechnologies.com',
    'live_test_url': 'https://www.vrajatechnologies.com/contactus',
    'installable': True,
    'application': True,
    'auto_install': False,
    'license': 'OPL-1',
    'price': '149',
    'currency': 'EUR',
    'cloc_exclude': [
        'wordpress/**/*',
    ]
}
