# -*- coding: utf-8 -*-
"""res.partner.hadir_customers_page (owner, 2027-01-02): every customer, a page at a time, never a supplier, an Odoo
user of the company or an employee; Hadir's read-only user only. Made-up data only."""
from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestCustomersPage(TransactionCase):

    def setUp(self):
        super().setUp()
        groups = 'group_ids' if 'group_ids' in self.env['res.users']._fields else 'groups_id'
        self.reader = self.env['res.users'].create({
            'name': 'Hadir Reader (made up)', 'login': 'hadir-customers-reader-test',
            groups: [(6, 0, [self.env.ref('base.group_user').id, self.env.ref('hadir_chat.group_hadir_ai_read').id])]})
        Partner = self.env['res.partner']
        self.company = Partner.create({'name': 'شركة تجريبية (made up)', 'is_company': True, 'customer_rank': 1})
        self.person = Partner.create({'name': 'شخص الشركة (made up)', 'parent_id': self.company.id,
                                      'email': 'person@example.com'})
        self.customer = Partner.create({'name': 'عميل تجريبي (made up)', 'customer_rank': 1, 'phone': '+966500000901'})
        self.supplier = Partner.create({'name': 'مورد تجريبي (made up)', 'supplier_rank': 1})
        staff = self.env['res.users'].create({'name': 'موظف داخلي (made up)', 'login': 'hadir-internal-staff-test',
                                              groups: [(6, 0, [self.env.ref('base.group_user').id])]})
        staff.partner_id.customer_rank = 1
        self.internal = staff.partner_id
        self.since = self.company.write_date.isoformat() + 'Z'

    def _all(self, limit):
        seen, cursor, pages = [], None, 0
        Page = self.env['res.partner'].with_user(self.reader)
        while True:
            answer = Page.hadir_customers_page(cursor=cursor, limit=limit, updated_since=self.since)
            seen += answer['customers']
            pages += 1
            self.assertLess(pages, 500, 'the pages end')
            cursor = answer['next_cursor']
            if not cursor:
                return seen, pages

    def test_customers_only_in_pages_that_never_skip_or_repeat(self):
        rows, pages = self._all(limit=1)
        ids = [row['id'] for row in rows]
        self.assertEqual(len(ids), len(set(ids)), 'no customer twice')
        self.assertGreaterEqual(pages, 3)
        for wanted in (self.company, self.person, self.customer):
            self.assertIn(str(wanted.id), ids)
        for never in (self.supplier, self.internal):
            self.assertNotIn(str(never.id), ids)
        person = next(row for row in rows if row['id'] == str(self.person.id))
        self.assertEqual(person['company_name'], self.company.name)
        self.assertEqual(person['email'], 'person@example.com')
        self.assertTrue(person['updated_at'].endswith('Z'))
        customer = next(row for row in rows if row['id'] == str(self.customer.id))
        self.assertIsNone(customer['company_name'])
        self.assertEqual(customer['phone'], '+966500000901')

    def test_only_hadir_may_ask(self):
        with self.assertRaises(AccessError):
            self.env['res.partner'].with_user(self.env.ref('base.user_demo', raise_if_not_found=False) or
                                              self.env['res.users'].create({'name': 'Plain (made up)', 'login': 'plain-test'})
                                              ).hadir_customers_page()
