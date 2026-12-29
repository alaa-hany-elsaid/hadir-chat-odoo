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
        before = {o.id: o.state for o in self} if 'state' in vals else {}
        result = super().write(vals)
        pairing = self.env['hadir.pairing']
        if {'state', 'amount_total', 'order_line', 'commitment_date', 'validity_date'} & set(vals):
            pairing._hint('sale.order', 'updated', self)
        if 'state' in vals:
            # Quotation events (contract §1): sent, accepted (draft/sent -> sale), cancelled.
            sent = self.filtered(lambda o: o.state == 'sent' and before.get(o.id) != 'sent')
            accepted = self.filtered(lambda o: o.state == 'sale' and before.get(o.id) in ('draft', 'sent'))
            cancelled = self.filtered(lambda o: o.state == 'cancel' and before.get(o.id) in ('draft', 'sent'))
            pairing._hint('sale.order', 'sent', sent)
            pairing._hint('sale.order', 'accepted', accepted)
            pairing._hint('sale.order', 'cancelled', cancelled)
        return result


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    def write(self, vals):
        result = super().write(vals)
        if vals.get('state') == 'done' or {'carrier_tracking_ref'} & set(vals):
            done = self.filtered(lambda p: p.state == 'done' and p.picking_type_code == 'outgoing')
            self.env['hadir.pairing']._hint('stock.picking', 'done', done)
        return result

    def _action_done(self):
        result = super()._action_done()
        self.env['hadir.pairing']._hint('stock.picking', 'done', self.filtered(lambda p: p.picking_type_code == 'outgoing'))
        return result


class ProductProduct(models.Model):
    _inherit = 'product.product'

    def write(self, vals):
        result = super().write(vals)
        if {'active', 'lst_price', 'list_price', 'name', 'default_code'} & set(vals):
            self.env['hadir.pairing']._hint('product.product', 'changed', self)
        return result


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    def write(self, vals):
        result = super().write(vals)
        if {'active', 'list_price', 'name', 'is_published', 'website_published'} & set(vals):
            self.env['hadir.pairing']._hint('product.product', 'changed', self.product_variant_ids)
        return result


class StockQuant(models.Model):
    _inherit = 'stock.quant'

    def write(self, vals):
        result = super().write(vals)
        if 'quantity' in vals or 'reserved_quantity' in vals:
            self.env['hadir.pairing']._hint('stock.quant', 'changed', self)
        return result

    @api.model_create_multi
    def create(self, vals_list):
        quants = super().create(vals_list)
        self.env['hadir.pairing']._hint('stock.quant', 'changed', quants)
        return quants


CUSTOMER_MOVES = ('out_invoice', 'out_refund')


class AccountMove(models.Model):
    _inherit = 'account.move'

    def write(self, vals):
        before = {m.id: (m.state, m.payment_state) for m in self}
        result = super().write(vals)
        self._hadir_hint_changes(before)
        return result

    def _hadir_hint_changes(self, before):
        pairing = self.env['hadir.pairing']
        moves = self.filtered(lambda m: m.move_type in CUSTOMER_MOVES)
        for move in moves:
            state, payment = before.get(move.id, (None, None))
            if move.state == 'posted' and state != 'posted':
                pairing._hint('account.move', 'posted', move)
            if move.state == 'cancel' and state != 'cancel':
                pairing._hint('account.move', 'cancelled', move)
            if move.move_type == 'out_invoice' and move.payment_state != payment:
                if move.payment_state in ('paid', 'in_payment'):
                    pairing._hint('account.move', 'paid', move)
                elif move.payment_state == 'partial':
                    pairing._hint('account.move', 'partially paid', move)


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    def reconcile(self):
        # payment_state is computed and stored: it changes on reconciliation, never through write().
        moves = self.move_id.filtered(lambda m: m.move_type in CUSTOMER_MOVES)
        before = {m.id: (m.state, m.payment_state) for m in moves}
        result = super().reconcile()
        moves._hadir_hint_changes(before)
        return result

    def remove_move_reconcile(self):
        moves = self.move_id.filtered(lambda m: m.move_type in CUSTOMER_MOVES)
        before = {m.id: (m.state, m.payment_state) for m in moves}
        result = super().remove_move_reconcile()
        moves._hadir_hint_changes(before)
        return result


class AccountPayment(models.Model):
    _inherit = 'account.payment'

    def action_post(self):
        result = super().action_post()
        inbound = self.filtered(lambda p: p.payment_type == 'inbound' and p.partner_type == 'customer')
        self.env['hadir.pairing']._hint('account.payment', 'posted', inbound)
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
        pairing = self.env['hadir.pairing']
        if 'active' in vals:
            pairing._hint('res.users', 'archived' if not vals['active'] else 'created', self.filtered(lambda u: not u.share))
        if {'login', 'email'} & set(vals):
            # A linked employee goes back to «waiting for your confirmation» (contract v3/v4 §2).
            pairing._hint('res.users', 'login/email changed', self.filtered(lambda u: not u.share))
        return result
