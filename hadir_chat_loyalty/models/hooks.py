# -*- coding: utf-8 -*-
"""Loyalty hints for Hadir Chat (module freeze 2026-12-30, H7): a coupon used or its points changed. Sent after commit;
the engine re-reads the card with its own key."""
from odoo import api, models


class LoyaltyCard(models.Model):
    _inherit = 'loyalty.card'

    @api.model_create_multi
    def create(self, vals_list):
        cards = super().create(vals_list)
        self.env['hadir.pairing']._hint('loyalty.card', 'created', cards)
        return cards

    def write(self, vals):
        result = super().write(vals)
        if {'use_count', 'points'} & set(vals):
            self.env['hadir.pairing']._hint('loyalty.card', 'used', self)
        return result
