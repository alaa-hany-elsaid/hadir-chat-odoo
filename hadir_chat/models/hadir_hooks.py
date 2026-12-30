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
        if 'partner_shipping_id' in vals:
            # H6 (module freeze 2026-12-30): the order's delivery address changed.
            pairing._hint('sale.order', 'address changed', self)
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
        if {'carrier_tracking_ref', 'carrier_id'} & set(vals):
            # H5 (module freeze 2026-12-30): tracking number or carrier set or changed, before done too. The fields
            # come from Odoo's delivery module; without it they never appear in vals.
            outgoing = self.filtered(lambda p: p.picking_type_code == 'outgoing')
            self.env['hadir.pairing']._hint('stock.picking', 'tracking changed', outgoing)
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
        if {'invoice_date_due', 'invoice_payment_term_id'} & set(vals):
            # Session 4 H4: a posted customer invoice's due date or terms changed.
            posted = self.filtered(lambda m: m.move_type == 'out_invoice' and m.state == 'posted')
            self.env['hadir.pairing']._hint('account.move', 'due changed', posted)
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
            if move.state == 'draft' and state == 'posted':
                # H4 (module freeze 2026-12-30): reset to draft = no longer issued.
                pairing._hint('account.move', 'reset to draft', move)
            if move.move_type == 'out_invoice' and payment is not None and move.payment_state != payment:
                if move.payment_state in ('paid', 'in_payment'):
                    pairing._hint('account.move', 'paid', move)
                elif move.payment_state == 'partial':
                    pairing._hint('account.move', 'partially paid', move)
                # H1: every change, unpaid and reversed too (reconcile and unreconcile).
                pairing._hint('account.move', 'payment_state changed', move)
                rank = {'not_paid': 0, 'partial': 1, 'in_payment': 2, 'paid': 3}
                if move.payment_state == 'reversed' or rank.get(move.payment_state, 0) < rank.get(payment, 0):
                    # Session 4 H3: the open amount went back up (unreconciled, reversed).
                    pairing._hint('account.move', 'payment changed', move)
            if move.move_type == 'out_invoice' and move.state != state and state is not None:
                # H10: an order's invoice_status follows its invoices (a computed field, never written).
                orders = move.invoice_line_ids.sale_line_ids.order_id if 'sale_line_ids' in move.invoice_line_ids._fields else self.env['sale.order']
                pairing._hint('sale.order', 'invoice_status changed', orders)


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    def _hadir_customer_moves(self):
        # The invoices on either side of the matching: unreconciling from the payment's side changes the invoice too.
        matched = self.matched_debit_ids.debit_move_id | self.matched_credit_ids.credit_move_id
        return (self.move_id | matched.move_id).filtered(lambda m: m.move_type in CUSTOMER_MOVES)

    def reconcile(self):
        # payment_state is computed and stored: it changes on reconciliation, never through write().
        moves = self._hadir_customer_moves()
        before = {m.id: (m.state, m.payment_state) for m in moves}
        result = super().reconcile()
        (moves | self._hadir_customer_moves())._hadir_hint_changes(before)
        return result

    def remove_move_reconcile(self):
        moves = self._hadir_customer_moves()
        before = {m.id: (m.state, m.payment_state) for m in moves}
        result = super().remove_move_reconcile()
        moves._hadir_hint_changes(before)
        return result


class AccountPayment(models.Model):
    _inherit = 'account.payment'

    def _hadir_customer(self):
        return self.filtered(lambda p: p.payment_type == 'inbound' and p.partner_type == 'customer')

    def action_post(self):
        result = super().action_post()
        self.env['hadir.pairing']._hint('account.payment', 'posted', self._hadir_customer())
        return result

    def write(self, vals):
        posted = self.filtered(lambda p: p.state not in ('draft', 'cancel', 'canceled', 'rejected'))
        result = super().write(vals)
        if vals.get('state') in ('cancel', 'canceled', 'rejected', 'draft'):
            # Session 4 H1: a posted payment cancelled, rejected or reset by writing state directly.
            self.env['hadir.pairing']._hint('account.payment', 'cancelled', posted._hadir_customer())
        if {'amount', 'date', 'partner_id', 'journal_id', 'memo', 'ref'} & set(vals):
            # H2 (module freeze 2026-12-30): a posted payment edited.
            self.env['hadir.pairing']._hint('account.payment', 'updated', posted._hadir_customer())
        return result

    def action_cancel(self):
        result = super().action_cancel()
        self.env['hadir.pairing']._hint('account.payment', 'cancelled', self._hadir_customer())
        return result

    def action_draft(self):
        result = super().action_draft()
        self.env['hadir.pairing']._hint('account.payment', 'reset to draft', self._hadir_customer())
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
