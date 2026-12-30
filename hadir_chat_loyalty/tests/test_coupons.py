# -*- coding: utf-8 -*-
from unittest.mock import patch

from odoo.tests.common import TransactionCase, tagged

from odoo.addons.hadir_chat.models.hadir_money import HadirRefused


@tagged('post_install', '-at_install')
class TestCoupons(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.pairing = cls.env['hadir.pairing'].sudo()
        cls.bot = cls.pairing._bot_user()
        cls.Program = cls.env['loyalty.program'].with_user(cls.bot)

    def test_right_values_and_duplicate(self):
        self.pairing._apply_automation_rights([])
        with self.assertRaises(HadirRefused) as caught:
            self.Program.hadir_create_coupon('HADIR-T-1', 10)
        self.assertEqual(caught.exception.code, 'right_missing')
        self.pairing._apply_automation_rights(['coupon_create'])
        first = self.Program.hadir_create_coupon('HADIR-T-1', 10, 'percent', 100, 50, None, 'Hadir test 10%')
        again = self.Program.hadir_create_coupon('HADIR-T-1', 10, 'percent', 100, 50, None, 'Hadir test 10%')
        self.assertFalse(first['duplicate'])
        self.assertTrue(again['duplicate'])
        self.assertEqual(again['card_id'], first['card_id'])
        for bad in ((0, 'percent'), (150, 'percent')):
            with self.assertRaises(HadirRefused):
                self.Program.hadir_create_coupon('HADIR-T-2', *bad)
        with self.assertRaises(HadirRefused) as caught:
            self.Program.hadir_create_coupon('HADIR-T-1', 5, 'per_order', name='Another')
        self.assertEqual(caught.exception.code, 'code_taken')
        program = self.env['loyalty.program'].browse(first['program_id'])
        self.assertEqual((program.program_type, program.trigger), ('coupons', 'with_code'))
        self.assertEqual(program.rule_ids.minimum_amount, 100)

    def test_used_coupon_hints_from_the_order(self):
        if 'coupon_point_ids' not in self.env['sale.order']._fields:
            self.skipTest('sale_loyalty is not installed')
        self.pairing._apply_automation_rights(['coupon_create'])
        made = self.Program.hadir_create_coupon('HADIR-T-3', 10, 'percent', name='Hadir test hint')
        card = self.env['loyalty.card'].browse(made['card_id'])
        partner = self.env['res.partner'].create({'name': 'Coupon test customer'})
        product = self.env['product.product'].create({'name': 'Coupon test product', 'type': 'consu', 'list_price': 100.0})
        order = self.env['sale.order'].create({'partner_id': partner.id, 'order_line': [(0, 0, {'product_id': product.id, 'product_uom_qty': 1})]})
        order._try_apply_code(card.code)
        for coupon, rewards in order._get_claimable_rewards().items():
            order._apply_program_reward(rewards[0], coupon)
        self.env.cr.postcommit.data['hadir_chat.events'] = []
        # A test database is not paired; hints are only queued for a paired one, and nothing is sent from a test.
        with patch.object(type(self.env['hadir.pairing']), '_is_paired', return_value=True), \
                patch.object(type(self.env['hadir.pairing']), '_client', return_value=None):
            order.action_confirm()
        events = self.env.cr.postcommit.data.get('hadir_chat.events', [])
        self.assertTrue(any(e['model'] == 'loyalty.card' and e['event'] == 'used' and card.id in e['ids'] for e in events))

    def test_usage_read(self):
        self.pairing._apply_automation_rights(['coupon_create'])
        made = self.Program.hadir_create_coupon('HADIR-T-4', 10, 'percent', name='Hadir test usage')
        self.pairing._apply_automation_rights([])
        usage = self.env['loyalty.card'].with_user(self.bot).browse(made['card_id']).hadir_usage()
        self.assertEqual(usage[made['card_id']]['use_count'], 0)
        self.assertEqual(usage[made['card_id']]['code'], 'HADIR-T-4')
