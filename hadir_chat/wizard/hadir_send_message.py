# -*- coding: utf-8 -*-
import json
import secrets
import urllib.parse

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from ..models.hadir_channels import pick_text, reason_text
from ..models.hadir_client import HadirError
from ..models.res_config_settings import client_for
from ..params import icp_get


DOC_MODELS = ('account.move', 'sale.order', 'stock.picking')
AUTO = 'auto'


class HadirSendMessageChannel(models.TransientModel):
    """One row of «أرسل رسالة»: «تلقائي», or one of the workspace's channels with its state and reason (contract v5.1)."""

    _name = 'hadir.send.message.channel'
    _description = 'A channel to send through Hadir Chat'
    _order = 'sequence, id'
    _rec_name = 'label'

    wizard_id = fields.Many2one('hadir.send.message', required=True, ondelete='cascade')
    sequence = fields.Integer()
    key = fields.Char()
    inbox_id = fields.Integer()
    name = fields.Char(string='Channel')
    state = fields.Selection([('ok', 'Ready'), ('needs_template', 'Needs a template'), ('disabled', 'Not available')])
    reason_text = fields.Char(string='Why')
    needs_template = fields.Boolean()
    costs_merchant = fields.Boolean()
    label = fields.Char()


class HadirSendMessageTemplate(models.TransientModel):
    """An approved WhatsApp template of one number, offered only when the chosen channel needs one."""

    _name = 'hadir.send.message.template'
    _description = 'A WhatsApp template to send through Hadir Chat'
    _rec_name = 'label'

    wizard_id = fields.Many2one('hadir.send.message', required=True, ondelete='cascade')
    inbox_id = fields.Integer()
    template_id = fields.Char()
    label = fields.Char()


class HadirSendMessage(models.TransientModel):
    """«أرسل رسالة» (0.4.0): one dialog for every channel of the workspace, through Hadir Chat (contract v5)."""

    _name = 'hadir.send.message'
    _description = 'Send a message through Hadir Chat'

    partner_id = fields.Many2one('res.partner', required=True, readonly=True)
    phone = fields.Char(readonly=True, help="The customer's own number in Odoo; it cannot be changed here.")
    res_model = fields.Char(readonly=True)
    res_id = fields.Integer(readonly=True)
    # Not connected with the code: the older direct WhatsApp send with an API key (unchanged).
    mode = fields.Selection([('text', 'Message'), ('template', 'WhatsApp template')], default='text', required=True)
    text = fields.Text()
    template_name = fields.Char()
    template_language = fields.Char(default='ar')
    template_params = fields.Text(default='{}', help='JSON, e.g. {"1": "S00042"}')
    # Connected with the code (contract v5): the channels, their reasons and the templates come from Hadir Chat.
    paired = fields.Boolean(compute='_compute_paired')
    channel_ids = fields.One2many('hadir.send.message.channel', 'wizard_id', string='Channels')
    channel_id = fields.Many2one('hadir.send.message.channel', string='Send through',
                                 domain="[('wizard_id', '=', id), ('state', '!=', 'disabled')]")
    unavailable_ids = fields.One2many('hadir.send.message.channel', 'wizard_id', string='Not available now',
                                      domain=[('state', '=', 'disabled')])
    template_ids = fields.One2many('hadir.send.message.template', 'wizard_id')
    template_inbox = fields.Integer(compute='_compute_choice')
    needs_template = fields.Boolean(compute='_compute_choice')
    is_email = fields.Boolean(compute='_compute_choice')
    channel_note = fields.Char(compute='_compute_choice')
    template_id = fields.Many2one('hadir.send.message.template', string='Template',
                                  domain="[('wizard_id', '=', id), ('inbox_id', '=', template_inbox)]")
    values_text = fields.Text(string='Values', help='One per line, in order: {{1}}, {{2}}, ...')
    subject = fields.Char(help='Email only. Empty: the document title.')
    attach_document = fields.Boolean(string='Attach the document (PDF)',
                                     default=lambda self: self.env.context.get('default_res_model') in DOC_MODELS)
    can_attach = fields.Boolean(compute='_compute_can_attach')

    def _compute_paired(self):
        paired = self.env['hadir.pairing'].sudo()._is_paired()
        for rec in self:
            rec.paired = paired

    @api.depends('channel_id')
    def _compute_choice(self):
        for rec in self:
            line = rec.channel_id
            rec.needs_template = bool(line.needs_template)
            rec.template_inbox = line.inbox_id if line.needs_template else 0
            rec.is_email = line.key == 'email'
            rec.channel_note = line.reason_text or ''

    @api.depends('res_model', 'res_id', 'partner_id')
    def _compute_can_attach(self):
        # The PDF only where the recipient is the document's own customer; Hadir checks it again (recipient_not_proven).
        for rec in self:
            ok = rec.res_model in DOC_MODELS and bool(rec.res_id)
            if ok:
                record = self.env[rec.res_model].browse(rec.res_id).exists()
                partner = record.partner_id.commercial_partner_id if record and 'partner_id' in record._fields else None
                ok = bool(partner) and partner == rec.partner_id.commercial_partner_id
            rec.can_attach = ok

    @api.model
    def action_open(self, partner, record):
        partner_id = record.partner_id.id if 'partner_id' in record._fields and record.partner_id else partner.id
        values = {'partner_id': partner_id, 'phone': self.env['res.partner'].browse(partner_id)._hadir_phone() or '',
                  'res_model': record._name, 'res_id': record.id}
        ctx = dict(self.env.context, default_res_model=record._name)
        wizard = self.with_context(ctx).create(values)
        if wizard.paired:
            wizard._load_channels()
        return {
            'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': wizard.id, 'view_mode': 'form',
            'target': 'new', 'name': _('Send message'), 'context': ctx,
        }

    def _call(self, method, path, body=None):
        client = self.env['hadir.pairing'].sudo()._client()
        return client.request(method, path, body) if body is not None else client.request(method, path)

    def _load_channels(self):
        """Contract v5.1: the rows for this customer, «تلقائي» first and chosen; read-only on Hadir's side."""
        self.ensure_one()
        query = {'partner': self.partner_id.id, 'user': self.env.user.id}
        if self.res_model in DOC_MODELS and self.res_id:
            query.update(document_model=self.res_model, document_id=self.res_id)
        try:
            answer = self._call('GET', '/api/v1/hadir/odoo/channels?' + urllib.parse.urlencode(query))
        except HadirError as e:
            raise UserError(self._error_text(e)) from None
        rows = answer.get('channels') or []
        recommended = answer.get('recommended') or None
        lines = []
        if recommended:
            chosen = next((r for r in rows if r.get('inbox_id') == recommended.get('inbox_id')), {})
            lines.append({'sequence': 0, 'key': AUTO, 'inbox_id': recommended.get('inbox_id') or 0,
                          'name': _('Automatic: the best channel'), 'state': 'needs_template' if recommended.get('needs_template') else 'ok',
                          'needs_template': bool(recommended.get('needs_template')),
                          'reason_text': _('Now: %s', chosen.get('name') or recommended.get('key') or ''),
                          'label': _('Automatic: the best channel (now: %s)', chosen.get('name') or recommended.get('key') or '')})
        for i, row in enumerate(rows, start=1):
            state = row.get('state') if row.get('state') in ('ok', 'needs_template', 'disabled') else 'disabled'
            why = reason_text(self.env, row.get('reason'), row.get('reason_text'))
            label = row.get('name') or row.get('key') or ''
            if row.get('costs_merchant'):
                label = _('%s (charged to your account)', label)
            lines.append({'sequence': i, 'key': row.get('key') or '', 'inbox_id': row.get('inbox_id') or 0,
                          'name': row.get('name') or row.get('key') or '', 'state': state, 'reason_text': why,
                          'needs_template': bool(row.get('needs_template')), 'costs_merchant': bool(row.get('costs_merchant')),
                          'label': label})
        self.channel_ids = [(0, 0, line) for line in lines]
        self.channel_id = self.channel_ids.filtered(lambda l: l.state != 'disabled')[:1]
        self._load_templates()

    def _load_templates(self):
        """Templates only for the WhatsApp numbers that need one now (never asked for on another channel)."""
        inboxes = sorted({line.inbox_id for line in self.channel_ids if line.needs_template and line.inbox_id})
        rows = []
        for inbox in inboxes:
            try:
                answer = self._call('GET', f'/api/v1/hadir/odoo/templates?user={self.env.user.id}&inbox={inbox}')
            except HadirError:
                continue
            for t in answer.get('templates') or []:
                rows.append({'inbox_id': inbox, 'template_id': str(t.get('id')),
                             'label': f"{t.get('name')} ({t.get('language') or ''})"})
        self.template_ids = [(0, 0, row) for row in rows]

    def action_send(self):
        self.ensure_one()
        if not self.env.user.has_group('hadir_chat.group_hadir_send'):
            raise AccessError(_('Sending WhatsApp through Hadir Chat needs the «Hadir Chat: send WhatsApp» group.'))
        if self.paired:
            return self._send_through_pairing()
        # The number on the customer, never one typed in the form.
        to = self.partner_id._hadir_phone()
        if not to:
            raise UserError(_('This customer has no phone number.'))
        inbox = int(icp_get(self.env['ir.config_parameter'].sudo(), 'hadir_chat.inbox_id') or 0)
        if not inbox:
            raise UserError(_('Choose the WhatsApp inbox in Settings → Hadir Chat first.'))
        template = None
        if self.mode == 'template':
            try:
                params = json.loads(self.template_params or '{}')
            except ValueError:
                raise UserError(_('Template parameters must be JSON.')) from None
            template = {'name': self.template_name, 'language': self.template_language or 'ar', 'processed_params': params}
        try:
            client_for(self.env).send_message(inbox_id=inbox, to=to, text=self.text if self.mode == 'text' else None, template=template)
        except HadirError as e:
            raise UserError(_('Hadir Chat did not send it: %s', e)) from None
        if self.res_model and self.res_id:
            self.env[self.res_model].browse(self.res_id).message_post(body=_('WhatsApp sent through Hadir Chat to %s.', to))
        return {'type': 'ir.actions.act_window_close'}

    def _send_through_pairing(self):
        """Contract v5.2: «تلقائي» or the chosen channel; Hadir reads the phone or email from the record's own contact and
        attaches the record's PDF from Odoo's own report; nothing is uploaded from here."""
        line = self.channel_id
        if not line:
            raise UserError(_('Choose where to send it.'))
        record = self.env[self.res_model].browse(self.res_id).exists() if self.res_model and self.res_id else self.partner_id
        body = {'user': self.env.user.id, 'partner': self.partner_id.id, 'idempotency_key': secrets.token_hex(16),
                **self.env['hadir.pairing']._check_send(record)}
        if line.key == AUTO:
            body['channel'] = AUTO
        else:
            body['inbox_id'] = line.inbox_id
        text = (self.text or '').strip()
        if line.needs_template:
            if not self.template_id:
                raise UserError(_('Choose an approved WhatsApp template.'))
            body['template_id'] = self.template_id.template_id
            body['params'] = [v.strip() for v in (self.values_text or '').splitlines() if v.strip()]
        elif not text:
            raise UserError(_('Write the message first.'))
        if text:
            body['content'] = text
        if line.key == 'email' and (self.subject or '').strip():
            body['subject'] = self.subject.strip()
        if self.attach_document and self.can_attach:
            body['document'] = {'model': self.res_model, 'id': self.res_id}
        try:
            self._call('POST', '/api/v1/hadir/odoo/messages', body)
        except HadirError as e:
            raise UserError(self._error_text(e)) from None
        return {'type': 'ir.actions.act_window_close'}

    def _error_text(self, e):
        """The real reason for a refusal, in the user's language (contract v5.2 errors)."""
        given = pick_text(self.env, e.field('reason_text'))
        if given:
            return given
        if e.code == 'channel_unavailable':
            return _('This channel cannot send now: %s', reason_text(self.env, e.field('reason')))
        if e.code == 'no_channel':
            why = [reason_text(self.env, r.get('reason'), r.get('reason_text')) for r in (e.field('reasons') or []) if isinstance(r, dict)]
            return _('No channel can reach this customer now: %s', '; '.join(dict.fromkeys(w for w in why if w)) or '-')
        if e.code == 'plan_locked':
            return reason_text(self.env, 'plan_locked')
        if e.code == 'params_mismatch' and e.details.get('expected') is not None:
            return _('The number of template values is not right (%s needed).', e.details['expected'])
        messages = {
            'needs_template': _("Over 24 hours since the customer's last message: choose an approved template"),
            'window_closed': _('The customer has not written in the last 24 hours: choose a WhatsApp template.'),
            'recipient_not_on_record': _("This email address is not one of the customer's own addresses."),
            'no_email': reason_text(self.env, 'no_email'),
            'recipient_not_proven': _('The PDF goes only to the document\'s own customer: send it without the PDF, or from the customer\'s document.'),
            'template_needs_document_header': _('This template cannot carry the PDF. Choose a template with a document, or send without the PDF.'),
            'opted_out': reason_text(self.env, 'opted_out'),
            'private': _('This contact is private in Hadir Chat.'),
            'invalid_phone': _("The customer's phone number is not valid."),
            'partner_mismatch': _('This customer does not belong to the document.'),
            'not_customer_document': _('Only a confirmed customer document can be sent from Odoo.'),
            'record_not_this_customer': _("This document is not for this conversation's customer."),
            'unavailable': _('Odoo did not answer Hadir Chat in time; try again in a minute.'),
            'system_refused': _('Odoo refused to let Hadir Chat read this document.'),
            'system_changed': _('This database is not the one connected to Hadir Chat. Connect it again with a new code from Hadir Chat.'),
            'document_required': _('This template needs the document: tick «Attach the document (PDF)».'),
            'unknown_user': _('Hadir Chat does not know your user yet: ask an administrator to press «Send my team again».'),
            'not_found': _('Hadir Chat cannot find this customer or document yet; try again in a minute.'),
            'template_not_found': _('The template does not exist or is not approved.'),
            'not_allowed': _('Hadir Chat does not allow this for your account.'),
            'blocked': _('Stopped: ask a Hadir Chat administrator.'),
        }
        if e.status == 429:
            return _('Too many requests to Hadir Chat. Wait a minute and try again.')
        return messages.get(e.code, _('Hadir Chat did not send it (%s).', e.code or e.status))
