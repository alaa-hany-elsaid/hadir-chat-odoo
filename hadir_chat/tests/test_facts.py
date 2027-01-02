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

    def _page(self, name, url, **extra):
        view = self.env['ir.ui.view'].sudo().create(
            {'name': name, 'type': 'qweb', 'arch': '<t t-name="%s"><div><p>نص %s السري</p></div></t>' % (name, name)})
        return self.env['website.page'].sudo().create(dict({'name': name, 'url': url, 'view_id': view.id, 'is_published': True}, **extra))

    def _rows(self, client):
        return {row['external_id']: row for _m, path, body in client.calls if path.endswith('/knowledge/pages') for row in body['pages']}

    def test_only_pages_every_visitor_can_open_are_learned(self):
        if 'website.page' not in self.env:
            self.skipTest('Website app not installed')
        from odoo import fields
        from datetime import timedelta
        group_field = 'group_ids' if 'group_ids' in self.env['website.page']._fields else 'groups_id'
        public = self._page('hadirpublic', '/hadir-public')
        signed_in = self._page('hadirsignedin', '/hadir-signed-in', visibility='connected')
        group = self._page('hadirgroup', '/hadir-group', visibility='restricted_group',
                           **{group_field: [(6, 0, [self.env.ref('base.group_user').id])]})
        password = self._page('hadirpassword', '/hadir-password', visibility='password')
        draft = self._page('hadirdraft', '/hadir-draft', is_published=False)
        pages = {'public': public, 'signed_in': signed_in, 'group': group, 'password': password, 'draft': draft}
        if 'date_publish' in self.env['website.page']._fields:
            pages['later'] = self._page('hadirlater', '/hadir-later', date_publish=fields.Datetime.now() + timedelta(days=3))
        client = _Client()
        with patch.object(type(self.pairing), '_client', lambda _self: client):
            self.pairing._push_pages()
        rows = self._rows(client)
        learned = rows['website.page:%d' % public.id]
        self.assertFalse(learned['deleted'])
        self.assertIn('نص hadirpublic السري', learned['body_text'])
        for key, page in pages.items():
            if key == 'public':
                continue
            row = rows['website.page:%d' % page.id]
            self.assertTrue(row['deleted'], key)
            self.assertEqual(row['body_text'], '', key)
            self.assertEqual(row['title'], '', key)

    def test_a_deleted_page_and_an_editor_change_are_told_at_once(self):
        if 'website.page' not in self.env:
            self.skipTest('Website app not installed')
        page = self._page('hadireditor', '/hadir-editor')
        client = _Client()
        with patch.object(type(self.pairing), '_client', lambda _self: client):
            page.view_id.write({'arch': '<t t-name="hadireditor"><div><p>النص الجديد من المحرر</p></div></t>'})
            self.assertIn('النص الجديد من المحرر', self._rows(client)['website.page:%d' % page.id]['body_text'])
            page.write({'visibility': 'connected'})
            self.assertTrue(self._rows(client)['website.page:%d' % page.id]['deleted'])
            page_id = page.id
            page.unlink()
        last = [row for _m, _p, body in client.calls for row in body['pages'] if row['external_id'] == 'website.page:%d' % page_id][-1]
        self.assertTrue(last['deleted'])
        self.assertEqual(last['body_text'], '')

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

    def test_the_first_scan_sends_every_page_not_only_the_first_step(self):
        """Owner, 2027-01-02: the first scan goes on until every page is sent (it stopped at 500). Pages made in one
        transaction share one write_date: none is skipped between two steps."""
        if 'website.page' not in self.env:
            return
        made = [self._page('صفحة %d' % n, '/s1-scan-%d' % n) for n in range(5)]
        client = _Client()
        with patch('odoo.addons.hadir_chat.models.hadir_facts.PAGES_PER_STEP', 2), \
                patch.object(type(self.pairing), '_client', lambda _self: client):
            self.pairing._push_pages()
            rows = self._rows(client)
            for page in made:
                self.assertIn('website.page:%d' % page.id, rows)
                self.assertFalse(rows['website.page:%d' % page.id]['deleted'])
            client.calls.clear()
            self.pairing._push_pages()
            self.assertFalse([row for row in self._rows(client) if row.startswith('website.page:') and
                              int(row.split(':')[1]) in [page.id for page in made]], 'nothing new: nothing sent again')

