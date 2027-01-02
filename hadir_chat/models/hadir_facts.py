# -*- coding: utf-8 -*-
"""What «حاضر AI» learns from Odoo by itself (the «حاضر AI» one-action setup, owner 2027-01-01).

- The company record: name, address, phone, email, website, the working hours of its resource calendar and the
  time zone → PUT /api/v1/hadir/odoo/company (Hadir's company profile; a field the merchant edited in Hadir is
  never overwritten there). Sent after pairing and whenever it changes (checked on every heartbeat).
- The Website app's pages, when it is installed → POST /api/v1/hadir/odoo/knowledge/pages, at most 50 a call.
  Only a page EVERY visitor can open is learned (published, visibility «All», no group, no password, not scheduled
  for later); any other page, a draft included, is sent as its id with `deleted` and never its text, and so is a
  page that is deleted or stops being public. An edit in the website editor (it saves the view) sends the page again.
- Products: nothing new; the product.product / stock.quant hints already have Hadir read them again.

Hadir answers 404 until its side is live: nothing is marked sent then, and the next heartbeat tries again.
"""
import hashlib
import json
import logging

from odoo import api, fields, models
from odoo.tools import html2plaintext

from ..params import icp_get

_logger = logging.getLogger(__name__)

PAGE_BATCH = 50
PAGE_TEXT = 20000
# One scan reads the pages in steps of this many, until every changed page is sent (owner, 2027-01-02).
PAGES_PER_STEP = 500
PAGE_BYTES = 1_500_000


def _clock(hour):
    hours = int(hour)
    minutes = int(round((hour - hours) * 60))
    if minutes == 60:
        hours, minutes = hours + 1, 0
    return '%02d:%02d' % (min(hours, 24), minutes)


class HadirPairingFacts(models.AbstractModel):
    _inherit = 'hadir.pairing'

    @api.model
    def _main_company(self):
        return self.env['res.company'].sudo().search([], order='id', limit=1)

    @api.model
    def _company_hours(self, company):
        """[{day_of_week: 0-6 (0 = Sunday), open, close}] from the company's working time; a day not listed is closed."""
        calendar = getattr(company, 'resource_calendar_id', False)
        if not calendar:
            return []
        rows = []
        for line in calendar.attendance_ids.sorted(lambda a: (a.dayofweek, a.hour_from)):
            if getattr(line, 'date_from', False) or getattr(line, 'date_to', False) or getattr(line, 'display_type', False):
                continue
            rows.append({'day_of_week': (int(line.dayofweek) + 1) % 7, 'open': _clock(line.hour_from), 'close': _clock(line.hour_to)})
        return rows

    @api.model
    def _company_facts(self):
        company = self._main_company()
        partner = company.partner_id
        parts = [partner.street, partner.street2, partner.city, partner.state_id.name, partner.country_id.name]
        return {
            'name': company.name or '',
            'address': ', '.join(p for p in parts if p),
            'phone': company.phone or '',
            'email': company.email or '',
            'website': company.website or '',
            'hours': self._company_hours(company),
            'time_zone': self._time_zone(),
        }

    @api.model
    def _push_company(self):
        if not self._is_paired():
            return False
        facts = self._company_facts()
        digest = hashlib.sha256(json.dumps(facts, sort_keys=True).encode()).hexdigest()
        if digest == (self._param('company_digest') or ''):
            return False
        try:
            self._client().request('PUT', '/api/v1/hadir/odoo/company', facts)
        except Exception as e:  # noqa: BLE001 -- Hadir not ready or unreachable: the next heartbeat tries again
            _logger.info('Hadir Chat: company facts not sent yet (%s)', type(e).__name__)
            return False
        self._set('company_digest', digest)
        return True

    @api.model
    def _website_pages(self):
        return self.env['website.page'] if 'website.page' in self.env else None

    @staticmethod
    def _first_field(record, *names):
        """The first of `names` the record has (Odoo renamed groups_id to group_ids in 19)."""
        for name in names:
            if name in record._fields:
                return record[name]
        return None

    @api.model
    def _page_public(self, page):
        """Only a page EVERY visitor can open is learned (owner, 2027-01-01): active, published, visibility «All»,
        no group, no password, not scheduled for later, on the page and on its view. Anything else: its id only."""
        if not page.active:
            return False
        if 'is_published' in page._fields and not page.is_published:
            return False
        view = page.view_id
        for record in (page, view):
            if not record:
                continue
            if self._first_field(record, 'visibility') not in (None, False, '', 'public'):
                return False  # 'connected', 'restricted_group' or 'password' (Odoo 20 names «All» 'public')
            if self._first_field(record, 'group_ids', 'groups_id'):
                return False
        publish_at = self._first_field(page, 'date_publish')
        return not (publish_at and publish_at > fields.Datetime.now())

    @api.model
    def _page_row(self, page):
        base = (page.website_id.domain or '') if 'website_id' in page._fields and page.website_id else ''
        if base and not base.startswith('http'):
            base = 'https://' + base
        base = (base or icp_get(self.env['ir.config_parameter'].sudo(), 'web.base.url') or '').rstrip('/')
        row = {'external_id': 'website.page:%d' % page.id, 'url': base + (page.url or ''),
               'updated_at': page.write_date.isoformat() if page.write_date else None}
        if not self._page_public(page):
            # Not for every visitor (or a draft): never its text, only that Hadir must forget it.
            return dict(row, title='', body_text='', deleted=True)
        arch = page.view_id.arch_db if page.view_id else ''
        return dict(row, title=page.name or '', body_text=html2plaintext(arch or '')[:PAGE_TEXT], deleted=False)

    @api.model
    def _gone_row(self, page_id):
        return {'external_id': 'website.page:%d' % page_id, 'url': '', 'title': '', 'body_text': '', 'updated_at': None,
                'deleted': True}

    @api.model
    def _send_pages(self, rows):
        """At most 50 rows and about 1.5 MB a call (Hadir takes 2 MB)."""
        batch, size = [], 0
        for row in rows:
            weight = len(json.dumps(row, ensure_ascii=False).encode())
            if batch and (len(batch) >= PAGE_BATCH or size + weight > PAGE_BYTES):
                self._client().request('POST', '/api/v1/hadir/odoo/knowledge/pages', {'pages': batch})
                batch, size = [], 0
            batch.append(row)
            size += weight
        if batch:
            self._client().request('POST', '/api/v1/hadir/odoo/knowledge/pages', {'pages': batch})

    @api.model
    def _send_now(self, rows):
        """A page that changed in the editor, lost its public visibility or was deleted: told at once (best effort;
        the heartbeat's scan catches what this misses)."""
        if not rows or not self._is_paired():
            return
        try:
            self._send_pages(rows)
        except Exception as e:  # noqa: BLE001 -- Hadir not ready or unreachable: the heartbeat's scan sends it later
            _logger.info('Hadir Chat: changed pages not sent yet (%s)', type(e).__name__)

    @api.model
    def _push_pages(self):
        """Every page changed since the last scan, in steps of PAGES_PER_STEP, until none is left: the first scan sends
        every page, not only the first 500 (owner, 2027-01-02). Pages not for every visitor go as «forget it» only
        (_page_row). A step that Hadir does not take stops the scan, and the next heartbeat starts it again from the
        same point (Hadir keeps the last copy of each page, so a page sent twice changes nothing)."""
        Page = self._website_pages()
        if Page is None or not self._is_paired():
            return 0
        since = self._param('pages_pushed_at')
        now = fields.Datetime.now()
        changed = [('write_date', '>', since)] if since else []
        if since and 'date_publish' in Page._fields:
            # A page scheduled earlier that became public since the last push, without any write.
            changed = ['|'] + changed + ['&', ('date_publish', '>', since), ('date_publish', '<=', now)]
        Pages = Page.sudo().with_context(active_test=False)
        sent, after, newest = 0, None, []
        while True:
            # After the last page of the step before, by (write_date, id): pages that share a write_date are never skipped.
            domain = changed + (['|', ('write_date', '>', after[0]), '&', ('write_date', '=', after[0]), ('id', '>', after[1])]
                                if after else [])
            pages = Pages.search(domain, order='write_date, id', limit=PAGES_PER_STEP)
            if not pages:
                break
            try:
                self._send_pages([self._page_row(page) for page in pages])
            except Exception as e:  # noqa: BLE001 -- Hadir not ready or unreachable: the next heartbeat starts again
                _logger.info('Hadir Chat: website pages not sent yet (%s)', type(e).__name__)
                return sent
            sent += len(pages)
            newest += [date for date in pages.mapped('write_date') if date]
            last = pages[-1]
            after = (last.write_date, last.id)
            if len(pages) < PAGES_PER_STEP:
                break
        if sent:
            self._set('pages_pushed_at', max(newest + [now]).strftime('%Y-%m-%d %H:%M:%S'))
        return sent

    @api.model
    def _push_learning(self):
        """After pairing and on every heartbeat: the company record and the pages that changed."""
        self._push_company()
        self._push_pages()

    def _action_pair(self, code):
        account = super()._action_pair(code)
        try:
            self._push_learning()
        except Exception as e:  # noqa: BLE001 -- pairing succeeded; the heartbeat sends these later
            _logger.info('Hadir Chat: facts after pairing come with the heartbeat (%s)', type(e).__name__)
        return account

    def _cron_heartbeat(self, members=True):
        result = super()._cron_heartbeat(members=members)
        if members:
            self._push_learning()
        return result


class HadirResCompany(models.Model):
    _inherit = 'res.company'

    def write(self, vals):
        result = super().write(vals)
        if set(vals) & {'name', 'street', 'street2', 'city', 'state_id', 'country_id', 'phone', 'email', 'website', 'resource_calendar_id'}:
            self.env['hadir.pairing'].sudo()._push_company()
        return result


class HadirWebsitePage(models.Model):
    _inherit = 'website.page'

    def write(self, vals):
        result = super().write(vals)
        watched = {'is_published', 'website_published', 'active', 'visibility', 'visibility_password', 'group_ids', 'groups_id',
                   'date_publish', 'url', 'name'}
        if set(vals) & watched:
            pairing = self.env['hadir.pairing'].sudo()
            pairing._send_now([pairing._page_row(page) for page in self.sudo().with_context(active_test=False)])
        return result

    def unlink(self):
        ids = self.ids
        result = super().unlink()
        pairing = self.env['hadir.pairing'].sudo()
        pairing._send_now([pairing._gone_row(page_id) for page_id in ids])
        return result


class HadirIrUiView(models.Model):
    _inherit = 'ir.ui.view'

    def write(self, vals):
        """The website editor saves the page's view (its arch), not the website.page: the page is sent again."""
        result = super().write(vals)
        if set(vals) & {'arch', 'arch_db', 'arch_base', 'arch_fs', 'visibility', 'group_ids', 'groups_id', 'active'} \
                and 'website.page' in self.env:
            pages = self.env['website.page'].sudo().with_context(active_test=False).search([('view_id', 'in', self.ids)])
            if pages:
                pairing = self.env['hadir.pairing'].sudo()
                pairing._send_now([pairing._page_row(page) for page in pages])
        return result
