from datetime import datetime
from zoneinfo import ZoneInfo

from odoo import api, fields, models


class EcontTrackingEvent(models.Model):
    _name = 'econt.tracking.event'
    _description = "Econt Tracking Event"

    event_time = fields.Char(string="Time", help="Date and time of the event (Bulgarian time).")
    description = fields.Char(string="Event")
    office = fields.Char(string="Office")
    city = fields.Char(string="City")
    picking_id = fields.Many2one("stock.picking", string="Delivery Order", ondelete='cascade')

    @api.model
    def econt_format_date(self, value, date_format="%Y-%m-%d %H:%M"):
        """ Econt returns its dates as unix timestamps in milliseconds: convert them to Bulgarian time """
        if not value:
            return False
        if isinstance(value, (int, float)) or str(value).isdigit():
            return datetime.fromtimestamp(int(value) / 1000, tz=ZoneInfo("Europe/Sofia")).strftime(date_format)
        return str(value)
