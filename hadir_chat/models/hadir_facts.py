# -*- coding: utf-8 -*-
"""What «حاضر AI» learns from Odoo by itself (the «حاضر AI» one-action setup, owner 2027-01-01).

- The company record: name, address, phone, email, website, the working hours of its resource calendar and the
  time zone → PUT /api/v1/hadir/odoo/company (Hadir's company profile; a field the merchant edited in Hadir is
  never overwritten there). Sent after pairing and whenever it changes (checked on every heartbeat).
- The Website app's pages, when it is installed → POST /api/v1/hadir/odoo/knowledge/pages, at most 50 a call:
  what changed since the last push, an unpublished, archived or deleted page as `deleted`. Hadir keeps each page
  by its external_id and learns it again only when its text changed.
- Products: nothing new; the product.product / stock.quant hints already have Hadir read them again.

Hadir answers 404 until its side is live: nothing is marked sent then, and the next heartbeat tries again.
"""
import hashlib
import json
import logging

from odoo import api, models
from odoo.tools import html2plaintext

_logger = logging.getLogger(__name__)

PAGE_BATCH = 50
PAGE_TEXT = 20000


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

    @api.model
    def _page_row(self, page):
        base = (page.website_id.domain or '') if 'website_id' in page._fields and page.website_id else ''
        if base and not base.startswith('http'):
            base = 'https://' + base
        base = (base or self.env['ir.config_parameter'].sudo().get_param('web.base.url') or '').rstrip('/')
        published = page.is_published if 'is_published' in page._fields else True
        arch = page.view_id.arch_db if page.view_id else ''
        return {
            'external_id': 'website.page:%d' % page.id,
            'url': base + (page.url or ''),
            'title': page.name or '',
            'body_text': html2plaintext(arch or '')[:PAGE_TEXT],
            'updated_at': page.write_date.isoformat() if page.write_date else None,
            'deleted': not (page.active and published),
        }

    @api.model
    def _send_pages(self, rows):
        for start in range(0, len(rows), PAGE_BATCH):
            self._client().request('POST', '/api/v1/hadir/odoo/knowledge/pages', {'pages': rows[start:start + PAGE_BATCH]})

    @api.model
    def _push_pages(self):
        Page = self._website_pages()
        if Page is None or not self._is_paired():
            return 0
        since = self._param('pages_pushed_at')
        domain = [('write_date', '>', since)] if since else []
        pages = Page.sudo().with_context(active_test=False).search(domain, order='write_date, id', limit=500)
        if not pages:
            return 0
        try:
            self._send_pages([self._page_row(page) for page in pages])
        except Exception as e:  # noqa: BLE001 -- Hadir not ready or unreachable: the next heartbeat tries again
            _logger.info('Hadir Chat: website pages not sent yet (%s)', type(e).__name__)
            return 0
        self._set('pages_pushed_at', max(pages.mapped('write_date')).strftime('%Y-%m-%d %H:%M:%S'))
        return len(pages)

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
