# -*- coding: utf-8 -*-
from odoo import models


class AccountMove(models.Model):
    _inherit = 'account.move'

    def action_hadir_send(self):
        self.ensure_one()
        return self.env['hadir.send.message'].action_open(self.partner_id, self)
