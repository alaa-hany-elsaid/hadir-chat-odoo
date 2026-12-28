# -*- coding: utf-8 -*-
import json

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from ..models.hadir_client import HadirError
from ..models.res_config_settings import client_for
from ..params import icp_get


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

    @api.model
    def action_open(self, partner, record):
        return {
            'type': 'ir.actions.act_window', 'res_model': self._name, 'view_mode': 'form', 'target': 'new',
            'name': _('Send WhatsApp'),
            'context': {'default_partner_id': partner.id, 'default_phone': partner._hadir_phone() or '',
                        'default_res_model': record._name, 'default_res_id': record.id},
        }

    def action_send(self):
        self.ensure_one()
        if not self.env.user.has_group('hadir_chat.group_hadir_send'):
            raise AccessError(_('Sending WhatsApp through Hadir Chat needs the «Hadir Chat: send WhatsApp» group.'))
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
