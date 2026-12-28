"""Shared connector utility functions; no Odoo model declarations."""



def job_action(jobs):
    """Open durable outbound jobs for review after enqueueing."""
    return {'type': 'ir.actions.act_window', 'name': 'Shopify GraphQL Jobs',
            'res_model': 'shopify.graphql.outbound.job', 'view_mode': 'list,form',
            'domain': [('id', 'in', jobs.ids)]}
