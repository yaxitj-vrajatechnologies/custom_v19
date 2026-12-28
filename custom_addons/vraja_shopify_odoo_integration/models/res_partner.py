from ..graphql.normalization import address_identity, customer_label
"""Odoo model: res.partner. All connector implementations are maintained here."""
from odoo import models, fields
from ..graphql.model_helpers import one, company_domain
from ..graphql.client import GraphQLError, legacy_id

class SalesOrder(models.Model):
    _inherit = 'res.partner'

    shopify_customer_id = fields.Char(string="Shopify Customer ID",
                                      help="This is just a reference of shopify customer identifier", tracking=True)
    shopify_instance_id = fields.Many2one('shopify.instance.integration', string="Shopify Instance",
                                          help="This field show the instance details of shopify", tracking=True)
    shopify_address_id = fields.Char(string="Shopify Address ID", copy=False,
                                     help="This ID consider as a Shopify Customer Address ID", tracking=True)

    def create_child_customer(self, instance_id, customer_datas, customer_id):
        """This method was used if in customer response there are multiple address then we will create child customer
        address using this method
        @param : instance_id : Object of instance
                 customer_datas : json response of customer data
                 customer_id : object of main customer which is created in previous method
        """

        for address_data in customer_datas.get('addresses'):
            if not address_data.get('default'):
                country_id = self.env['res.country'].search([('name', '=', address_data.get('country'))])
                state_id = self.env['res.country.state'].search([('name', '=', address_data.get('province'))])
                customer_vals = {
                    'name': customer_id.name or '',
                    'street': address_data.get('address1', ''),
                    'street2': address_data.get('address2', ''),
                    'city': address_data.get('city', ''),
                    'zip': address_data.get('zip', ''),
                    'country_id': country_id and country_id.id or False,
                    'state_id': state_id and state_id.id or False,
                    'parent_id': customer_id.id,
                    'type': 'other',
                    'shopify_address_id': address_data.get('id', ''),
                    'shopify_instance_id': instance_id.id
                }
                existing_customer = self.env['res.partner'].search(
                    [('shopify_address_id', '=', address_data.get('id', ''))],
                    limit=1)
                if existing_customer:
                    existing_customer.write(customer_vals)
                else:
                    customer_id = self.env["res.partner"].create(customer_vals)
        return True

    def create_update_customer_shopify_to_odoo(self, instance_id, customer_line=False, so_customer_data=False,
                                               log_id=False):
        """
        This method used for create and update customer from shopify to odoo
        @param instance_id : object of instance,
            customer_line : object of customer queue line
            customer_data : json response of specific customer data
            so_customer_data : json response of customer data from sale order level
            log_id : object of log_id for create log line
        @Return : Updated or Created Customer ID / Customer Object
        """
        partner_obj = self.env["res.partner"]
        customer_data = customer_line and eval(customer_line.customer_data_to_process)
        customer_datas = so_customer_data or customer_data
        shopify_customer_id = customer_datas.get('id')
        full_name = "{0} {1}".format(customer_datas.get('first_name', '') or '',
                                     customer_datas.get('last_name', '') or '')
        customer_vals = {'name': full_name,
                         'shopify_customer_id': shopify_customer_id,
                         'email': customer_datas.get('email') or '',
                         'phone': customer_datas.get('phone') or '',
                         'shopify_instance_id': instance_id.id}

        for address_data in customer_datas.get('addresses'):
            if address_data.get('default'):
                country_id = self.env['res.country'].search([('name', '=', address_data.get('country'))])
                state_id = self.env['res.country.state'].search([('name', '=', address_data.get('province')),('country_id', '=', country_id.id)])
                customer_vals.update({
                    'street': address_data.get('address1', ''),
                    'street2': address_data.get('address2', ''),
                    'city': address_data.get('city', ''),
                    'zip': address_data.get('zip', ''),
                    'country_id': country_id and country_id.id or False,
                    'state_id': state_id and state_id.id or False,
                    'shopify_address_id': address_data.get('id', '')
                })
        existing_customer = self.env['res.partner'].search([('shopify_customer_id', '=', shopify_customer_id)],
                                                           limit=1)

        if existing_customer:
            existing_customer.write(customer_vals)
            customer_id = existing_customer
            if customer_line:
                customer_line.state = 'completed'
            msg = "Customer {0} Updated Successfully".format(full_name)
        else:
            customer_id = partner_obj.create(customer_vals)
            if customer_line:
                customer_line.state = 'completed'
            msg = "Customer {0} Created Successfully".format(full_name)
        self.env['shopify.log.line'].generate_shopify_process_line('customer', 'import', instance_id, msg, False,
                                                                   customer_data, log_id, False)
        self.create_child_customer(instance_id, customer_datas, customer_id)  # this method used to create child records
        if customer_line:
            customer_line.res_partner_id = customer_id.id
        self._cr.commit()
        return customer_id


class ResPartnerGraphQLImport(models.Model):
    _inherit = 'res.partner'

    def _graphql_import_customer(self, instance, data):
        """Resolve legacy mappings, then unique email; retain one mapping per instance."""
        ref = legacy_id(data['id'])
        mappings = self.env['shopify.customer.mapping']
        mapping = one(mappings.search([('instance_id', '=', instance.id), ('customer_ref', '=', ref)]), 'customer')
        partner = mapping.partner_id or one(self.search(company_domain(instance) + [
            ('shopify_instance_id', '=', instance.id), ('shopify_customer_id', '=', ref),
            ('parent_id', '=', False)]), 'legacy customer')
        email = (data.get('defaultEmailAddress') or {}).get('emailAddress')
        phone = (data.get('defaultPhoneNumber') or {}).get('phoneNumber')
        if not partner and email:
            partner = one(self.search(company_domain(instance) + [('parent_id', '=', False), ('email', '=ilike', email)]),
                          'customer email')
        vals = {'name': customer_label(data),
                'email': email or False, 'phone': phone or False, 'customer_rank': 1}
        if partner:
            if partner.company_id and partner.company_id != instance.company_id:
                raise GraphQLError('Customer belongs to another company.')
            if not partner.shopify_instance_id or partner.shopify_instance_id == instance:
                partner.write(vals)
        else:
            partner = self.create(dict(vals, shopify_instance_id=instance.id, shopify_customer_id=ref,
                                       company_id=instance.company_id.id))
        if not mapping:
            mappings.create({'instance_id': instance.id, 'customer_ref': ref, 'partner_id': partner.id})
        categories = self.env['res.partner.category']
        for label in data.get('tags', []):
            if label:
                categories |= self.env['res.partner.category'].search([('name','=',label)],limit=1) or self.env['res.partner.category'].create({'name':label})
        if categories:
            partner.write({'category_id':[(4,category.id) for category in categories]})
        default = data.get('defaultAddress') or (data.get('addresses') or [{}])[0]
        if default and (not partner.shopify_instance_id or partner.shopify_instance_id == instance):
            country = self.env['res.country'].search([('code','=',default.get('countryCodeV2'))],limit=1)
            state = self.env['res.country.state'].search([('country_id','=',country.id),('code','=',default.get('provinceCode'))],limit=1)
            partner.write({'street':default.get('address1'), 'street2':default.get('address2'),
                'city':default.get('city'), 'zip':default.get('zip'), 'country_id':country.id,'state_id':state.id,
                'shopify_address_id':address_identity(default.get('id'))})
        for address in data.get('addresses', []):
            if address_identity(address.get('id')) != address_identity(default.get('id')):
                self._graphql_address(instance, partner, address, 'other')
        return partner

    def _graphql_address(self, instance, partner, address, kind):
        """Map an address under the correct partner and store; do not delete historic contacts."""
        if not address:
            return partner
        ref = address_identity(address.get('id'))
        country = self.env['res.country'].search([('code', '=', address.get('countryCodeV2'))], limit=1)
        state = self.env['res.country.state'].search([('country_id', '=', country.id),
                                                     ('code', '=', address.get('provinceCode'))], limit=1)
        vals = {'name': ' '.join(filter(None, [address.get('firstName'), address.get('lastName')])) or partner.name,
                'street': address.get('address1'), 'street2': address.get('address2'),
                'city': address.get('city'), 'zip': address.get('zip'), 'phone': address.get('phone'),
                'country_id': country.id, 'state_id': state.id, 'parent_id': partner.id,
                'type': kind, 'shopify_instance_id': instance.id, 'shopify_address_id': ref,
                'company_id': instance.company_id.id}
        same_address = bool(vals['street']) and all((partner[key] or '') == (vals[key] or '') for key in ('street','street2','city','zip')) and partner.country_id.id == vals['country_id']
        if (ref and address_identity(partner.shopify_address_id) == ref) or same_address:
            return partner
        domain = [('parent_id', '=', partner.id), ('shopify_instance_id', '=', instance.id)]
        if ref:
            domain += ['|',('shopify_address_id', '=', ref),('shopify_address_id', '=', address.get('id'))]
        else:
            domain += [(key, '=', vals[key] or False) for key in ('street', 'street2', 'city', 'zip', 'country_id')]
        matches = self.search(domain)
        preferred = matches.filtered(lambda record: record.type == kind)
        existing = one(preferred or matches, 'customer address')
        if existing:
            # Reuse the address without changing historical invoice/delivery classification.
            if existing.type in ('invoice','delivery'):
                vals.pop('type', None)
            existing.write(vals)
            return existing
        return self.create(vals)
