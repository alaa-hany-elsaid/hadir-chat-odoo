# -*- coding: utf-8 -*-
# Part of Hadir Chat. See LICENSE file for full copyright and licensing details.
"""Every customer, a page at a time, for Hadir's contacts (owner, 2027-01-02; contract with the engine, 4.11).

res.partner.hadir_customers_page(cursor=None, limit=200, updated_since=None) →
{"customers": [{id, name, phone, mobile, email, company_name, updated_at}], "next_cursor": str | None}

Customers only: a contact that is a customer, or a person of a customer company; never a supplier that is not also a
customer, an Odoo user of the company itself, an employee's work or private contact, or an Odoo 16 private address.
Active ones only. Ordered by the last change, then id, so the pages never skip or repeat a customer. Hadir's read-only
AI user or its automation user only."""
from datetime import datetime, timezone

from odoo import _, api, models
from odoo.exceptions import AccessError

MAX_PAGE = 200


def _since(value):
    """An ISO-8601 time (with Z or an offset, or naive UTC) as Odoo's naive UTC datetime, or None."""
    if not value:
        return None
    moment = datetime.fromisoformat(str(value).strip().replace('Z', '+00:00'))
    if moment.tzinfo:
        moment = moment.astimezone(timezone.utc).replace(tzinfo=None)
    return moment


def _iso(moment):
    return moment.replace(microsecond=0).isoformat() + 'Z' if moment else None


class HadirCustomersPage(models.Model):
    _inherit = 'res.partner'

    @api.model
    def _hadir_not_customers(self):
        """Partners that are never customers here: the company's own users and its employees' contacts."""
        users = self.env['res.users'].sudo().with_context(active_test=False).search([('share', '=', False)])
        ids = set(users.mapped('partner_id').ids)
        if 'hr.employee' in self.env:
            Employee = self.env['hr.employee'].sudo().with_context(active_test=False)
            for name in ('work_contact_id', 'address_home_id'):
                if name in Employee._fields:
                    ids |= set(Employee.search([]).mapped(name).ids)
        return list(ids)

    @api.model
    def hadir_customers_page(self, cursor=None, limit=MAX_PAGE, updated_since=None):
        user = self.env.user
        if not (user.has_group('hadir_chat.group_hadir_ai_read') or user.has_group('hadir_chat.group_hadir_automation')):
            raise AccessError(_('Only Hadir Chat may ask for this.'))
        size = max(1, min(int(limit or MAX_PAGE), MAX_PAGE))
        domain = ['|', ('customer_rank', '>', 0), ('commercial_partner_id.customer_rank', '>', 0),
                  ('id', 'not in', self._hadir_not_customers())]
        if 'private' in dict(self._fields['type'].selection):
            domain.append(('type', '!=', 'private'))
        since = _since(updated_since)
        if since:
            domain.append(('write_date', '>=', since))
        if cursor:
            stamp, _sep, last_id = str(cursor).rpartition('|')
            after = _since(stamp)
            domain += ['|', ('write_date', '>', after), '&', ('write_date', '=', after), ('id', '>', int(last_id))]
        partners = self.sudo().search(domain, order='write_date asc, id asc', limit=size + 1)
        page, more = partners[:size], len(partners) > size
        has_mobile = 'mobile' in self._fields
        customers = []
        for partner in page:
            company = partner.commercial_partner_id
            customers.append({
                'id': str(partner.id),
                'name': partner.name or None,
                'phone': partner.phone or None,
                'mobile': (partner.mobile or None) if has_mobile else None,
                'email': partner.email or None,
                'company_name': company.name if company and company != partner else None,
                'updated_at': _iso(partner.write_date),
            })
        last = page[-1:] if more else None
        return {'customers': customers,
                # The exact time, microseconds kept: a rounded one would match the same customers again.
                'next_cursor': '%s|%d' % (last.write_date.isoformat(), last.id) if last else None}
