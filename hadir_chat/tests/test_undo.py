# Part of Hadir Chat. See LICENSE file for full copyright and licensing details.
"""Undoing a payment Hadir recorded (S4, 2027-01-01): ANY Hadir payment, not only the newest, undone by the module's
own bot (a non-accountant user), with the invoice open again. Made-up data only."""
from odoo.tests.common import TransactionCase, tagged

from ..models.hadir_money import HadirRefused, _reversals, record_payment
from ..params import icp_set


@tagged('post_install', '-at_install')
class TestUndoAnyPayment(TransactionCase):

    def setUp(self):
        super().setUp()
        groups = 'group_ids' if 'group_ids' in self.env['res.users']._fields else 'groups_id'
        # Like the module's automation user: invoicing rights, never «Accounting Manager».
        self.bot = self.env['res.users'].create({
            'name': 'Hadir Undo Bot (made up)', 'login': 'hadir-undo-bot-test',
            groups: [(6, 0, [self.env.ref('base.group_user').id, self.env.ref('account.group_account_invoice').id])]})
        params = self.env['ir.config_parameter'].sudo()
        icp_set(params, 'hadir_chat.bot_user_id', str(self.bot.id))
        icp_set(params, 'hadir_chat.rights', 'payment_record,payment_cancel_own')
        self.partner = self.env['res.partner'].create({'name': 'Undo Customer (made up)'})
        self.product = self.env['product.product'].create({'name': 'Undo Product (made up)', 'list_price': 100})

    def _invoice(self):
        invoice = self.env['account.move'].create({
            'move_type': 'out_invoice', 'partner_id': self.partner.id,
            'invoice_line_ids': [(0, 0, {'product_id': self.product.id, 'quantity': 1, 'price_unit': 100, 'tax_ids': [(6, 0, [])]})]})
        invoice.action_post()
        return invoice

    def test_an_older_hadir_payment_is_undone_on_its_own(self):
        first, second = self._invoice(), self._invoice()
        older = record_payment(self.env, first.id, 10000, currency_digits=2, external_ref='HADIR-UNDO-1')
        record_payment(self.env, second.id, 10000, currency_digits=2, external_ref='HADIR-UNDO-2')
        payment = self.env['account.payment'].browse(int(older['payment_id']))
        answer = payment.with_user(self.bot).hadir_cancel()
        self.assertEqual(answer, {payment.id: 'cancelled'})
        self.assertIn(payment.state, ('cancel', 'canceled'))
        if payment.move_id:
            self.assertEqual(payment.move_id.state, 'cancel', 'cancelled, never deleted (no gap in the sequence)')
        first.invalidate_recordset()
        self.assertAlmostEqual(first.amount_residual, 100.0, 2)
        second.invalidate_recordset()
        self.assertAlmostEqual(second.amount_residual, 0.0, 2)

    def test_a_payment_odoo_will_not_cancel_is_reversed_once(self):
        from unittest.mock import patch
        from odoo.exceptions import UserError
        invoice = self._invoice()
        answer = record_payment(self.env, invoice.id, 10000, currency_digits=2, external_ref='HADIR-UNDO-REV')
        payment = self.env['account.payment'].browse(int(answer['payment_id']))
        refuse = patch.object(type(payment), '_hadir_cancel_in_place',
                              lambda _self: (_ for _ in ()).throw(UserError('Odoo refuses to cancel this entry.')))
        with refuse:
            self.assertEqual(payment.with_user(self.bot).hadir_cancel(), {payment.id: 'reversed'})
            self.assertEqual(payment.with_user(self.bot).hadir_cancel(), {payment.id: 'reversed'}, 'asked again: nothing more')
        reversals = _reversals(payment.move_id).filtered(lambda m: m.state == 'posted')
        self.assertEqual(len(reversals), 1)
        invoice.invalidate_recordset()
        self.assertAlmostEqual(invoice.amount_residual, 100.0, 2)

    def test_a_reversed_payment_counts_as_undone(self):
        """Owner, 2027-01-02: a payment Odoo refused to cancel and Hadir reversed is undone: recording it again under the
        same reference answers cancelled_before, and it is no longer a live customer document."""
        from unittest.mock import patch
        from odoo.exceptions import UserError
        invoice = self._invoice()
        answer = record_payment(self.env, invoice.id, 10000, currency_digits=2, external_ref='HADIR-UNDO-AGAIN')
        payment = self.env['account.payment'].browse(int(answer['payment_id']))
        hints = []
        refuse = patch.object(type(payment), '_hadir_cancel_in_place',
                              lambda _self: (_ for _ in ()).throw(UserError('Odoo refuses to cancel this entry.')))
        hint = patch.object(type(self.env['hadir.pairing']), '_hint', lambda _self, model, what, records: hints.append((model, what, records.ids)))
        with refuse, hint:
            self.assertEqual(payment.with_user(self.bot).hadir_cancel(), {payment.id: 'reversed'})
        self.assertIn(('account.payment', 'cancelled', [payment.id]), hints)
        with self.assertRaises(HadirRefused) as refused:
            record_payment(self.env, invoice.id, 10000, currency_digits=2, external_ref='HADIR-UNDO-AGAIN')
        self.assertEqual(refused.exception.code, 'cancelled_before')
        self.assertFalse(self.env['hadir.pairing']._customer_document(payment))

