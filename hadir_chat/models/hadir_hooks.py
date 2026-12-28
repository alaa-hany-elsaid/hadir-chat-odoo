# -*- coding: utf-8 -*-
"""Event hints for Hadir Chat (sent after commit; the engine re-reads each record itself)."""
from odoo import api, models


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    @api.model_create_multi
    def create(self, vals_list):
        orders = super().create(vals_list)
        self.env['hadir.pairing']._hint('sale.order', 'created', orders)
        return orders

    def write(self, vals):
        result = super().write(vals)
        if {'state', 'amount_total', 'order_line', 'commitment_date'} & set(vals):
            self.env['hadir.pairing']._hint('sale.order', 'updated', self)
        return result


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    def write(self, vals):
        result = super().write(vals)
        if vals.get('state') == 'done':
            self.env['hadir.pairing']._hint('stock.picking', 'done', self)
        return result


class AccountMove(models.Model):
    _inherit = 'account.move'

    def write(self, vals):
        result = super().write(vals)
        if vals.get('state') == 'posted':
            self.env['hadir.pairing']._hint('account.move', 'posted', self)
        if vals.get('payment_state') in ('paid', 'in_payment'):
            self.env['hadir.pairing']._hint('account.move', 'paid', self)
        return result


class ResUsers(models.Model):
    _inherit = 'res.users'

    @api.model_create_multi
    def create(self, vals_list):
        users = super().create(vals_list)
        internal = users.filtered(lambda u: not u.share)
        self.env['hadir.pairing']._hint('res.users', 'created', internal)
        return users

    def write(self, vals):
        result = super().write(vals)
        if 'active' in vals:
            self.env['hadir.pairing']._hint('res.users', 'archived' if not vals['active'] else 'created', self.filtered(lambda u: not u.share))
        return result
