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


class SaleOrderCoupons(models.Model):
    """H7 from the order side: Odoo 18+ redeems a coupon without writing the card (its points come from the order's
    loyalty lines), so the card hook above never sees a use. A confirmed or cancelled order hints every coupon it used."""
    _inherit = 'sale.order'

    def _hadir_used_cards(self):
        cards = self.env['loyalty.card']
        for order in self:
            if 'coupon_id' in order.order_line._fields:
                cards |= order.order_line.coupon_id
            if 'applied_coupon_ids' in order._fields:
                cards |= order.applied_coupon_ids
            if 'coupon_point_ids' in order._fields:
                cards |= order.coupon_point_ids.coupon_id
        return cards.filtered(lambda card: card.program_id.program_type in ('coupons', 'promo_code', 'next_order_coupons', 'gift_card', 'ewallet'))

    def action_confirm(self):
        result = super().action_confirm()
        self.env['hadir.pairing']._hint('loyalty.card', 'used', self._hadir_used_cards())
        return result

    def _action_cancel(self):
        cards = self._hadir_used_cards()
        result = super()._action_cancel()
        self.env['hadir.pairing']._hint('loyalty.card', 'used', cards)
        return result
