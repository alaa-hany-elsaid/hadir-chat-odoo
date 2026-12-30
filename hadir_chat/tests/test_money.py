# -*- coding: utf-8 -*-
"""Money writes (models/hadir_money.py, module freeze 2026-12-30): who may call them, the right that must be listed,
the HADIR- memo, the open amount, the duplicate external reference, and cancelling only Hadir's own payments."""
from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, tagged

from ..models.hadir_money import HadirRefused


@tagged('post_install', '-at_install')
class TestMoney(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.pairing = cls.env['hadir.pairing'].sudo()
        cls.bot = cls.pairing._bot_user()
        cls.partner = cls.env['res.partner'].create({'name': 'Test Customer (made up)'})
        product = cls.env['product.product'].create({'name': 'Test product', 'list_price': 100.0})
        cls.invoice = cls.env['account.move'].create({
            'move_type': 'out_invoice', 'partner_id': cls.partner.id,
            'invoice_line_ids': [(0, 0, {'product_id': product.id, 'quantity': 1, 'price_unit': 100.0, 'tax_ids': [(6, 0, [])]})],
        })
        cls.invoice.action_post()
        if not cls.env['account.journal'].search([('type', '=', 'bank'), ('company_id', '=', cls.invoice.company_id.id)], limit=1):
            cls.env['account.journal'].create({'name': 'Test bank', 'type': 'bank', 'code': 'TBNK', 'company_id': cls.invoice.company_id.id})

    def _as_bot(self, record):
        return record.with_user(self.bot)

    def test_refused_without_the_right_and_for_other_users(self):
        self.pairing._apply_automation_rights([])
        with self.assertRaises(HadirRefused) as caught:
            self._as_bot(self.invoice).hadir_register_payment(1000, memo='HADIR-T-1')
        self.assertEqual(caught.exception.code, 'right_missing')
        self.pairing._apply_automation_rights(['payment_record'])
        with self.assertRaises(AccessError):
            self.invoice.with_user(self.env.ref('base.user_admin')).hadir_register_payment(1000, memo='HADIR-T-1')

    def test_memo_amount_and_duplicate(self):
        self.pairing._apply_automation_rights(['payment_record'])
        invoice = self._as_bot(self.invoice)
        with self.assertRaises(HadirRefused) as caught:
            invoice.hadir_register_payment(1000, memo='BANK-1')
        self.assertEqual(caught.exception.code, 'memo_not_hadir')
        with self.assertRaises(HadirRefused) as caught:
            invoice.hadir_register_payment(10 ** 9, memo='HADIR-T-2')
        self.assertEqual(caught.exception.code, 'invalid_amount')
        first = invoice.hadir_register_payment(4000, memo='HADIR-T-3')[self.invoice.id]
        again = invoice.hadir_register_payment(4000, memo='HADIR-T-3')[self.invoice.id]
        self.assertFalse(first['duplicate'])
        self.assertTrue(again['duplicate'])
        self.assertEqual(again['payment_id'], first['payment_id'], 'a retried transfer books nothing new')
        self.assertEqual(first['outstanding_minor'], 6000)

    def test_cancel_only_own_payments(self):
        self.pairing._apply_automation_rights(['payment_record', 'payment_cancel_own'])
        answer = self._as_bot(self.invoice).hadir_register_payment(1000, memo='HADIR-T-4')[self.invoice.id]
        own = self.env['account.payment'].browse(answer['payment_id'])
        self.assertEqual(self._as_bot(own).hadir_cancel(), {own.id: 'cancelled'})
        self.assertEqual(self.invoice.amount_residual, 100.0)
        other = self.env['account.payment'].create({'payment_type': 'inbound', 'partner_type': 'customer',
                                                    'partner_id': self.partner.id, 'amount': 5.0})
        with self.assertRaises(HadirRefused) as caught:
            self._as_bot(other).hadir_cancel()
        self.assertEqual(caught.exception.code, 'not_own_payment')

    def test_never_billing(self):
        billing = self.env.ref('account.group_account_invoice')
        self.bot.sudo().write({'group_ids' if 'group_ids' in self.bot._fields else 'groups_id': [(4, billing.id)]})
        self.pairing._apply_automation_rights(['payment_links', 'invoice_on_order_confirm', 'erp_write', 'order_mark_paid'])
        self.assertFalse(self.bot.has_group('account.group_account_invoice'), 'an older Billing grant is taken back')
        self.assertTrue(self.bot.has_group('hadir_chat.group_hadir_right_order_mark_paid'))

    def test_allow_partial_and_bank_reference(self):
        self.pairing._apply_automation_rights(['bank_payments'])
        invoice = self._as_bot(self.invoice)
        with self.assertRaises(HadirRefused) as caught:
            invoice.hadir_register_payment(3000, memo='HADIR-BANK-T-5', allow_partial=False)
        self.assertEqual(caught.exception.code, 'invalid_amount')
        answer = invoice.hadir_register_payment(10000, memo='HADIR-BANK-T-6', allow_partial=False, bank_reference='FT123')[self.invoice.id]
        self.assertEqual(answer['outstanding_minor'], 0)
        payment = self.env['account.payment'].browse(answer['payment_id'])
        self.assertTrue(any('FT123' in (m.body or '') for m in payment.message_ids))

    def test_cancelled_before(self):
        self.pairing._apply_automation_rights(['payment_record'])
        answer = self._as_bot(self.invoice).hadir_register_payment(1000, memo='HADIR-T-7')[self.invoice.id]
        payment = self.env['account.payment'].browse(answer['payment_id'])
        payment.action_draft()
        payment.action_cancel()
        with self.assertRaises(HadirRefused) as caught:
            self._as_bot(self.invoice).hadir_register_payment(1000, memo='HADIR-T-7')
        self.assertEqual(caught.exception.code, 'cancelled_before')
        self.assertEqual(self.env['account.payment'].search_count([('memo' if 'memo' in payment._fields else 'ref', '=', 'HADIR-T-7')]), 1)

    def test_locked_dates_are_refused_and_sale_lock_is_not(self):
        import datetime
        self.pairing._apply_automation_rights(['payment_record'])
        company = self.invoice.company_id
        day = self.invoice.invoice_date + datetime.timedelta(days=1)
        for name in ('fiscalyear_lock_date', 'hard_lock_date'):
            if name not in company._fields:
                continue
            self.env.cr.execute(f'UPDATE res_company SET {name} = %s WHERE id = %s', (day, company.id))
            company.invalidate_recordset()
            with self.assertRaises(HadirRefused) as caught:
                self._as_bot(self.invoice).hadir_register_payment(1000, date=day.isoformat(), memo=f'HADIR-T-L-{name}')
            self.assertEqual(caught.exception.code, 'period_closed')
            self.env.cr.execute(f'UPDATE res_company SET {name} = NULL WHERE id = %s', (company.id,))
            company.invalidate_recordset()
        if 'sale_lock_date' in company._fields:
            self.env.cr.execute('UPDATE res_company SET sale_lock_date = %s WHERE id = %s', (day, company.id))
            company.invalidate_recordset()
            answer = self._as_bot(self.invoice).hadir_register_payment(1000, date=day.isoformat(), memo='HADIR-T-L-sale')
            self.assertFalse(answer[self.invoice.id]['duplicate'])

    def test_update_address(self):
        product = self.env['product.product'].create({'name': 'Address test product', 'type': 'consu', 'list_price': 5.0})
        order = self.env['sale.order'].create({'partner_id': self.partner.id, 'order_line': [(0, 0, {'product_id': product.id, 'product_uom_qty': 1})]})
        vals = {'name': 'Home', 'street': 'Street 1', 'city': 'Riyadh', 'zip': '12345'}
        self.pairing._apply_automation_rights([])
        with self.assertRaises(HadirRefused):
            order.with_user(self.bot).hadir_update_address(vals)
        self.pairing._apply_automation_rights(['order_address_edit'])
        self.assertEqual(order.with_user(self.bot).hadir_update_address(vals), {'error': 'not_submitted'})
        order.action_confirm()
        answer = order.with_user(self.bot).hadir_update_address(vals)
        self.assertTrue(answer['ok'])
        self.assertEqual(order.partner_shipping_id.id, answer['address_id'])
        self.assertEqual(order.partner_shipping_id.parent_id, self.partner)
        open_pickings = order.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel'))
        self.assertTrue(all(p.partner_id.id == answer['address_id'] for p in open_pickings))
        order._action_cancel()
        self.assertEqual(order.with_user(self.bot).hadir_update_address(vals), {'error': 'cancelled'})
