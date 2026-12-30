# -*- coding: utf-8 -*-
"""One-use coupons a Hadir Chat journey sends (E2, right coupon_create). A discount reward makes Odoo create its own
discount product, which the automation user may not do (it never creates products), so the coupon is made here: the
caller and the values are checked first, then the program, its rule and reward, and the card are created as superuser
in one transaction."""
from odoo import fields, models

from odoo.addons.hadir_chat.models.hadir_money import HadirRefused, check_caller

MODES = ('percent', 'per_order')


class LoyaltyProgram(models.Model):
    _inherit = 'loyalty.program'

    def hadir_create_coupon(self, code, discount, discount_mode='percent', minimum_amount=0, max_amount=0,
                            expiration_date=None, name=None):
        """{program_id, card_id, code, duplicate}. The program is found by name (else made once: coupons, with a code,
        on the current order); the card is one use (1 point). The same code again on the same program answers that card
        (duplicate: true). Refusals: invalid_amount, invalid_mode, code_taken (the code belongs to another program)."""
        check_caller(self.env, 'coupon_create')
        try:
            discount = float(discount)
            minimum_amount = float(minimum_amount or 0)
            max_amount = float(max_amount or 0)
        except (TypeError, ValueError):
            raise HadirRefused('invalid_amount', 'Amounts must be numbers.') from None
        if discount_mode not in MODES:
            raise HadirRefused('invalid_mode', 'discount_mode is percent or per_order.')
        if discount <= 0 or (discount_mode == 'percent' and discount > 100) or minimum_amount < 0 or max_amount < 0:
            raise HadirRefused('invalid_amount', 'The discount must be above zero (and at most 100 percent).')
        code = str(code or '').strip()[:64]
        if not code:
            raise HadirRefused('invalid_amount', 'A code is needed.')
        if not name:
            name = f'Hadir: {discount:g}{"%" if discount_mode == "percent" else ""}'
        Program = self.env['loyalty.program'].sudo()
        Card = self.env['loyalty.card'].sudo()
        existing = Card.search([('code', '=', code)], limit=1)
        if existing:
            if existing.program_id.name != name:
                raise HadirRefused('code_taken', 'That code belongs to another coupon.')
            return {'program_id': existing.program_id.id, 'card_id': existing.id, 'code': existing.code, 'duplicate': True}
        program = Program.search([('name', '=', name), ('program_type', '=', 'coupons')], limit=1)
        if not program:
            reward = {'reward_type': 'discount', 'discount': discount, 'discount_mode': discount_mode,
                      'discount_applicability': 'order', 'required_points': 1}
            if max_amount and 'discount_max_amount' in self.env['loyalty.reward']._fields:
                reward['discount_max_amount'] = max_amount
            program = Program.create({
                'name': name, 'program_type': 'coupons', 'applies_on': 'current', 'trigger': 'with_code',
                'rule_ids': [(0, 0, {'reward_point_amount': 1, 'reward_point_mode': 'order', 'minimum_amount': minimum_amount})],
                'reward_ids': [(0, 0, reward)],
            })
        card = Card.create({'program_id': program.id, 'code': code, 'points': 1,
                            'expiration_date': fields.Date.to_date(expiration_date) if expiration_date else False})
        return {'program_id': program.id, 'card_id': card.id, 'code': card.code, 'duplicate': False}


class LoyaltyCard(models.Model):
    _inherit = 'loyalty.card'

    def hadir_usage(self):
        """{card_id: {code, use_count, points, program_id}} for Hadir's H7 re-read. use_count is computed from sale and
        Point of Sale order lines, which the automation user may not read (pos.order.line), so it is read here as
        superuser, for the automation user only; nothing else of the orders is given."""
        check_caller(self.env)
        return {card.id: {'code': card.code, 'use_count': card.use_count, 'points': card.points,
                          'program_id': card.program_id.id}
                for card in self.sudo().exists()}
