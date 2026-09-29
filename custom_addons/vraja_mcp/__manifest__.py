# -*- coding: utf-8 -*-
{
    # App information
    "name": "MCP AI Automation",
    "category": "Productivity",
    "version": "19.0.1.0.0",
    'sequence': 1,
    "summary": "Send natural-language instructions to an LLM, which acts on Odoo"
    "data through the MCP Server module",
    'license': 'OPL-1',
    'description': """""",

    # Dependencies
    "depends": ["base", "mail", "mcp_server","ai_app"],

    # Views
    "data": [
        "security/ir.model.access.csv",
        "views/mcp_operation_view.xml",
    ],

    # Odoo Store Specific
    'images': [],

    # Author
    'author': 'Vraja Technologies',
    'maintainer': 'Vraja Technologies',
    'website': 'www.vrajatechnologies.com',
    'live_test_url': 'http://www.vrajatechnologies.com/contactus',

    #Technical
    'demo': [],
    'installable': True,
    'application': True,
    'auto_install': False,
    'price': '',
    'currency': 'EUR',
}