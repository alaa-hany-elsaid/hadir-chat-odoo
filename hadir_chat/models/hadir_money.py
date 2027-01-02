# -*- coding: utf-8 -*-
"""Money writes for Hadir Chat, in one place (module freeze 2026-12-30).

Odoo posts an invoice or a payment only for a Billing user or as superuser (account.move._post). Hadir's automation
user never gets Billing, so every money write goes through these methods instead: each one checks the caller, the
right the engine turned on, the record, the company and the amount with the caller's own access first, and only the
final posting step runs as superuser. Nothing is ever deleted; a refusal never leaves a draft behind.

Public methods (JSON-2 callable, the module's technical users only):
  sale.order.hadir_invoice_and_post(ids)                       right order_mark_paid
  account.move.hadir_post(ids)                                  right order_mark_paid or payment_record
  account.move.hadir_register_payment(ids, amount_minor, ...)   right order_mark_paid, payment_record or bank_payments
  account.payment.hadir_cancel(ids)                             right payment_cancel_own, Hadir's own payments only
The staff tool odoo.record_payment (v2) uses record_payment() below as well.
"""
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

HADIR_PREFIX = 'HADIR-'
PAYMENT_RIGHTS = ('order_mark_paid', 'payment_record', 'bank_payments', 'erp_write', 'payment_links')
# account.payment once confirmed: 'posted' on 16-17, in_process / paid on 18-19, paid / reconciled on 20 (a payment
# matched to its invoice is 'reconciled'; found by the E1 check, 2026-12-30).
PAID_STATES = ('posted', 'in_process', 'paid', 'reconciled')


class HadirRefused(UserError):
    """A refusal with a stable code; the message starts with the code so JSON-2 callers can branch on it."""

    def __init__(self, code, message):
        self.code = code
        super().__init__(f'{code}: {message}')



def _can_read(records):
    """records.check_access('read') on Odoo 18+; check_access_rights + check_access_rule on 16-17."""
    if hasattr(records, 'check_access'):
        records.check_access('read')
    else:
        records.check_access_rights('read')
        records.check_access_rule('read')

def _payment_memo_field(payment_model):
    return 'memo' if 'memo' in payment_model._fields else 'ref'


def check_caller(env, *rights):
    """The caller is one of the module's technical users and Hadir lists one of `rights` right now."""
    pairing = env['hadir.pairing'].sudo()
    # Money: the automation user only, never the read-only «حاضر AI» user.
    if env.uid != int(pairing._param('bot_user_id') or 0):
        raise AccessError(_('Only Hadir Chat may ask for this.'))
    listed = set((pairing._param('rights') or '').split(','))
    if rights and not listed & set(rights) and pairing._refresh_rights_once():
        # Right after pairing the rights may not be here yet: fetched once, then checked again.
        listed = set((pairing._param('rights') or '').split(','))
    if rights and not listed & set(rights):
        raise HadirRefused('right_missing', 'Hadir Chat has not turned this on for this database.')


def _lock_check(invoice, date):
    company = invoice.company_id
    # The company locks that cover a bank or cash entry, as each version has them: fiscalyear (all), period (16-17),
    # hard (18+). The sale lock covers sale journals only: Odoo books a payment inside it on the bank's own date.
    names = ('fiscalyear_lock_date', 'period_lock_date', 'hard_lock_date')
    lock = max(filter(None, [company[name] for name in names if name in company._fields]), default=None)
    if lock and date <= lock:
        raise HadirRefused('period_closed', 'That date is in a closed period.')


def _default_journal(invoice, journal_id):
    Journal = invoice.env['account.journal']
    if journal_id:
        journal = Journal.browse(int(journal_id)).exists()
        if not journal or journal.type not in ('bank', 'cash') or journal.company_id != invoice.company_id:
            raise HadirRefused('wrong_journal', 'Use a bank or cash journal of the invoice\'s company.')
        return journal
    domain = [('type', '=', 'bank'), ('company_id', '=', invoice.company_id.id)]
    journals = Journal.search(domain)
    same = journals.filtered(lambda j: (j.currency_id or j.company_id.currency_id) == invoice.currency_id)
    journal = (same or journals)[:1]
    if not journal:
        raise HadirRefused('no_journal', 'The invoice\'s company has no bank journal.')
    return journal


def digits_of(currency_digits):
    """The decimals Hadir used to make amount_minor (owner, 2026-12-31: amounts carry their decimals). Required: without
    it the payment is refused before anything is read, so an amount is never read with this database's own decimals
    (Odoo may keep IQD at 0 or 3, Hadir keeps it at 2)."""
    if currency_digits in (None, ''):
        raise HadirRefused('currency_digits_required', 'The payment must say how many decimals its amount has (currency_digits).')
    try:
        digits = int(currency_digits)
    except (TypeError, ValueError):
        raise HadirRefused('currency_digits_required', 'currency_digits must be a whole number.') from None
    if not 0 <= digits <= 6:
        raise HadirRefused('currency_digits_required', 'currency_digits must be between 0 and 6.')
    return digits


def _answer(invoice, payment, duplicate, digits):
    return {'payment_id': payment.id, 'payment_name': payment.name, 'invoice': invoice.name, 'invoice_id': invoice.id,
            'amount_minor': round(payment.amount * 10 ** digits), 'currency': invoice.currency_id.name, 'currency_digits': digits,
            'outstanding_minor': round(invoice.amount_residual * 10 ** digits), 'payment_state': invoice.payment_state,
            'duplicate': duplicate}


def record_payment(env, invoice_id, amount_minor, currency=None, journal_id=None, payment_date=None, external_ref=None,
                   allow_partial=True, reference=None, currency_digits=None):
    """One payment on one posted customer invoice, never more than is open. With `external_ref` (Hadir's own id for a
    transfer, HADIR-…): the same ref already on a payment of this invoice's company returns that payment (duplicate: true)
    and creates nothing; the invoice row is locked meanwhile so two retries cannot both book."""
    digits = digits_of(currency_digits)
    invoice = env['account.move'].browse(int(invoice_id)).exists()
    if not invoice or invoice.move_type != 'out_invoice' or invoice.state != 'posted':
        raise HadirRefused('not_found', 'No posted customer invoice with that id.')
    _can_read(invoice)
    if currency and currency != invoice.currency_id.name:
        raise HadirRefused('currency_mismatch', 'The payment must be in the invoice\'s currency.')
    env.cr.execute('SELECT id FROM account_move WHERE id = %s FOR UPDATE', (invoice.id,))
    # What is open is read again under the lock: a call that waited for another sees that one's payment.
    invoice.invalidate_recordset()
    Payment = env['account.payment'].sudo()
    memo = _payment_memo_field(Payment)
    if external_ref:
        external_ref = str(external_ref)[:64]
        found = Payment.search([(memo, '=', external_ref), ('company_id', '=', invoice.company_id.id)], order='id desc')
        live = found.filtered(lambda pay: pay.state in PAID_STATES and not pay._hadir_reversed())
        if live:
            return _answer(invoice, live[:1], True, digits)
        if found:
            # The merchant cancelled (or reset) our payment on purpose, or Hadir undid it (cancelled, or reversed when Odoo
            # would not cancel it): never booked again under the same reference (owner, 2027-01-02).
            raise HadirRefused('cancelled_before', 'The payment with this reference was cancelled in Odoo.')
    amount = int(amount_minor) / 10 ** digits
    half = 10 ** -digits / 2
    if amount <= 0 or amount > invoice.amount_residual + half:
        raise HadirRefused('invalid_amount', 'The amount must be above zero and at most the open amount.')
    if allow_partial is False and abs(amount - invoice.amount_residual) > half:
        raise HadirRefused('invalid_amount', 'This payment must close the invoice.')
    date = fields.Date.to_date(payment_date) if payment_date else fields.Date.context_today(invoice)
    _lock_check(invoice, date)
    journal = _default_journal(invoice, journal_id)
    vals = {'amount': amount, 'journal_id': journal.id, 'payment_date': date,
            'communication': external_ref or (str(reference)[:64] if reference else invoice.name)}
    wizard = env['account.payment.register'].sudo().with_company(invoice.company_id).with_context(
        active_model='account.move', active_ids=invoice.ids).create(vals)
    result = wizard.action_create_payments()
    payment = Payment.browse(result.get('res_id')) if isinstance(result, dict) and result.get('res_id') else \
        Payment.search([(memo, '=', vals['communication']), ('company_id', '=', invoice.company_id.id)], order='id desc', limit=1)
    invoice.invalidate_recordset(['amount_residual', 'payment_state'])
    return _answer(invoice, payment, False, digits)


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    def hadir_invoice_and_post(self):
        """{order_id: invoice_id}: invoice what is left to invoice on confirmed orders, then post it."""
        check_caller(self.env, 'order_mark_paid', 'invoice_on_order_confirm')
        _can_read(self)
        out = {}
        for order in self:
            if order.state != 'sale' or order.invoice_status != 'to invoice':
                raise HadirRefused('not_postable', f'Order {order.name} has nothing to invoice.')
            invoices = order.sudo().with_company(order.company_id)._create_invoices()
            invoices.action_post()
            order.message_post(body=_('Invoiced and posted by Hadir Chat.'), subtype_xmlid='mail.mt_note')
            out[order.id] = invoices[:1].id
        return out

    def hadir_update_address(self, vals):
        """M1, the twin of ERPNext's hadir_erpnext.api.update_order_address (right order_address_edit): a new delivery
        address for one confirmed order that nothing has been delivered from yet, in one transaction. vals: name,
        street, street2, city, zip. Answers {ok: true, address_id, address_name} or {error: cancelled | not_submitted |
        delivered}; nothing is written when it refuses."""
        check_caller(self.env, 'order_address_edit')
        self.ensure_one()
        _can_read(self)
        order = self.sudo()
        if order.state == 'cancel':
            return {'error': 'cancelled'}
        if order.state not in ('sale', 'done'):
            return {'error': 'not_submitted'}
        pickings = order.picking_ids.filtered(lambda p: p.picking_type_code == 'outgoing')
        if pickings.filtered(lambda p: p.state == 'done'):
            return {'error': 'delivered'}
        self.env.cr.execute('SELECT id FROM sale_order WHERE id = %s FOR UPDATE', (order.id,))
        vals = vals or {}
        customer = order.partner_id.commercial_partner_id
        address = self.env['res.partner'].sudo().with_company(order.company_id).create({
            'type': 'delivery', 'parent_id': customer.id,
            'name': (vals.get('name') or order.partner_id.name or '')[:128],
            **{key: (vals.get(key) or False) for key in ('street', 'street2', 'city', 'zip')},
        })
        order.write({'partner_shipping_id': address.id})
        pickings.filtered(lambda p: p.state not in ('done', 'cancel')).write({'partner_id': address.id})
        order.message_post(body=_('Delivery address changed by Hadir Chat.'), subtype_xmlid='mail.mt_note',
                           author_id=self.env.user.partner_id.id)
        return {'ok': True, 'address_id': address.id, 'address_name': address.display_name}


class AccountMove(models.Model):
    _inherit = 'account.move'

    def hadir_post(self):
        """Post customer invoices / credit notes that Hadir's automation user created; nothing else."""
        check_caller(self.env, 'order_mark_paid', 'payment_record', 'invoice_on_order_confirm')
        bot = int(self.env['hadir.pairing'].sudo()._param('bot_user_id') or 0)
        _can_read(self)
        for move in self:
            if move.state != 'draft' or move.move_type not in ('out_invoice', 'out_refund') or move.create_uid.id != bot:
                raise HadirRefused('not_postable', f'{move.display_name} is not a draft Hadir made.')
        self.sudo().action_post()
        return {m.id: m.state for m in self}

    def hadir_register_payment(self, amount_minor, currency_digits=None, journal_id=None, date=None, memo=None,
                               allow_partial=True, bank_reference=None):
        """{invoice_id: answer}: one payment on each posted customer invoice; `memo` must start HADIR-. allow_partial
        False: refused unless it closes the invoice, checked under the invoice's lock. bank_reference (the bank's own
        reference of a transfer) is kept as a note on the payment; the memo stays Hadir's."""
        check_caller(self.env, 'order_mark_paid', 'payment_record', 'bank_payments')
        if not (memo or '').startswith(HADIR_PREFIX):
            raise HadirRefused('memo_not_hadir', 'The memo must start with HADIR-.')
        out = {}
        for i, move in enumerate(self):
            answer = record_payment(self.env, move.id, amount_minor, currency_digits=currency_digits, journal_id=journal_id,
                                    payment_date=date,
                                    external_ref=memo if len(self) == 1 else f'{memo}-{i + 1}', allow_partial=allow_partial)
            if bank_reference and not answer.get('duplicate'):
                payment = self.env['account.payment'].sudo().browse(answer['payment_id'])
                payment.message_post(body=_('Bank reference: %s', str(bank_reference)[:64]), subtype_xmlid='mail.mt_note',
                                     author_id=self.env.user.partner_id.id)
            out[move.id] = answer
        return out


def _reversals(move):
    """The entries that reverse the move (reversal_move_id on Odoo 16/17, reversal_move_ids from 18)."""
    if not move:
        return move
    name = 'reversal_move_ids' if 'reversal_move_ids' in move._fields else 'reversal_move_id'
    return move[name]


class AccountPayment(models.Model):
    _inherit = 'account.payment'

    def hadir_cancel(self):
        """Undo Hadir's own payments (memo/ref HADIR-…) only; the merchant undoes any other in Odoo. Each one is cancelled
        in place, or, when Odoo refuses that (an entry that is not the last of its sequence, a locked or hashed journal),
        reversed: a reverse entry on today's date, reconciled, so the invoice is open again (owner, 2027-01-02).
        {payment_id: "cancelled" | "reversed"}; asking again for one already undone changes nothing."""
        check_caller(self.env, 'payment_cancel_own')
        _can_read(self)
        memo = _payment_memo_field(self)
        for payment in self:
            if not (payment[memo] or '').startswith(HADIR_PREFIX):
                raise HadirRefused('not_own_payment', f'{payment.name} was not made by Hadir.')
        author = self.env.user.partner_id.id
        out = {}
        for payment in self.sudo():
            if payment._hadir_reversed():
                out[payment.id] = 'reversed'
                continue
            if payment.state in ('cancel', 'canceled'):
                out[payment.id] = 'cancelled'
                continue
            try:
                with self.env.cr.savepoint():
                    payment._hadir_cancel_in_place()
                out[payment.id], note = 'cancelled', _('Cancelled by Hadir Chat.')
            except (UserError, ValidationError):
                payment._hadir_reverse()
                out[payment.id], note = 'reversed', _('Reversed by Hadir Chat (Odoo does not let this payment be cancelled).')
            # The automation user may read payments, not write them: the note is posted as superuser in its name.
            payment.message_post(body=note, subtype_xmlid='mail.mt_note', author_id=author)
        return out

    def _hadir_cancel_in_place(self):
        # Straight from posted, as Odoo's own «Cancel» does: unreconciled, then cancelled, keeping its number. Reset to
        # draft first, Odoo 18+ DELETES the entry on cancel, which it refuses for a non-accountant (our bot) unless the
        # entry is the last of its sequence (S4, 2027-01-01).
        self.action_cancel()

    def _hadir_reversed(self):
        return bool(_reversals(self.move_id).filtered(lambda m: m.state == 'posted'))

    def _hadir_reverse(self):
        move = self.move_id
        if not move or move.state != 'posted':
            raise HadirRefused('not_postable', f'{self.name} cannot be reversed.')
        date = fields.Date.context_today(self)
        _lock_check(move, date)
        move._reverse_moves([{'ref': _('Reversal of: %s', move.name), 'date': date}], cancel=True)
        # A reversed payment is undone for Hadir as a cancelled one is (owner, 2027-01-02).
        self.env['hadir.pairing']._hint('account.payment', 'cancelled', self._hadir_customer())
