import logging
from odoo import models, fields, api, _
from odoo.exceptions import UserError
import json

_logger = logging.getLogger("Woocommerce Webhook")


class WoocommerceWebhook(models.Model):
    _name = "woocommerce.webhook"
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Woocommerce Webhook'

    webhook_name = fields.Char(string='Name')
    state = fields.Selection([('active', 'Active'), ('paused', 'Paused'), ('disabled', 'Disabled')], default='active')
    webhook_id = fields.Char('Webhook Id in Woocommerce')
    delivery_url = fields.Text("Delivery URL")
    webhook_action = fields.Selection([('customer.created', 'When Customer Created.'),
                                       ('product.created', 'When product created.'),
                                       ('order.updated', 'When Order Created/Updated')])
    instance_id = fields.Many2one("woocommerce.instance.integration",
                                  string="This Woocommerce instance has generated a Webhook.",
                                  ondelete="cascade")

    @api.model_create_multi
    def create(self, values):
        """
        This method is used to create a webhook.
        """
        result = self.env[self._name]

        for val in values:
            available_webhook = self.search(
                [('instance_id', '=', val.get('instance_id')), ('webhook_action', '=', val.get('webhook_action'))],
                limit=1)
            if available_webhook:
                raise UserError(_('Webhook is already created with the same ID.'))

            rec = super(WoocommerceWebhook, self).create(val)
            rec.get_webhook()
            _logger.info("CREATE WEBHOOK : %s", result)
            result |= rec

        return result

    def get_webhook(self):
        """
        Creates webhook in woocommerce Store for webhook in Odoo if no webhook is
        there, otherwise updates status of the webhook, if it exists in woocommerce store.
        """
        instance_obj = self.instance_id
        if not instance_obj or instance_obj._name == '_unknown':
            raise UserError(_("WooCommerce instance is not defined for this webhook."))
        route = self.get_route()
        current_url = instance_obj.get_base_url()
        url = current_url + route
        _logger.info("Webhook URL : %s", url)
        if url[:url.find(":")] == 'http':
            raise UserError(_("Address protocol http:// is not supported for creating the webhooks."))

        webhook_vals = {
            "name": self.webhook_name,
            "topic": self.webhook_action,
            "delivery_url": url,
            "format": "json",
            "status": "active"
        }
        webhook_json = json.dumps(webhook_vals)
        woocommerce_webhook_api = (
            "{0}/wp-json/wc/v3/webhooks".format(
                instance_obj.woocommerce_url
            ))
        params = "per_page=100"
        response_status, response_data, next_page_link = instance_obj.woocommerce_api_calling_process(
            "POST",
            woocommerce_webhook_api,
            webhook_json,
            params)
        _logger.info("Creates webhook in Woocommerce Store : %s", response_data)
        if response_status and isinstance(response_data, dict):
            webhook_id = response_data.get("id")
            if webhook_id:
                self.write({
                    "webhook_id": webhook_id,
                    "delivery_url": url,
                    "state": "active"
                })
        else:
            # raise UserError(_("Failed to create webhook on WooCommerce."))
            _logger.info("Failed to Create webhook in Woocommerce Store : %s", response_data)
            activity_vals = {
                'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
                'res_model_id': self.env['ir.model']._get_id(instance_obj._name),
                'res_id': instance_obj.id,
                'summary': "WooCommerce webhook create Error!",
                'note': f"Failed to Create webhook in Woocommerce Store {response_data}",
                'user_id': instance_obj.responsible_user_id.id if instance_obj.responsible_user_id else self.env.user.id
            }
            self.env['mail.activity'].sudo().create(activity_vals)
            return False
        return True

    def get_route(self):
        """
        Gives delivery URL for the webhook as per the Webhook Action.
        """
        route = ''
        webhook_action = self.webhook_action
        if webhook_action == 'customer.created':
            route = "/woocommerce/webhook/customer_create"
        elif webhook_action == 'order.created':
            route = "/woocommerce/webhook/orders_create"
        elif webhook_action == 'product.created':
            route = "/woocommerce/webhook/products_create"
        elif webhook_action == 'order.updated':
            route = "/woocommerce/webhook/orders_update"
        return route

    def unlink(self):
        """
        This method is used to unlink webhook from the Woocommerce Store.
        :return:
        """
        webhook_ids = self.mapped('webhook_id')
        bas_url = self.instance_id.woocommerce_url

        if webhook_ids:
            data = {"delete": webhook_ids}
            route = '/wp-json/wc/v3/webhooks/batch'
            url = f"{bas_url}{route}"
            params = {"force": True}
            webhook_json = json.dumps(data)
            _logger.info('>>>>>>>>>>>>>>> Delete API URL >>>>>>>%s' % url)
            try:
                response_status, response_data, next_page_link = self.instance_id.woocommerce_api_calling_process(
                    "POST", url, request_data=webhook_json, params=params)
            except Exception as err:
                raise UserError(_(f"Something went wrong while deleting webhook {err}"))

            if not response_status:
                raise UserError(_(f"Something went wrong while deleting webhook {response_data}"))

        _logger.info("Webhook deleted successfully.")
        return super(WoocommerceWebhook, self).unlink()

    def action_toggle_webhook_status(self, status=False):
        """
        Toggles the webhook status between Active and Paused in woocommerce.
        """
        if not self:
            return True

        for hook in self:
            status = status if status else "paused" if hook.state == "active" else "active"
            bas_url = self.instance_id.woocommerce_url
            route = '/wp-json/wc/v3/webhooks/'
            url = f"{bas_url}{route}{self.webhook_id}"
            try:
                response_status, response_data, next_page_link = self.instance_id.woocommerce_api_calling_process("PUT",
                                                                                                                  url,
                                                                                                                  params={
                                                                                                                      "status": status})
            except Exception as error:
                raise UserError(_("Something went wrong while Updating Webhook.\n\nPlease Check your Connection and "
                                  "Instance Configuration.\n\n" + str(error)))

            if response_status and isinstance(response_data, dict):
                hook.state = status
            else:
                raise UserError(f"Something went wrong while changing status of the webhook - {response_data}")
        _logger.info(f"WooCommerce Webhook status Updated for {self}.")
        return True
