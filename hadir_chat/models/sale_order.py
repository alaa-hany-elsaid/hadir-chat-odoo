# -*- coding: utf-8 -*-
from odoo import models


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    def action_hadir_send(self):
        self.ensure_one()
        return self.env['hadir.send.message'].action_open(self.partner_id, self)
