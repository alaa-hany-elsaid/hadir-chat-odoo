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

    def setUp(self):
        super().setUp()
        # Never a call to Hadir from a test: the refresh-once of the rights is off unless a test turns it on.
        self._real_refresh = type(self.env['hadir.pairing'])._refresh_rights_once
        self.patch(type(self.env['hadir.pairing']), '_refresh_rights_once', lambda self: False)

    def _as_bot(self, record):
        return record.with_user(self.bot)

    def test_refused_without_the_right_and_for_other_users(self):
        self.pairing._apply_automation_rights([])
        with self.assertRaises(HadirRefused) as caught:
            self._as_bot(self.invoice).hadir_register_payment(1000, currency_digits=2, memo='HADIR-T-1')
        self.assertEqual(caught.exception.code, 'right_missing')
        self.pairing._apply_automation_rights(['payment_record'])
        with self.assertRaises(AccessError):
            self.invoice.with_user(self.env.ref('base.user_admin')).hadir_register_payment(1000, currency_digits=2, memo='HADIR-T-1')

    def test_memo_amount_and_duplicate(self):
        self.pairing._apply_automation_rights(['payment_record'])
        invoice = self._as_bot(self.invoice)
        with self.assertRaises(HadirRefused) as caught:
            invoice.hadir_register_payment(1000, currency_digits=2, memo='BANK-1')
        self.assertEqual(caught.exception.code, 'memo_not_hadir')
        with self.assertRaises(HadirRefused) as caught:
            invoice.hadir_register_payment(10 ** 9, currency_digits=2, memo='HADIR-T-2')
        self.assertEqual(caught.exception.code, 'invalid_amount')
        first = invoice.hadir_register_payment(4000, currency_digits=2, memo='HADIR-T-3')[self.invoice.id]
        again = invoice.hadir_register_payment(4000, currency_digits=2, memo='HADIR-T-3')[self.invoice.id]
        self.assertFalse(first['duplicate'])
        self.assertTrue(again['duplicate'])
        self.assertEqual(again['payment_id'], first['payment_id'], 'a retried transfer books nothing new')
        self.assertEqual(first['outstanding_minor'], 6000)

    def test_cancel_only_own_payments(self):
        self.pairing._apply_automation_rights(['payment_record', 'payment_cancel_own'])
        answer = self._as_bot(self.invoice).hadir_register_payment(1000, currency_digits=2, memo='HADIR-T-4')[self.invoice.id]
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
            invoice.hadir_register_payment(3000, currency_digits=2, memo='HADIR-BANK-T-5', allow_partial=False)
        self.assertEqual(caught.exception.code, 'invalid_amount')
        answer = invoice.hadir_register_payment(10000, currency_digits=2, memo='HADIR-BANK-T-6', allow_partial=False, bank_reference='FT123')[self.invoice.id]
        self.assertEqual(answer['outstanding_minor'], 0)
        payment = self.env['account.payment'].browse(answer['payment_id'])
        self.assertTrue(any('FT123' in (m.body or '') for m in payment.message_ids))

    def test_cancelled_before(self):
        self.pairing._apply_automation_rights(['payment_record'])
        answer = self._as_bot(self.invoice).hadir_register_payment(1000, currency_digits=2, memo='HADIR-T-7')[self.invoice.id]
        payment = self.env['account.payment'].browse(answer['payment_id'])
        payment.action_draft()
        payment.action_cancel()
        with self.assertRaises(HadirRefused) as caught:
            self._as_bot(self.invoice).hadir_register_payment(1000, currency_digits=2, memo='HADIR-T-7')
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
                self._as_bot(self.invoice).hadir_register_payment(1000, currency_digits=2, date=day.isoformat(), memo=f'HADIR-T-L-{name}')
            self.assertEqual(caught.exception.code, 'period_closed')
            self.env.cr.execute(f'UPDATE res_company SET {name} = NULL WHERE id = %s', (company.id,))
            company.invalidate_recordset()
        if 'sale_lock_date' in company._fields:
            self.env.cr.execute('UPDATE res_company SET sale_lock_date = %s WHERE id = %s', (day, company.id))
            company.invalidate_recordset()
            answer = self._as_bot(self.invoice).hadir_register_payment(1000, currency_digits=2, date=day.isoformat(), memo='HADIR-T-L-sale')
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

    def test_the_decimals_come_from_hadir_and_are_required(self):
        """Owner, 2026-12-31: amount = amount_minor / 10**currency_digits, never this database's own decimals; without
        currency_digits the payment is refused before anything is read."""
        self.pairing._apply_automation_rights(['payment_record'])
        with self.assertRaises(HadirRefused) as e:
            self._as_bot(self.invoice).hadir_register_payment(1000, memo='HADIR-T-D-1')
        self.assertEqual(e.exception.code, 'currency_digits_required')
        # 1000 with 3 decimals is 1.000, not 10.00: the answer says which decimals it used.
        answer = self._as_bot(self.invoice).hadir_register_payment(1000, currency_digits=3, memo='HADIR-T-D-2')[self.invoice.id]
        payment = self.env['account.payment'].browse(answer['payment_id'])
        self.assertAlmostEqual(payment.amount, 1.0)
        self.assertEqual(answer['currency_digits'], 3)
        self.assertEqual(answer['amount_minor'], 1000)

    def test_a_product_image_for_hadir_only(self):
        import base64
        tmpl = self.env['product.template'].create({'name': 'Test image product', 'sale_ok': True, 'image_1920': False})
        self.assertEqual(self.env['product.template'].with_user(self.bot).hadir_product_image(tmpl.id), {'error': 'no_image'})
        tmpl.sale_ok = False
        self.assertEqual(self.env['product.template'].with_user(self.bot).hadir_product_image(tmpl.id), {'error': 'not_for_sale'})
        self.assertEqual(self.env['product.template'].with_user(self.bot).hadir_product_image(10 ** 9), {'error': 'not_found'})
        with self.assertRaises(AccessError):
            self.env['product.template'].with_user(self.env.ref('base.user_admin')).hadir_product_image(tmpl.id)
        import io

        from PIL import Image
        buf = io.BytesIO()
        Image.new('RGB', (800, 800), (120, 40, 160)).save(buf, format='PNG')
        try:  # Odoo 20 takes a BinaryValue, 16-19 base64
            from odoo.tools.binary import BinaryBytes
            image = BinaryBytes(buf.getvalue())
        except ImportError:
            image = base64.b64encode(buf.getvalue())
        tmpl.write({'sale_ok': True, 'image_1920': image})
        answer = self.env['product.template'].with_user(self.bot).hadir_product_image(tmpl.id, size=512)
        self.assertIn(answer['mimetype'], ('image/png', 'image/jpeg', 'image/webp'))
        self.assertTrue(answer['data'] and answer['write_date'])
        self.assertEqual(set(answer), {'mimetype', 'data', 'write_date'})

    def test_stock_for_hadir_without_stock_moves(self):
        """qty_available needs stock moves, which the read-only user never gets: hadir_stock reads it for Hadir."""
        Tmpl = self.env['product.template']
        field = 'is_storable' if 'is_storable' in Tmpl._fields else 'detailed_type' if 'detailed_type' in Tmpl._fields else 'type'
        counted = Tmpl.create({'name': 'Counted test product', 'sale_ok': True, field: True if field == 'is_storable' else 'product'})
        service = Tmpl.create({'name': 'Service test product', 'sale_ok': True, 'type': 'service'})
        answer = Tmpl.with_user(self.bot).hadir_stock([counted.id, service.id, 10 ** 9])
        self.assertEqual(answer[str(counted.id)], 0.0)
        self.assertIsNone(answer[str(service.id)])
        self.assertNotIn(str(10 ** 9), answer)
        with self.assertRaises(AccessError):
            Tmpl.with_user(self.env.ref('base.user_admin')).hadir_stock([counted.id])

    def test_unpublished_products_for_hadir(self):
        Tmpl = self.env['product.template']
        vals = {'name': 'Unpublished test product', 'sale_ok': True, 'list_price': 77.0}
        if 'is_published' in Tmpl._fields:
            vals['is_published'] = False
        tmpl = Tmpl.create(vals)
        rows = Tmpl.with_user(self.bot).hadir_unpublished(query='Unpublished test product')
        self.assertEqual([r['id'] for r in rows], [tmpl.id])
        self.assertEqual(rows[0]['list_price'], 77.0)
        self.assertEqual(set(rows[0]), {'id', 'name', 'list_price', 'currency', 'default_code', 'quantity'})
        with self.assertRaises(AccessError):
            Tmpl.with_user(self.env.ref('base.user_admin')).hadir_unpublished()


    def test_another_companys_products_are_never_offered(self):
        """The superuser reads stay within the companies the technical user belongs to (Session 4, 2026-12-31)."""
        other = self.env['res.company'].create({'name': 'Other test company (made up)'})
        Tmpl = self.env['product.template']
        vals = {'name': 'Other company test product', 'sale_ok': True, 'list_price': 9.0, 'company_id': other.id}
        if 'is_published' in Tmpl._fields:
            vals['is_published'] = False
        tmpl = Tmpl.create(vals)
        self.assertNotIn(other, self.bot.company_ids)
        self.assertEqual(Tmpl.with_user(self.bot).hadir_unpublished(query='Other company test product'), [])
        self.assertNotIn(str(tmpl.id), Tmpl.with_user(self.bot).hadir_stock([tmpl.id]))
        self.assertEqual(Tmpl.with_user(self.bot).hadir_product_image(tmpl.id), {'error': 'not_found'})

    def test_imported_ids_keep_the_merchants_products(self):
        """A CSV import with ids like «oldshop.product_12» stores «oldshop» as a module name: still the merchant's product."""
        Tmpl = self.env['product.template']
        vals = {'name': 'Imported test product', 'sale_ok': True, 'list_price': 12.0}
        if 'is_published' in Tmpl._fields:
            vals['is_published'] = False
        tmpl = Tmpl.create(vals)
        self.env['ir.model.data'].create({'module': 'oldshop', 'name': 'product_12', 'model': 'product.template', 'res_id': tmpl.id})
        self.assertEqual([r['id'] for r in Tmpl.with_user(self.bot).hadir_unpublished(query='Imported test product')], [tmpl.id])


    def test_a_staff_payment_needs_billing_rights(self):
        """Owner, 2026-12-31: reading an invoice is not enough to mark it paid through Hadir's staff tool."""
        from ..controllers import main as m
        group_ids = 'group_ids' if 'group_ids' in self.env['res.users']._fields else 'groups_id'
        Users = self.env['res.users'].with_context(no_reset_password=True)
        reader = Users.create({'name': 'Invoice reader (test)', 'login': 'reader@users.noreply.test',
                               group_ids: [(6, 0, [self.env.ref('base.group_user').id, self.env.ref('account.group_account_readonly').id])]})
        biller = Users.create({'name': 'Biller (test)', 'login': 'biller@users.noreply.test',
                               group_ids: [(6, 0, [self.env.ref('base.group_user').id, self.env.ref('account.group_account_invoice').id])]})
        args = {'invoice_id': self.invoice.id, 'amount_minor': 1000, 'currency': self.invoice.currency_id.name,
                'currency_digits': self.invoice.currency_id.decimal_places, 'idempotency_key': 'k-1'}
        with self.assertRaises(m.ToolRefused) as e:
            m._record_payment(self.env(user=reader.id), dict(args))
        self.assertEqual(e.exception.code, 'not_allowed')
        self.assertIn('Invoicing', str(e.exception))
        answer = m._record_payment(self.env(user=biller.id), dict(args))
        self.assertFalse(answer['duplicate'])

    def test_an_idempotency_key_is_reserved_before_the_tool_runs(self):
        from ..controllers import main as m
        key = 'hadir_chat.tool.test-reserve'
        self.assertIsNone(m._reserve(self.env, key, self.env.uid))
        # The same key again while the first is still running: in progress, never a second run.
        self.assertEqual(m._reserve(self.env, key, self.env.uid), '{"error": "in_progress"}')
        self.env.cr.execute("UPDATE ir_config_parameter SET value = %s WHERE key = %s", ('{"payment_id": 1}', key))
        self.assertEqual(m._reserve(self.env, key, self.env.uid), '{"payment_id": 1}')

    def test_a_right_not_listed_yet_is_fetched_once(self):
        """Right after pairing: the first refused call fetches the rights once and goes through (owner, 2026-12-31)."""
        Pairing = type(self.env['hadir.pairing'])
        self.pairing._apply_automation_rights([])
        self.pairing._set('rights_refreshed_at', '0')
        calls = []

        def heartbeat(this, members=True):
            calls.append(members)
            this._apply_automation_rights(['payment_record'])
        self.patch(Pairing, '_cron_heartbeat', heartbeat)
        self.patch(Pairing, '_refresh_rights_once', self._real_refresh)
        answer = self._as_bot(self.invoice).hadir_register_payment(1000, currency_digits=2, memo='HADIR-T-R-1')[self.invoice.id]
        self.assertFalse(answer['duplicate'])
        self.assertEqual(calls, [False])
