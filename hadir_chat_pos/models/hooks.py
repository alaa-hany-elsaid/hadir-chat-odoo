# -*- coding: utf-8 -*-
"""Point of Sale hints for Hadir Chat (contract §1: pos.order created, paid, refunded). Sent after commit; the
engine re-reads each order with its own key and keeps it only while the merchant counts POS orders."""
from odoo import api, models


class PosOrder(models.Model):
    _inherit = 'pos.order'

    @api.model_create_multi
    def create(self, vals_list):
        orders = super().create(vals_list)
        pairing = self.env['hadir.pairing']
        refunds = orders.filtered(lambda o: o.amount_total < 0 or o.lines.filtered(lambda l: l.refunded_orderline_id))
        pairing._hint('pos.order', 'refunded', refunds)
        pairing._hint('pos.order', 'created', orders - refunds)
        return orders

    def write(self, vals):
        before = {o.id: o.state for o in self} if 'state' in vals else {}
        result = super().write(vals)
        if 'state' in vals:
            paid = self.filtered(lambda o: o.state in ('paid', 'done', 'invoiced') and before.get(o.id) not in ('paid', 'done', 'invoiced'))
            self.env['hadir.pairing']._hint('pos.order', 'paid', paid)
        return result
