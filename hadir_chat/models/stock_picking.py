# -*- coding: utf-8 -*-
from odoo import models


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    def action_hadir_send(self):
        """«WhatsApp» on a delivery: to the delivery's own contact, with its PDF if chosen (contract R10)."""
        self.ensure_one()
        return self.env['hadir.send.message'].action_open(self.partner_id, self)
