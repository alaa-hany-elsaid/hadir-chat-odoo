# -*- coding: utf-8 -*-
"""«Hadir conversations» inside Odoo (owner item 6, contract §5 with v4.1): the customer's Hadir Chat conversations
on the customer, sales order and invoice, both directions, and a reply from here. Every call passes the Odoo user;
Hadir decides, by its own permissions, what that user may see and as whom a reply is sent (a mapped employee as
themselves, anyone else as the workspace, audited «عبر Odoo — <login>»)."""
import html
import secrets

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..models.hadir_client import HadirError


class HadirConversations(models.TransientModel):
    _name = 'hadir.conversations'
    _description = 'Hadir Chat conversations of a customer'

    partner_id = fields.Many2one('res.partner', required=True, readonly=True)
    thread = fields.Selection(selection='_thread_options', string='Conversation')
    messages_html = fields.Html(readonly=True, sanitize=True, compute='_compute_messages_html')
    reply = fields.Text()
    private = fields.Boolean(string='Private note')

    @api.model
    def action_open(self, partner):
        partner = partner.commercial_partner_id or partner
        ctx = dict(self.env.context, hadir_partner_id=partner.id)
        wizard = self.with_context(ctx).create({'partner_id': partner.id})
        options = wizard._thread_options()
        if options:
            wizard.thread = options[0][0]
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': wizard.id, 'view_mode': 'form',
                'target': 'new', 'context': ctx, 'name': _('Hadir conversations: %s', partner.display_name)}

    def _call(self, method, path, body=None):
        if self.env.user.hadir_link_state == 'blocked':
            raise UserError(_('Stopped: ask a Hadir Chat administrator.'))
        pairing = self.env['hadir.pairing'].sudo()
        if not pairing._is_paired():
            raise UserError(_('This database is not paired with Hadir Chat yet.'))
        try:
            return pairing._client().request(method, path, body) if body is not None else pairing._client().request(method, path)
        except HadirError as e:
            if e.status == 409 or e.code == 'window_closed':
                raise UserError(_('The customer has not written in the last 24 hours: use a WhatsApp template (the WhatsApp button).')) from None
            if e.status == 429:
                raise UserError(_('Too many requests to Hadir Chat. Wait a minute and try again.')) from None
            if e.code == 'blocked':
                raise UserError(_('Stopped: ask a Hadir Chat administrator.')) from None
            if e.status == 403:
                raise UserError(_('Hadir Chat does not allow this for your account.')) from None
            raise UserError(_('Hadir Chat did not answer (%s).', e.code or e.status)) from None

    def _threads(self):
        self.ensure_one()
        if not self.partner_id:
            return []
        answer = self._call('GET', f'/api/v1/hadir/odoo/threads?partner={self.partner_id.id}&user={self.env.user.id}')
        return answer.get('threads') or []

    @api.model
    def _thread_options(self):
        """The customer's conversations, for the selection (the customer comes from the action's context)."""
        partner_id = self.env.context.get('hadir_partner_id') or (self.partner_id.id if len(self) == 1 else False)
        if not partner_id:
            return []
        probe = self.new({'partner_id': partner_id})
        out = []
        for t in probe._threads():
            inbox = (t.get('inbox') or {}).get('name') or ''
            label = f"#{t.get('conversation_id')} · {inbox} · {t.get('status') or ''}"
            if t.get('unread'):
                label += f" · {t.get('unread')}"
            out.append((str(t.get('conversation_id')), label))
        return out

    @api.depends('thread')
    def _compute_messages_html(self):
        for rec in self:
            if not rec.thread:
                rec.messages_html = '<p>%s</p>' % html.escape(_('No Hadir Chat conversation with this customer yet.'))
                continue
            answer = rec._call('GET', f'/api/v1/hadir/odoo/threads/{int(rec.thread)}/messages?user={rec.env.user.id}')
            rows = []
            for m in reversed(answer.get('messages') or []):
                who = html.escape((m.get('sender') or {}).get('name') or '')
                text = html.escape(m.get('content') or '').replace('\n', '<br/>')
                files = ''.join(f'<br/><a href="{html.escape(a.get("url") or "")}" target="_blank" rel="noopener">{html.escape(a.get("name") or "")}</a>'
                                for a in m.get('attachments') or [] if (a.get('url') or '').startswith('https://'))
                side = {'in': 'start', 'out': 'end', 'note': 'end'}.get(m.get('direction'), 'start')
                border = '#e3e0da' if m.get('direction') == 'in' else ('#F1971F' if m.get('direction') == 'note' else '#0B7A70')
                rows.append(f'<div style="text-align:{side};margin:6px 0"><div style="display:inline-block;max-width:80%;border:1px solid {border};'
                            f'border-radius:10px;padding:6px 10px;text-align:start"><small><bdi>{who}</bdi> · {html.escape(m.get("created_at") or "")}</small>'
                            f'<div dir="auto">{text}{files}</div></div></div>')
            rec.messages_html = ''.join(rows) or '<p>%s</p>' % html.escape(_('No messages yet.'))

    def action_send_reply(self):
        self.ensure_one()
        if not self.thread:
            raise UserError(_('Pick a conversation first.'))
        if not (self.reply or '').strip():
            raise UserError(_('Write the reply first.'))
        self._call('POST', f'/api/v1/hadir/odoo/threads/{int(self.thread)}/reply',
                   {'user': self.env.user.id, 'content': self.reply.strip(), 'private': bool(self.private),
                    'idempotency_key': secrets.token_hex(16)})
        self.reply = False
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form', 'target': 'new',
                'context': dict(self.env.context, hadir_partner_id=self.partner_id.id),
                'name': _('Hadir conversations: %s', self.partner_id.display_name)}
