# -*- coding: utf-8 -*-
{
    "name": "Print Report Copies",
    "version": "19.0.1.0.0",
    "category": "Tools",
    "summary": "Ask how many copies to print whenever a PDF report is printed",
    "description": """
Print Report Copies
=================
When a user prints any PDF report (delivery slip, invoice, packaging slip, ...),
a small dialog asks for the number of copies. The generated PDF then contains
that many copies, so the user prints once instead of printing N times.

* Enabled per report: tick "Allow Multiple Copies" on the report.
  Reports without the tick print the standard Odoo way.
* Available to every user, no access group needed.
* At most 100 copies can be printed at once.
* No dependency on PrintNode: works with the browser print dialog, any
  printer, or a printer that is reached through an IoT Box.
""",
    "depends": ["base", "web"],
    "data": [
        "views/ir_actions_report_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "print_report_copies/static/src/js/report_copies.js",
            "print_report_copies/static/src/xml/report_copies.xml",
        ],
    },
    "installable": True,
    "application": False,
    "license": "LGPL-3",
}
