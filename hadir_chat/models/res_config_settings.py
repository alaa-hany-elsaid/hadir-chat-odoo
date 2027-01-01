# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import config

from .hadir_client import HadirClient, HadirError, hadir_base
from ..params import icp_get


def _admin(env):
    if not env.user.has_group('base.group_system'):
        raise AccessError(_('Only an administrator can change the Hadir Chat connection.'))


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    hadir_api_key = fields.Char(string='Hadir Chat API key', config_parameter='hadir_chat.api_key')
    hadir_signing_secret = fields.Char(string='Signing secret', config_parameter='hadir_chat.signing_secret')
    # Text, not a number: an Integer settings field shows 0 when nothing is set (owner, RTL review 2026-12-29).
    hadir_default_inbox_id = fields.Char(string='WhatsApp inbox ID', config_parameter='hadir_chat.inbox_id')
    hadir_sync_contacts = fields.Boolean(string='Send customers to Hadir Chat', compute='_compute_hadir_sync_contacts',
                                         inverse='_inverse_hadir_sync_contacts')
    hadir_show_advanced = fields.Boolean(string='Show advanced options')
    hadir_widget_note = fields.Char(compute='_compute_hadir_widget_note')

    def _compute_hadir_widget_note(self):
        pairing = self.env['hadir.pairing'].sudo()
        note = 'شغّلناه من حاضر (تشغيل الموصى به)' if pairing._param('widget_recommended_applied') and not pairing._param('widget_set_by_hand') else False
        for rec in self:
            rec.hadir_widget_note = note

    def set_values(self):
        pairing = self.env['hadir.pairing'].sudo()
        before = icp_get(self.env['ir.config_parameter'].sudo(), 'hadir_chat.widget_enabled') in ('True', '1', True)
        super().set_values()
        if bool(self.hadir_widget_enabled) != before:
            # Set by hand: from now on Hadir's recommended button never changes it.
            pairing._set('widget_set_by_hand', '1')
    hadir_widget_channel_count = fields.Integer(compute='_compute_hadir_widget_channel_count')

    @api.constrains('hadir_default_inbox_id')
    def _check_hadir_default_inbox_id(self):
        for rec in self:
            if rec.hadir_default_inbox_id and not rec.hadir_default_inbox_id.strip().isdigit():
                raise ValidationError(_('The WhatsApp channel number is digits only, as Hadir Chat shows it.'))

    def _compute_hadir_sync_contacts(self):
        on = self.env['hadir.pairing'].sudo()._sync_contacts_on()
        for rec in self:
            rec.hadir_sync_contacts = on

    def _inverse_hadir_sync_contacts(self):
        for rec in self:
            self.env['hadir.pairing'].sudo()._set('sync_contacts', 'True' if rec.hadir_sync_contacts else 'False')

    def _compute_hadir_widget_channel_count(self):
        count = len(self._hadir_widget_channels())
        for rec in self:
            rec.hadir_widget_channel_count = count
    # Live chat and «إشعار المبيعات» on the Odoo website (owner item 5; contract R9). All OFF by default; the part that
    # puts the script on the pages is the hadir_chat_website module (installed by itself with Website).
    hadir_widget_enabled = fields.Boolean(string='Hadir Chat live chat on the website', config_parameter='hadir_chat.widget_enabled')
    hadir_widget_inbox = fields.Selection(selection='_hadir_widget_channels', string='Website channel',
                                          config_parameter='hadir_chat.widget_inbox_id')
    hadir_widget_hide_on_phones = fields.Boolean(string='Hide the chat on phones', config_parameter='hadir_chat.widget_hide_on_phones')
    hadir_widget_include = fields.Char(string='Only on these pages', config_parameter='hadir_chat.widget_include',
                                       help='Comma-separated paths, e.g. /shop, /contactus. Empty: every page.')
    hadir_widget_exclude = fields.Char(string='Never on these pages', config_parameter='hadir_chat.widget_exclude',
                                       help='Comma-separated paths, e.g. /my, /web.')

    def _hadir_widget_channels(self):
        try:
            config_ = self.env['hadir.pairing'].sudo()._website_config()
        except Exception:  # noqa: BLE001 -- unpaired or Hadir unreachable: no channel to pick yet
            return []
        return [(str(c.get('inbox_id')), c.get('name') or str(c.get('inbox_id'))) for c in (config_ or {}).get('channels') or []]

    hadir_pairing_code = fields.Char(string='Pairing code', help='HOP-… from Hadir Chat: «الإعدادات ← خيارات الربط ← Odoo ← ربط وحدة حاضر». 30 minutes, once.')
    hadir_paired = fields.Boolean(string='Paired with Hadir Chat', compute='_compute_hadir_paired')

    hadir_lost_note = fields.Char(compute='_compute_hadir_paired')

    def _compute_hadir_paired(self):
        pairing = self.env['hadir.pairing'].sudo()
        paired = pairing._is_paired()
        reason = False if paired else pairing._param('lost_reason')
        notes = {'unknown_pairing': _('No longer connected to Hadir Chat — connect again.'),
                 'system_changed': _('This database is not the one connected to Hadir Chat. Connect it again with a new code from Hadir Chat.')}
        for rec in self:
            rec.hadir_paired = paired
            rec.hadir_lost_note = notes.get(reason) if reason else False

    def action_hadir_pair(self):
        self.ensure_one()
        _admin(self.env)
        account = self.env['hadir.pairing']._action_pair(self.hadir_pairing_code)
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'type': 'success', 'title': _('Paired with Hadir Chat'), 'message': account.get('name') or '', 'sticky': False,
                       'next': {'type': 'ir.actions.client', 'tag': 'reload'}},
        }

    def action_hadir_unpair(self):
        self.ensure_one()
        _admin(self.env)
        self.env['hadir.pairing']._action_unpair()
        return {'type': 'ir.actions.client', 'tag': 'reload'}

    def action_hadir_sync_members(self):
        self.ensure_one()
        _admin(self.env)
        self.env['hadir.pairing']._request_members_sync()
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'type': 'success', 'title': _('Sending your team to Hadir Chat'),
                           'message': _('Hadir Chat shows which employee answered from Odoo.'), 'sticky': False}}

    def action_hadir_import_customers(self):
        self.ensure_one()
        _admin(self.env)
        count = self.env['hadir.pairing']._start_customer_import()
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'type': 'success', 'sticky': False, 'title': _('Sending existing customers'),
                           'message': _('%s customers are being sent to Hadir Chat in the background.', count)}}

    def action_hadir_test_connection(self):
        self.ensure_one()
        _admin(self.env)
        try:
            answer = HadirClient(self.hadir_api_key, self.hadir_signing_secret, api_base()).ping()
        except HadirError as e:
            raise UserError(_('Hadir Chat refused the connection: %s', e)) from None
        workspace = (answer.get('account') or {}).get('name') or ''
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'type': 'success', 'title': _('Connected to Hadir Chat'), 'message': workspace, 'sticky': False},
        }


def api_base():
    """The public API under Hadir's own https address only; a test address only from
    the server's configuration file."""
    return hadir_base(None, config.get('hadir_chat_engine_url'), '/api/v1/hadir')


def client_for(env):
    params = env['ir.config_parameter'].sudo()
    return HadirClient(icp_get(params, 'hadir_chat.api_key'), icp_get(params, 'hadir_chat.signing_secret'), api_base())
