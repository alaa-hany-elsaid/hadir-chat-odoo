# -*- coding: utf-8 -*-
from odoo import models


class AccountMove(models.Model):
    _inherit = 'account.move'

    def action_hadir_send(self):
        self.ensure_one()
        return self.env['hadir.send.message'].action_open(self.partner_id, self)

    def action_hadir_conversations(self):
        """The customer's Hadir Chat conversations, with a reply from here (owner item 6)."""
        self.ensure_one()
        return self.env['hadir.conversations'].action_open(self.partner_id)

    def action_hadir_payment_link(self):
        self.ensure_one()
        return self.env['hadir.pairing']._customer_link('pay', self)
