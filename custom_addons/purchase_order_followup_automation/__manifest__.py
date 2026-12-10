{
    'name': 'Purchase Order Follow-Up Automation',
    'summary': 'Automatic vendor reminders and reply tracking for purchase orders',
    'version': '18.0.1.0.0',
    'category': 'Purchases',
    'author': 'Vraja Technologies',
    'license': 'LGPL-3',
    'depends': ['purchase', 'mail'],
    'data': [
        'data/mail_template.xml',
        'data/ir_cron.xml',
        'views/purchase_order_views.xml',
    ],
    'installable': True,
    'application': False,
}
