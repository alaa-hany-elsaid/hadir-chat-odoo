# Part of Hadir Chat. See LICENSE file for full copyright and licensing details.
"""«مساعد حاضر» writing through Hadir's own user (contract v4.1, owner 2027-01-02): a payment needs Hadir's «write» right
(the bot never gets Billing); a follow-up goes to the employee's own Odoo user; every change says who did it.
Made-up data only."""
from odoo.tests.common import TransactionCase, tagged

from ..controllers import main as m
from ..params import icp_set

NOTE = 'Done from Hadir by Sara (made up)'


@tagged('post_install', '-at_install')
class TestStaffWrites(TransactionCase):

    def setUp(self):
        super().setUp()
        self.pairing = self.env['hadir.pairing'].sudo()
        self.bot = self.pairing._bot_user()
        self.params = self.env['ir.config_parameter'].sudo()
        self.partner = self.env['res.partner'].create({'name': 'Staff Write Customer (made up)'})
        product = self.env['product.product'].create({'name': 'Staff Write Product (made up)', 'list_price': 100.0})
        self.product = product
        self.invoice = self.env['account.move'].create({
            'move_type': 'out_invoice', 'partner_id': self.partner.id,
            'invoice_line_ids': [(0, 0, {'product_id': product.id, 'quantity': 1, 'price_unit': 100.0, 'tax_ids': [(6, 0, [])]})]})
        self.invoice.action_post()
        groups = 'group_ids' if 'group_ids' in self.env['res.users']._fields else 'groups_id'
        self.employee = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Sara (made up)', 'login': 'sara-staff-write@users.noreply.test',
            groups: [(6, 0, [self.env.ref('base.group_user').id])]})

    def _rights(self, *rights):
        icp_set(self.params, 'hadir_chat.rights', ','.join(rights))

    def test_hadirs_own_user_records_a_payment_with_the_write_right_only(self):
        args = {'invoice_id': self.invoice.id, 'amount_minor': 1000, 'currency': self.invoice.currency_id.name,
                'currency_digits': self.invoice.currency_id.decimal_places, 'idempotency_key': 'sw-1', 'note': NOTE}
        self._rights('payment_record')
        with self.assertRaises(m.ToolRefused) as refused:
            m._record_payment(self.env(user=self.bot.id), dict(args))
        self.assertEqual(refused.exception.code, 'right_missing')
        self._rights('payment_record', 'erp_write')
        answer = m._record_payment(self.env(user=self.bot.id), dict(args))
        self.assertFalse(answer['duplicate'])
        self.assertIn(NOTE, ' '.join(self.invoice.message_ids.mapped('body')))
        # The «حاضر AI» user only reads: refused even with writing on.
        ai = self.pairing._ai_user()
        with self.assertRaises(m.ToolRefused) as refused:
            m._record_payment(self.env(user=ai.id), dict(args, idempotency_key='sw-ai'))
        self.assertEqual(refused.exception.code, 'not_allowed')
        # A normal employee still needs Billing.
        with self.assertRaises(m.ToolRefused) as refused:
            m._record_payment(self.env(user=self.employee.id), dict(args, idempotency_key='sw-emp'))
        self.assertEqual(refused.exception.code, 'not_allowed')
        self.assertIn('Invoicing', str(refused.exception))

    def test_a_follow_up_goes_to_the_employees_own_odoo_user(self):
        args = {'res_model': 'res.partner', 'res_id': self.partner.id, 'summary': 'Call back', 'date_deadline': '2027-02-01',
                'note': NOTE}
        with self.assertRaises(m.ToolRefused) as refused:
            m._schedule(self.env(user=self.bot.id), dict(args))
        self.assertEqual(refused.exception.code, 'no_linked_user')
        with self.assertRaises(m.ToolRefused):
            m._schedule(self.env(user=self.bot.id), dict(args, staff_user_id=self.bot.id))
        done = m._schedule(self.env(user=self.bot.id), dict(args, staff_user_id=self.employee.id))
        activity = self.env['mail.activity'].browse(done['id'])
        self.assertEqual(activity.user_id, self.employee)
        self.assertIn(NOTE, ' '.join(self.partner.message_ids.mapped('body')))

    def test_every_write_tool_says_who_did_it(self):
        writes = [name for name, (_fn, kind, _desc, schema) in m.TOOLS.items() if kind == 'write']
        self.assertTrue(writes)
        for name in writes:
            self.assertIn('note', m.TOOLS[name][3]['properties'], name)
        self.assertIn('staff_user_id', m.TOOLS['odoo.schedule_activity'][3]['properties'])
        quotation = m._create_quotation(self.env, {'partner_id': self.partner.id, 'note': NOTE,
                                                   'lines': [{'product_id': self.product.id, 'qty': 1}]})
        order = self.env['sale.order'].browse(quotation['id'])
        self.assertIn(NOTE, ' '.join(order.message_ids.mapped('body')))
        m._confirm(self.env, {'order_id': order.id, 'note': NOTE + ' (confirm)'})
        self.assertIn(NOTE + ' (confirm)', ' '.join(order.message_ids.mapped('body')))

    def test_customer_search_returns_customers_only(self):
        tag = 'Rank Probe (made up)'
        customer = self.env['res.partner'].create({'name': tag + ' customer', 'customer_rank': 1})
        person = self.env['res.partner'].create({'name': tag + ' person', 'parent_id': customer.id})
        supplier = self.env['res.partner'].create({'name': tag + ' supplier', 'supplier_rank': 1})
        staff = self.employee.partner_id
        staff.write({'name': tag + ' staff', 'customer_rank': 1})
        names = {row['name'] for row in m._partners(self.env, {'query': tag})}
        self.assertEqual(names, {customer.name, person.name})
        self.assertEqual(m._partner_summary(self.env, {'partner_id': supplier.id}), {'error': 'not_found'})
        self.assertEqual(m._partner_summary(self.env, {'partner_id': staff.id}), {'error': 'not_found'})
        self.assertEqual(m._partner_summary(self.env, {'partner_id': customer.id})['id'], customer.id)

    def test_a_summary_names_the_customer_so_hadir_can_hide_a_secret_one(self):
        secret = self.env['res.partner'].create({'name': 'Secret Probe (made up)', 'customer_rank': 1,
                                                 'phone': '+966500000999', 'email': 'secret-probe@example.com'})
        answer = m._partner_summary(self.env, {'partner_id': secret.id})
        self.assertEqual((answer['phone'], answer['email']), ('+966500000999', 'secret-probe@example.com'))
        found = m._partners(self.env, {'query': 'Secret Probe'})
        self.assertTrue(found and all('phone' in row and 'email' in row for row in found))

