# -*- coding: utf-8 -*-
{
    'name': 'Vendor Pricelist AI Update',
    'category': 'Purchases',
    'version': '19.0.1.0',
    'sequence': 5,
    'summary': """Generate vendor pricelist file, match vendor's returned price file using AI, and auto-update Vendor Pricelists (product.supplierinfo).""",
    'description': """
                    Vendor Pricelist AI Update
                    ===========================
                    * Select a Vendor and generate a XLSX file of that vendor's current Vendor
                      Pricelist lines (product.supplierinfo), with the exact column order used
                      in the "Export pour MAJ tarifs fournisseur" template.
                    * Upload the price file received back from the vendor.
                    * Run AI matching (OpenAI / Claude / Gemini, using the existing AI Agent
                      configuration) to match vendor products, extract the latest price,
                      quantity, discount, transport cost, other fees, lead time, start date and
                      end date.
                    * Review the AI Response, Matched/Unmatched product detail, and any API
                      Error, each in its own notebook tab.
                    * Apply the AI result to the Vendor Pricelist (product.supplierinfo) with
                      automatic history handling:
                        - same start date & currently open (no end date)  -> update price/fields
                        - no line with that start date                     -> create new line
                        - other open lines (different start date, no end)  -> close them by
                          setting End Date = (new Start Date - 1 day)   
                    """,

    'license': 'OPL-1',

    'depends': ['product', 'purchase', 'mail', 'ai_app'],

    'data': [
        'security/ir.model.access.csv',
        'data/ir_sequence.xml',
        'views/vendor_pricelist_update_views.xml',
        'views/ai_prompt_vts_view.xml',
        'data/ai_prompt_data.xml',
    ],

    'assets': {
        'web.assets_backend': [
            'ai_vendor_pricelist_update_vts/static/src/js/binary_field_dragdrop.js',
            'ai_vendor_pricelist_update_vts/static/src/scss/binary_field_dragdrop.scss',
        ],
    },

    'author': 'Vraja Technologies',
    'maintainer': 'Vraja Technologies',
    'website': 'www.vrajatechnologies.com',
    'live_test_url': 'http://www.vrajatechnologies.com/contactus',

    'demo': [],
    'installable': True,
    'application': False,
    'auto_install': False,
    'price': '',
    'currency': 'EUR',
}
