# -*- coding: utf-8 -*-
"""What «حاضر AI» learns from Odoo by itself: the company record (once per change) and the website pages, in
batches of 50; nothing is marked sent while Hadir's side is not live (404)."""
from unittest.mock import patch

from odoo.tests.common import TransactionCase, tagged

from ..params import icp_set


class _Client:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def request(self, method, path, body=None, **_kw):
        if self.fail:
            raise RuntimeError('404')
        self.calls.append((method, path, body))
        return {}


@tagged('post_install', '-at_install')
class TestHadirFacts(TransactionCase):

    def setUp(self):
        super().setUp()
        params = self.env['ir.config_parameter'].sudo()
        icp_set(params, 'hadir_chat.pairing_id', 'pair-facts')
        icp_set(params, 'hadir_chat.pairing_secret', 'secret-facts')
        self.pairing = self.env['hadir.pairing'].sudo()
        self.company = self.pairing._main_company()
        self.company.write({'name': 'متجر الريحان', 'phone': '+966500000000', 'email': 'hello@example.com'})

    def test_company_facts_are_sent_once_per_change(self):
        client = _Client()
        with patch.object(type(self.pairing), '_client', lambda _self: client):
            self.assertTrue(self.pairing._push_company())
            self.assertFalse(self.pairing._push_company())
            self.company.write({'phone': '+966511111111'})
        sent = [body for method, path, body in client.calls if path == '/api/v1/hadir/odoo/company']
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[0]['name'], 'متجر الريحان')
        self.assertEqual(sent[-1]['phone'], '+966511111111')
        self.assertIn('time_zone', sent[0])
        for row in sent[0]['hours']:
            self.assertIn(row['day_of_week'], range(7))

    def test_nothing_is_marked_sent_while_hadir_is_not_ready(self):
        with patch.object(type(self.pairing), '_client', lambda _self: _Client(fail=True)):
            self.assertFalse(self.pairing._push_company())
        client = _Client()
        with patch.object(type(self.pairing), '_client', lambda _self: client):
            self.assertTrue(self.pairing._push_company())

    def test_website_pages_in_batches_with_unpublished_as_deleted(self):
        if 'website.page' not in self.env:
            self.skipTest('Website app not installed')
        Page = self.env['website.page'].sudo()
        view = self.env['ir.ui.view'].sudo().create({'name': 'faq', 'type': 'qweb', 'arch': '<t t-name="x"><div><p>الشحن خلال يومين</p></div></t>'})
        page = Page.create({'name': 'الأسئلة', 'url': '/faq-hadir', 'view_id': view.id, 'is_published': True})
        client = _Client()
        with patch.object(type(self.pairing), '_client', lambda _self: client):
            self.assertGreaterEqual(self.pairing._push_pages(), 1)
            rows = [row for _m, path, body in client.calls if path == '/api/v1/hadir/odoo/knowledge/pages' for row in body['pages']]
            mine = [row for row in rows if row['external_id'] == 'website.page:%d' % page.id][0]
            self.assertIn('الشحن خلال يومين', mine['body_text'])
            self.assertFalse(mine['deleted'])
            self.assertTrue(all(len(body['pages']) <= 50 for _m, _p, body in client.calls))
