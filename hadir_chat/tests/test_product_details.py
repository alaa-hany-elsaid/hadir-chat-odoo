# Part of Hadir Chat. See LICENSE file for full copyright and licensing details.
"""Sizes, colours and stock for «حاضر AI» (contract v6.9, owner 2027-01-02). Made-up data only."""
from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestProductDetails(TransactionCase):

    def setUp(self):
        super().setUp()
        self.bot = self.env['hadir.pairing'].sudo()._bot_user()
        size = self.env['product.attribute'].create({'name': 'Size (made up)', 'create_variant': 'always',
                                                     'value_ids': [(0, 0, {'name': 'S'}), (0, 0, {'name': 'M'})]})
        self.template = self.env['product.template'].create({
            'name': 'Abaya (made up)', 'list_price': 100.0, 'sale_ok': True, 'description_sale': 'Soft  crepe,\nblack',
            'attribute_line_ids': [(0, 0, {'attribute_id': size.id, 'value_ids': [(6, 0, size.value_ids.ids)]})]})
        medium = self.template.attribute_line_ids.product_template_value_ids.filtered(lambda v: v.name == 'M')
        medium.price_extra = 5.0
        self.template.product_variant_ids.filtered(lambda v: 'M' in v.product_template_attribute_value_ids.mapped('name')).default_code = 'ABY-M'
        self.hidden = self.env['product.template'].create({'name': 'Not for sale (made up)', 'sale_ok': False})

    def test_options_variants_price_and_stock(self):
        answer = self.env['product.template'].with_user(self.bot).hadir_product_details([self.template.id, self.hidden.id, 0])
        self.assertEqual(list(answer), [str(self.template.id)])
        row = answer[str(self.template.id)]
        self.assertEqual(row['description'], 'Soft crepe, black')
        self.assertEqual(row['options'], [{'name': 'Size (made up)', 'values': ['S', 'M']}])
        by_size = {v['values']['Size (made up)']: v for v in row['variants']}
        self.assertEqual(set(by_size), {'S', 'M'})
        currency = self.template.currency_id
        self.assertEqual(by_size['S']['price'], '%.*f' % (currency.decimal_places, 100.0))
        self.assertEqual(by_size['M']['price'], '%.*f' % (currency.decimal_places, 105.0))
        self.assertEqual(by_size['M']['sku'], 'ABY-M')
        self.assertIsNone(by_size['S']['sku'])
        self.assertEqual(by_size['S']['currency'], currency.name)
        self.assertIn('stock', by_size['S'])

    def test_only_hadir_may_ask(self):
        groups = 'group_ids' if 'group_ids' in self.env['res.users']._fields else 'groups_id'
        someone = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Someone (made up)', 'login': 'someone-details@users.noreply.test',
            groups: [(6, 0, [self.env.ref('base.group_user').id])]})
        with self.assertRaises(AccessError):
            self.env['product.template'].with_user(someone).hadir_product_details([self.template.id])

    def test_internal_notes_never_reach_a_customer(self):
        Template = self.env['product.template']
        website = 'description_ecommerce' if 'description_ecommerce' in Template._fields else 'website_description'
        self.template.description = '<p>INTERNAL-ONLY cost note (made up)</p>'
        answer = Template.with_user(self.bot).hadir_product_details([self.template.id])[str(self.template.id)]
        self.assertNotIn('INTERNAL-ONLY', str(answer))
        self.assertEqual(answer['description'], 'Soft crepe, black', 'the sale description when there is no website one')
        if website in Template._fields:
            self.template[website] = '<p>Shown on the <b>shop</b> page</p>'
            answer = Template.with_user(self.bot).hadir_product_details([self.template.id])[str(self.template.id)]
            self.assertEqual(answer['description'], 'Shown on the shop page', 'the website description comes first')
            self.assertNotIn('INTERNAL-ONLY', str(answer))
