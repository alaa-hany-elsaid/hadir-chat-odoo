# -*- coding: utf-8 -*-
import json
import secrets

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from ..models.hadir_client import HadirError
from ..models.res_config_settings import client_for
from ..params import icp_get


DOC_MODELS = ('account.move', 'sale.order', 'stock.picking')


class HadirSendMessage(models.TransientModel):
    """«إرسال واتساب»: a message or an approved WhatsApp template, through Hadir Chat."""

    _name = 'hadir.send.message'
    _description = 'Send a WhatsApp message through Hadir Chat'

    partner_id = fields.Many2one('res.partner', required=True, readonly=True)
    phone = fields.Char(readonly=True, help="The customer's own number in Odoo; it cannot be changed here.")
    res_model = fields.Char(readonly=True)
    res_id = fields.Integer(readonly=True)
    mode = fields.Selection([('text', 'Message'), ('template', 'WhatsApp template')], default='text', required=True)
    text = fields.Text()
    template_name = fields.Char()
    template_language = fields.Char(default='ar')
    template_params = fields.Text(default='{}', help='JSON, e.g. {"1": "S00042"}')
    # Connected with the code (contract R10): the channel and template come from Hadir Chat, the PDF from Odoo itself.
    paired = fields.Boolean(compute='_compute_paired')
    send_option = fields.Selection(selection='_send_options', string='Send',
                                   default=lambda self: next(iter(self._send_options()), (False,))[0])
    send_is_template = fields.Boolean(compute='_compute_send_is_template')
    values_text = fields.Text(string='Values', help='One per line, in order: {{1}}, {{2}}, ...')
    attach_document = fields.Boolean(string='Attach the document (PDF)', default=lambda self: self.env.context.get('default_res_model') in DOC_MODELS)

    @api.depends('send_option')
    def _compute_send_is_template(self):
        # The view cannot call string methods: the browser evaluates it.
        for rec in self:
            rec.send_is_template = bool(rec.send_option) and not rec.send_option.endswith('|')

    def _compute_paired(self):
        paired = self.env['hadir.pairing'].sudo()._is_paired()
        for rec in self:
            rec.paired = paired

    @api.model
    def _send_options(self):
        """«Channel · message» and «Channel · template (language)» for the channels this user may send from."""
        pairing = self.env['hadir.pairing'].sudo()
        if not pairing._is_paired():
            return []
        try:
            inboxes = pairing._client().request('GET', f'/api/v1/hadir/odoo/inboxes?user={self.env.user.id}').get('inboxes') or []
            out = []
            for inbox in inboxes:
                name = inbox.get('name') or str(inbox.get('id'))
                out.append((f"{inbox.get('id')}|", _('%s · message', name)))
                templates = pairing._client().request('GET', f"/api/v1/hadir/odoo/templates?user={self.env.user.id}&inbox={inbox.get('id')}")
                for t in templates.get('templates') or []:
                    out.append((f"{inbox.get('id')}|{t.get('id')}", f"{name} · {t.get('name')} ({t.get('language') or ''})"))
            return out
        except HadirError:
            return []

    @api.model
    def action_open(self, partner, record):
        return {
            'type': 'ir.actions.act_window', 'res_model': self._name, 'view_mode': 'form', 'target': 'new',
            'name': _('Send WhatsApp'),
            'context': {'default_partner_id': (record.partner_id.id if 'partner_id' in record._fields and record.partner_id else partner.id),
                        'default_phone': partner._hadir_phone() or '',
                        'default_res_model': record._name, 'default_res_id': record.id},
        }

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
        """Contract R10: Hadir uses the customer's open conversation or opens one, reads the phone from the record's own
        contact, and attaches the record's PDF from Odoo's own report; nothing is uploaded from here."""
        if not self.send_option:
            raise UserError(_('Choose what to send.'))
        inbox_id, template_id = self.send_option.split('|', 1)
        record = self.env[self.res_model].browse(self.res_id).exists() if self.res_model and self.res_id else self.partner_id
        body = {'user': self.env.user.id, 'inbox_id': int(inbox_id), 'partner': self.partner_id.id,
                'idempotency_key': secrets.token_hex(16), **self.env['hadir.pairing']._check_send(record)}
        if template_id:
            body['template_id'] = template_id
            body['params'] = [v.strip() for v in (self.values_text or '').splitlines() if v.strip()]
        else:
            if not (self.text or '').strip():
                raise UserError(_('Write the message first.'))
            body['content'] = self.text.strip()
        if self.attach_document and self.res_model in DOC_MODELS and self.res_id:
            body['document'] = {'model': self.res_model, 'id': self.res_id}
        messages = {
            'window_closed': _('The customer has not written in the last 24 hours: choose a WhatsApp template.'),
            'template_needs_document_header': _('This template cannot carry the PDF. Choose a template with a document, or send without the PDF.'),
            'opted_out': _('This customer asked not to receive messages.'),
            'private': _('This contact is private in Hadir Chat.'),
            'invalid_phone': _('The customer\'s phone number is not valid.'),
            'partner_mismatch': _('This customer does not belong to the document.'),
            'not_customer_document': _('Only a confirmed customer document can be sent from Odoo.'),
            'record_not_this_customer': _('This document is not for this conversation\'s customer.'),
                    'unavailable': _('Odoo did not answer Hadir Chat in time; try again in a minute.'),
            'system_refused': _('Odoo refused to let Hadir Chat read this document.'),
            'system_changed': _('This database is not the one connected to Hadir Chat. Connect it again with a new code from Hadir Chat.'),
            'document_required': _('This template needs the document: tick «Attach the document (PDF)».'),
                    'unknown_user': _('Hadir Chat does not know your user yet: ask an administrator to press «Send my team again».'),
                    'not_found': _('Hadir Chat cannot find this customer or document yet; try again in a minute.'),
                    'params_mismatch': _('The number of template values is not right.'),
                    'template_not_found': _('The template does not exist or is not approved.'),
            'not_allowed': _('Hadir Chat does not allow this for your account.'),
            'blocked': _('Stopped: ask a Hadir Chat administrator.'),
        }
        try:
            self.env['hadir.pairing'].sudo()._client().request('POST', '/api/v1/hadir/odoo/messages', body)
        except HadirError as e:
            if e.code == 'params_mismatch' and e.details.get('expected') is not None:
                raise UserError(_('The number of template values is not right (%s needed).', e.details['expected'])) from None
            raise UserError(messages.get(e.code, _('Hadir Chat did not send it (%s).', e.code or e.status))) from None
        return {'type': 'ir.actions.act_window_close'}
