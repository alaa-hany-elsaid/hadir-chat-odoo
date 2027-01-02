# -*- coding: utf-8 -*-
"""Pairing with Hadir Chat and everything that follows it.

One pairing per database. Parameters (ir.config_parameter, system only):
  hadir_chat.pairing_id, hadir_chat.pairing_secret, hadir_chat.events_url,
  hadir_chat.ai_user_id, hadir_chat.bot_user_id, hadir_chat.contact_retry

Security: every method here starts with an underscore, so no Odoo user
can call it remotely; pairing, disconnecting and pushing employees also check for a system
administrator inside. Hadir runs only at its own https address (or the test address in the
server's configuration file, `hadir_chat_engine_url`), never one given as an argument. Employee
no per-employee keys (contract v4.1): staff access is Hadir Chat's own permissions. Keys are revoked whatever Hadir answers, on
disconnect and on uninstall.
"""
import inspect
import json
import hmac
import hashlib
import logging
import threading
from datetime import timedelta
from urllib.parse import quote

import psycopg2

from odoo import _, api, fields, models, release
from odoo.exceptions import AccessError, UserError
from odoo.tools import config

from .hadir_client import HINT_TIMEOUT, HadirError, PairedClient, hadir_base, pair
from .hadir_channels import reason_text
from ..params import icp_get, icp_set

_logger = logging.getLogger(__name__)

KEY_DAYS = 90            # Odoo keys last at most three months
ROTATE_BEFORE = 7        # mint a new key 7 days before expiry, or at 80 % of its life
MAX_CONTACT_TRIES = 8
# Contract v4.1 §3: mapping only says who a reply sent from Odoo is attributed to; it grants nothing.
LINK_STATES = ('mapped', 'unmapped', 'blocked')
MEMBERS_PER_CALL = 500
EVENTS_PER_CALL = 100
AI_LOGIN = 'hadir.ai'
BOT_LOGIN = 'hadir.bot'


def hadir_time(iso, tz, date_only=False):
    """dd/mm/yyyy hh:mm of an ISO 8601 time in the zone `tz` (no seconds); the text as is if it is not a time."""
    if not iso:
        return ''
    try:
        from datetime import datetime, timezone
        import pytz
        moment = datetime.fromisoformat(str(iso).replace('Z', '+00:00'))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return moment.astimezone(pytz.timezone(tz or 'UTC')).strftime('%d/%m/%Y' if date_only else '%d/%m/%Y %H:%M')
    except (ValueError, TypeError, pytz.UnknownTimeZoneError):
        return str(iso)


class HadirMemberKey(models.Model):
    """The API key the module minted for one Odoo user and pushed to Hadir Chat."""

    _name = 'hadir.member.key'
    _description = 'Hadir Chat key of one Odoo user'

    user_id = fields.Many2one('res.users', required=True, ondelete='cascade', index=True)
    role = fields.Selection([('member', 'Employee'), ('ai', 'Hadir AI (read only)'), ('automation', 'Hadir automation')], required=True, default='member')
    apikey_id = fields.Integer(help='res.users.apikeys id, revoked when replaced')
    expires_at = fields.Datetime(required=True)
    status = fields.Selection([('stored', 'Stored in Hadir'), ('not_linked', 'Not linked in Hadir'), ('pending', 'Pending')], default='pending')


def _safe(e):
    """What a log line may hold: the status and code only, never a message that could echo personal data."""
    if isinstance(e, HadirError):
        return f'HTTP {e.status} {e.code or ""}'.strip()
    return type(e).__name__


def engine_url():
    return hadir_base(None, config.get('hadir_chat_engine_url'))


class HadirPairing(models.AbstractModel):
    _name = 'hadir.pairing'
    _description = 'Hadir Chat pairing'

    @api.model
    def _check_admin(self):
        # Cron (root) and the signed engine call run as superuser; a person must be a system administrator.
        if not (self.env.su or self.env.user._is_superuser() or self.env.user.has_group('base.group_system')):
            raise AccessError(_('Only an administrator can manage the Hadir Chat pairing.'))

    # ---------------------------------------------------------------- state
    @api.model
    def _param(self, key, default=None):
        return icp_get(self.env['ir.config_parameter'].sudo(), f'hadir_chat.{key}', default)

    @api.model
    def _set(self, key, value):
        icp_set(self.env['ir.config_parameter'].sudo(), f'hadir_chat.{key}', value)

    @api.model
    def _client(self):
        return PairedClient(engine_url(), self._param('pairing_id'), self._param('pairing_secret'))

    @api.model
    def _is_paired(self):
        return bool(self._param('pairing_id') and self._param('pairing_secret'))

    # ---------------------------------------------------------------- facts sent
    @api.model
    def _installed_modules(self):
        return self.env['ir.module.module'].sudo().search([('state', '=', 'installed')]).mapped('name')

    @api.model
    def _module_version(self):
        mod = self.env['ir.module.module'].sudo().search([('name', '=', 'hadir_chat')], limit=1)
        return mod.latest_version or mod.installed_version or ''

    @api.model
    def _mcp(self):
        base = icp_get(self.env['ir.config_parameter'].sudo(), 'web.base.url', '').rstrip('/')
        return {'url': f'{base}/hadir/mcp', 'protocol': '2025-06-18'} if base else None

    # ---------------------------------------------------------------- technical users
    @api.model
    def _technical_user(self, login, name, groups, param):
        """The module's own user, recorded by id. A login the module did not create (someone
        registered `hadir.ai` first, say) is refused, never taken over."""
        Users = self.env['res.users'].sudo().with_context(no_reset_password=True, active_test=False)
        group_ids = [g.id for g in groups if g]
        # Odoo 19 renamed res.users.groups_id to group_ids.
        field = 'group_ids' if 'group_ids' in Users._fields else 'groups_id'
        known = Users.browse(int(self._param(param) or 0)).exists()
        taken = Users.search([('login', '=', login)], limit=1)
        if taken and taken != known:
            raise UserError(_('An Odoo user with the login %s already exists and was not made by this module. '
                              'Rename or remove it, then pair again.', login))
        # Every company of the database (contract: one pairing covers all of them): a technical user in one company
        # only is refused the other companies' invoices by Odoo's multi-company rules (found 2026-12-29, invoice 46).
        companies = self.env['res.company'].sudo().search([])
        company_vals = {'company_ids': [(6, 0, companies.ids)]}
        if known:
            known.write({field: [(6, 0, group_ids)], 'active': True, **company_vals})
            return known
        user = Users.create({'login': login, 'name': name, field: [(6, 0, group_ids)], **company_vals,
                             'company_id': self.env.company.id if self.env.company in companies else companies[:1].id})
        self._set(param, str(user.id))
        return user

    @api.model
    def _ai_user(self):
        # A portal-type user with «Hadir AI: read only» only: read ACLs and record rules on the
        # the listed models, customer invoices only, no internal user rights.
        ref = self.env.ref
        return self._technical_user(AI_LOGIN, 'حاضر AI', [ref('base.group_portal'), ref('hadir_chat.group_hadir_ai_read')], 'ai_user_id')

    @api.model
    def _bot_user(self):
        ref = self.env.ref
        groups = [ref('base.group_user')]
        # Reads for the engine's background work; accounting writes only by feature (_apply_automation_rights).
        for xmlid in ('sales_team.group_sale_salesman_all_leads', 'stock.group_stock_user', 'account.group_account_readonly',
                      'hadir_chat.group_hadir_automation'):
            groups.append(ref(xmlid, raise_if_not_found=False))
        return self._technical_user(BOT_LOGIN, 'Hadir Chat', groups, 'bot_user_id')

    @api.model
    def _technical_companies(self):
        """From the heartbeat: a company added after pairing is covered too, and the bot keeps its groups."""
        companies = self.env['res.company'].sudo().search([])
        for user in self.env['res.users'].sudo().browse(self._technical_ids()).exists():
            if set(companies.ids) - set(user.company_ids.ids):
                user.write({'company_ids': [(6, 0, companies.ids)]})
        # A bot made before 0.3.0 gets «Hadir Automation» (payment reads) once.
        bot = self.env['res.users'].sudo().browse(int(self._param('bot_user_id') or 0)).exists()
        group = self.env.ref('hadir_chat.group_hadir_automation', raise_if_not_found=False)
        key = 'group_ids' if 'group_ids' in bot._fields else 'groups_id'
        if bot and group and group not in bot[key]:
            bot.write({key: [(4, group.id)]})

    @api.model
    def _technical_ids(self):
        return [int(self._param(p) or 0) for p in ('ai_user_id', 'bot_user_id')]

    # ---------------------------------------------------------------- keys
    @api.model
    def _mint(self, user, role):
        """A new rpc key for `user`; returns (key, expires_at, apikey_id). Odoo 18 signature."""
        expires = fields.Datetime.now() + timedelta(days=KEY_DAYS)
        Keys = self.env['res.users.apikeys'].with_user(user).sudo()
        # The expiry argument exists from Odoo 18 (found by the 16-20 matrix: 17 has _generate(scope, name) only);
        # without it the key has no expiry and the module still renews it on the same schedule.
        if len(inspect.signature(Keys._generate).parameters) >= 3:
            key = Keys._generate('rpc', f'Hadir Chat ({role})', expires)
        else:
            key = Keys._generate('rpc', f'Hadir Chat ({role})')
        apikey = self.env['res.users.apikeys'].sudo().search([('user_id', '=', user.id)], order='id desc', limit=1)
        return key, expires, apikey.id

    @api.model
    def _revoke(self, apikey_id):
        if apikey_id:
            apikey = self.env['res.users.apikeys'].sudo().browse(apikey_id).exists()
            if apikey:
                apikey._remove()

    @api.model
    def _due(self, record):
        if not record or not record.expires_at:
            return True
        life_left = record.expires_at - fields.Datetime.now()
        return life_left <= timedelta(days=ROTATE_BEFORE) or life_left <= timedelta(days=KEY_DAYS * 0.2)

    @api.model
    def _commit_for_hadir(self):
        """Commit before Hadir calls back into this database (never inside Odoo's test runner,
        whose cursor may not commit)."""
        import odoo.modules.module as odoo_module
        if getattr(odoo_module, 'current_test', None) or getattr(threading.current_thread(), 'testing', False):
            return
        self.env.cr.commit()

    # What this module can do (Session 4, module freeze 2026-12-30): the engine never asks an older module for it.
    CAPABILITIES = ('payment_hints_v2', 'due_hints', 'bank_payments', 'record_payment_v2', 'money_methods')

    @api.model
    def _features(self):
        """Installed apps the engine needs to know about (M2): Point of Sale, Loyalty (coupons), Delivery (carriers)."""
        Module = self.env['ir.module.module'].sudo()
        installed = set(Module.search([('state', '=', 'installed'), ('name', 'in', ('point_of_sale', 'loyalty', 'delivery', 'stock_delivery'))]).mapped('name'))
        return {'pos': 'point_of_sale' in installed, 'loyalty': 'loyalty' in installed,
                'delivery': bool({'delivery', 'stock_delivery'} & installed)}

    @api.model
    def _time_zone(self):
        """The administrator's time zone, else the company partner's, else UTC: Odoo keeps dates in UTC
        and has no site-wide zone, so this is the one people in this database read times in."""
        admin = self.env.ref('base.user_admin', raise_if_not_found=False)
        return (admin and admin.tz) or self.env.company.partner_id.tz or 'UTC'

    @api.model
    def _companies(self):
        return [{'id': c.id, 'name': c.name, 'currency': c.currency_id.name} for c in self.env['res.company'].sudo().search([])]

    # ---------------------------------------------------------------- pairing
    @api.model
    def _action_pair(self, code):
        self._check_admin()
        code = (code or '').strip().upper()
        if not code.startswith('HOP-'):
            raise UserError(_('Paste the pairing code from Hadir Chat («الإعدادات ← خيارات الربط ← Odoo ← ربط وحدة حاضر»).'))
        base = engine_url()
        ai, bot = self._ai_user(), self._bot_user()
        ai_key, ai_exp, ai_id = self._mint(ai, 'ai')
        bot_key, bot_exp, bot_id = self._mint(bot, 'automation')
        company = self.env.company
        payload = {
            'code': code,
            'base_url': icp_get(self.env['ir.config_parameter'].sudo(), 'web.base.url', ''),
            **self._database_identity(),
            'version': release.major_version,
            'module_version': self._module_version(),
            'modules': self._installed_modules(),
            'company': {'name': company.name, 'currency': company.currency_id.name},
            'companies': self._companies(),
            'time_zone': self._time_zone(),
            'credentials': {
                'ai': {'login': ai.login, 'key': ai_key, 'expires_at': ai_exp.isoformat() + 'Z'},
                'automation': {'login': bot.login, 'key': bot_key, 'expires_at': bot_exp.isoformat() + 'Z'},
            },
        }
        if self._mcp():
            payload['mcp'] = self._mcp()
        # Hadir signs in with these keys while this request is still open: the technical users
        # and their keys must be committed first, or Odoo's other transaction cannot see them
        # and every pairing ends in «could not sign in».
        self._commit_for_hadir()
        try:
            answer = pair(base, payload)
        except HadirError as e:
            self._revoke(ai_id)
            self._revoke(bot_id)
            self._commit_for_hadir()
            messages = {'code_invalid': _('The code is unknown, expired or already used. Make a new one in Hadir Chat.'),
                        'not_available': _('Odoo is not available on this Hadir Chat workspace yet.'),
                        'credentials_refused': _('Hadir Chat could not sign in with the keys this module made.')}
            raise UserError(messages.get(e.code, _('Hadir Chat refused the pairing: %s', e))) from None
        old = [self._param('pairing_id')]
        self._set('lost_reason', False)
        self._set('pairing_id', answer.get('pairing_id'))
        self._set('pairing_secret', answer.get('secret'))
        self._set('events_url', answer.get('events_url'))
        Store = self.env['hadir.member.key'].sudo()
        for user, role, key_id, exp in ((ai, 'ai', ai_id, ai_exp), (bot, 'automation', bot_id, bot_exp)):
            for prev in Store.search([('role', '=', role)]):
                self._revoke(prev.apikey_id)
                prev.unlink()
            Store.create({'user_id': user.id, 'role': role, 'apikey_id': key_id, 'expires_at': exp, 'status': 'stored'})
        _logger.info('Hadir Chat paired (replaces %s)', old[0] or 'nothing')
        # The pairing is kept before anything else is sent; employees follow in the background,
        # so a slow or failing member call never undoes or blocks the pairing.
        self._request_members_sync()
        # Zero setup (owner 12-29): customers flow to Hadir by themselves, existing ones first.
        if self._param('sync_contacts') in (None, False, ''):
            self._set('sync_contacts', 'True')
        self._set('import_cursor', '0')
        self._commit_for_hadir()
        # Owner, 2026-12-31: the merchant's first payment never waits for the first heartbeat. The rights come as the
        # last step of pairing (in the answer when Hadir sends them, else one heartbeat now); a failure here is logged
        # and the heartbeat cron brings them a few minutes later.
        try:
            if 'rights' in answer:
                self._apply_automation_rights(answer.get('rights') or [])
            else:
                self._cron_heartbeat(members=False)
            self._set('rights_refreshed_at', str(int(fields.Datetime.now().timestamp())))
            self._commit_for_hadir()
        except Exception as e:  # noqa: BLE001 -- logged; the cron retries
            _logger.warning('Hadir Chat paired; the rights come with the next heartbeat: %s', _safe(e))
        return answer.get('account') or {}

    @api.model
    def _refresh_rights_once(self):
        """On a call refused for a right Hadir has not listed yet: one heartbeat to fetch the rights, at most once a
        minute, so a merchant's first payment after pairing is not refused. True when it asked Hadir."""
        now = int(fields.Datetime.now().timestamp())
        if now - int(self._param('rights_refreshed_at') or 0) < 60:
            return False
        self._set('rights_refreshed_at', str(now))
        try:
            self._cron_heartbeat(members=False)
        except Exception as e:  # noqa: BLE001 -- logged; the refusal stands
            _logger.warning('Hadir Chat could not refresh its rights: %s', _safe(e))
            return False
        return True

    @api.model
    def _sync_contacts_on(self):
        """On by default once connected; off only if an administrator turned it off."""
        return self._is_paired() and self._param('sync_contacts') not in ('False', '0')

    @api.model
    def _store_engine_settings(self, values):
        """The settings an administrator chose in Hadir (contract v3 §6), from the heartbeat or settings_changed."""
        if isinstance(values, dict):
            self._set('engine_settings', json.dumps(values, ensure_ascii=False, sort_keys=True))

    @api.model
    def _apply_widget_recommended(self, values):
        """Hadir's «تشغيل الموصى به» (settings.widget_recommended): switches the website chat on once, unless an
        administrator already set it by hand; a later false never turns it off."""
        if not (isinstance(values, dict) and values.get('widget_recommended')):
            return
        if self._param('widget_set_by_hand') or self._param('widget_recommended_applied'):
            return
        self._set('widget_enabled', 'True')
        self._set('widget_recommended_applied', '1')

    @api.model
    def _engine_setting(self, key, default=None):
        try:
            return (json.loads(self._param('engine_settings') or '{}')).get(key, default)
        except ValueError:
            return default

    @api.model
    def _read_member_states(self):
        """Heartbeat said members_changed: GET members/status?since= and store each employee's link state."""
        since = self._param('members_synced_at') or ''
        if since and 'T' not in since:  # stored by 0.3.0 before this fix as an Odoo datetime string
            since = since.replace(' ', 'T') + 'Z'
        answer = self._client().request('GET', '/api/v1/hadir/odoo/members/status' + (f'?since={quote(since)}' if since else ''))
        Users = self.env['res.users'].sudo().with_context(active_test=False)
        for row in answer.get('members') or []:
            user = Users.browse(int(row.get('external_user_id') or 0)).exists()
            if not user:
                continue
            user.hadir_link_state = row.get('status') if row.get('status') in LINK_STATES else 'unmapped'
            user.hadir_pending_admin = bool(row.get('pending_admin_confirmation'))
        self._set('members_synced_at', fields.Datetime.now().strftime('%Y-%m-%dT%H:%M:%SZ'))

    # Contract v4 §E9: the automation user's rights by feature. It is never given Billing (E1 check, 2026-12-30): invoices
    # and payments go through hadir_money's methods, each behind its right group; a Billing grant left by an older
    # version is taken back on the next heartbeat.
    RIGHT_GROUPS = ('order_mark_paid', 'cod_answer', 'payment_record', 'payment_cancel_own', 'bank_payments', 'coupon_create',
                    'order_address_edit', 'tracking_read', 'pos_read', 'accounting_read', 'reminder_note')

    @api.model
    def _apply_automation_rights(self, rights):
        bot = self.env['res.users'].sudo().browse(int(self._param('bot_user_id') or 0)).exists()
        billing = self.env.ref('account.group_account_invoice', raise_if_not_found=False)
        readonly = self.env.ref('account.group_account_readonly', raise_if_not_found=False)
        if not bot or not billing:
            return
        key = 'group_ids' if 'group_ids' in bot._fields else 'groups_id'
        ops = [(3, billing.id)]
        if readonly:
            ops.append((4, readonly.id))
        # One group per listed right (module freeze 2026-12-30): added while listed, removed when gone.
        listed = set(rights or [])
        for right in self.RIGHT_GROUPS:
            group = self.env.ref(f'hadir_chat.group_hadir_right_{right}', raise_if_not_found=False)
            if group:
                ops.append((4, group.id) if right in listed else (3, group.id))
        bot.write({key: ops})
        self._set('rights', ','.join(sorted(listed)))

    # ---------------------------------------------------------------- website widget (owner item 5, contract R9)
    @api.model
    def _website_config(self, inbox_id=None):
        """Hadir's signed website config, kept for its ttl (300 s). With an inbox: also that channel's website token and
        identity secret; the secret is kept in a system parameter only and never reaches a page or a log."""
        key = f'website_config:{inbox_id or ""}'
        cached = self._param(key)
        if cached:
            try:
                data = json.loads(cached)
                if fields.Datetime.now().timestamp() - data.get('_at', 0) < min(int(data.get('ttl') or 300), 300):
                    return data
            except ValueError:
                pass
        if not self._is_paired():
            return {}
        path = '/api/v1/hadir/odoo/website_config' + (f'?inbox_id={int(inbox_id)}' if inbox_id else '')
        data = self._client().get_signed_answer(path)
        widget = data.get('widget') or {}
        if inbox_id and widget.get('identity_secret'):
            self._set_cached('widget_identity_secret', widget['identity_secret'])
        widget.pop('identity_secret', None)
        data['_at'] = fields.Datetime.now().timestamp()
        self._set_cached(key, json.dumps(data))
        return data

    @api.model
    def _set_cached(self, key, value):
        """A cached answer, stored once: two requests that fetch it at the same moment (the settings page asks twice)
        both insert the same new system parameter, and the second hit its unique key and aborted the whole request
        («Oops! Something went wrong» right after pairing, found on Odoo 20). The one that lost keeps the other's copy."""
        try:
            with self.env.cr.savepoint():
                self._set(key, value)
        except psycopg2.IntegrityError:
            _logger.info('Hadir Chat: %s was stored by another request at the same moment; kept that copy.', key)

    @api.model
    def _widget_page_data(self, path, lang, user, partner=None, product=None):
        """What one website page needs to start the chat, or None: off, unpaired, not on the plan, or this page left out.
        A signed-in portal or website user gets name, email and the identifier hash signed HERE with the channel's
        identity secret; a visitor gets nothing personal."""
        params = self.env['ir.config_parameter'].sudo()
        if icp_get(params, 'hadir_chat.widget_enabled') not in ('True', '1', True) or not self._is_paired():
            return None
        inbox_id = icp_get(params, 'hadir_chat.widget_inbox_id')
        if not inbox_id:
            # Zero setup: the only website channel is used by itself.
            try:
                channels = (self._website_config() or {}).get('channels') or []
            except HadirError:
                return None
            if len(channels) != 1:
                return None
            inbox_id = channels[0].get('inbox_id')
        def paths(name):
            return [p.strip() for p in (icp_get(params, name) or '').split(',') if p.strip().startswith('/')]
        include, exclude = paths('hadir_chat.widget_include'), paths('hadir_chat.widget_exclude')
        if include and not any(path == p or path.startswith(p.rstrip('/') + '/') for p in include):
            return None
        if any(path == p or path.startswith(p.rstrip('/') + '/') for p in exclude):
            return None
        try:
            data = self._website_config(inbox_id)
        except HadirError:
            return None
        widget = data.get('widget') or {}
        base_url, sdk_path = data.get('base_url') or '', data.get('sdk_path') or '/packs/js/sdk.js'
        if not (widget.get('website_token') and base_url.startswith('https://') and sdk_path.startswith('/')) or not (data.get('plan') or {}).get('widget', True):
            return None
        page = {'baseUrl': base_url, 'sdkPath': sdk_path, 'websiteToken': widget['website_token'],
                'locale': 'ar' if (lang or '').startswith('ar') else 'en', 'dir': 'rtl' if (lang or '').startswith('ar') else 'ltr',
                'showOnMobile': icp_get(params, 'hadir_chat.widget_hide_on_phones') not in ('True', '1', True),
                'source': 'odoo', 'context': {}}
        if product:
            page['context'] = {'product_id': product.id, 'product_name': product.display_name}
        # Who the visitor is never goes in the page (a cached page would carry it to the next visitor): the chat asks
        # this site's own uncached route after every page load (contract v6, owner 2027-01-02).
        page['identityUrl'] = '/hadir_chat/identity'
        return page

    @api.model
    def _widget_identity(self, user):
        """A signed-in portal / website user as contract v6's store customer: «odoo:<database>:<company>:<person>» (v6.8), signed HERE
        with the channel's identity secret (never sent to the browser). None for a visitor, or while the chat is off.
        Name and email are for the team only; no phone number."""
        params = self.env['ir.config_parameter'].sudo()
        if icp_get(params, 'hadir_chat.widget_enabled') not in ('True', '1', True) or not self._is_paired():
            return None
        secret = self._param('widget_identity_secret')
        if not user or user._is_public() or not secret:
            return None
        person = user.partner_id
        company = person.commercial_partner_id or person
        # Contract v6.8: odoo:<database>:<company>:<person>, each part percent-encoded on its own (RFC 3986), so two
        # databases, and two people of one company, never share an identity.
        identifier = 'odoo:' + ':'.join(quote(str(part), safe='') for part in (self.env.cr.dbname, company.id, person.id))
        return {'identifier': identifier,
                'identifier_hash': hmac.new(secret.encode(), identifier.encode(), hashlib.sha256).hexdigest(),
                'name': user.partner_id.name or '', 'email': user.partner_id.email or ''}

    # ---------------------------------------------------------------- contract v4.2: who may send, from which record
    @api.model
    def _customer_document(self, record):
        """True for a confirmed customer document (v4.2): posted customer invoice / credit note, a sent or confirmed sales
        order, a done outgoing delivery, a posted inbound customer payment, or the customer itself."""
        model = record._name
        if model == 'res.partner':
            return True
        if model == 'account.move':
            return record.move_type in ('out_invoice', 'out_refund') and record.state == 'posted'
        if model == 'sale.order':
            return record.state in ('sale', 'sent')
        if model == 'stock.picking':
            return record.state == 'done' and record.picking_type_code == 'outgoing'
        if model == 'account.payment':
            # hadir_money.PAID_STATES: 'posted' on 16-17, in_process / paid on 18-19, paid / reconciled on 20.
            from .hadir_money import PAID_STATES
            # A payment reversed because Odoo would not cancel it is undone, not a live customer document.
            return (record.state in PAID_STATES and record.payment_type == 'inbound' and record.partner_type == 'customer'
                    and not record._hadir_reversed())
        return False

    @api.model
    def _check_send(self, record):
        """Before any send or link (v4.2): not stopped in Hadir, a confirmed customer document, and the user can read the
        record with their own access. Returns the flags Hadir needs."""
        user = self.env.user
        if user.hadir_link_state == 'blocked':
            raise UserError(_('Stopped: ask a Hadir Chat administrator.'))
        if not self._customer_document(record):
            raise UserError(_('Only a confirmed customer document can be sent from Odoo.'))
        as_user = record.with_user(user)
        if hasattr(as_user, 'check_access'):           # Odoo 18+
            as_user.check_access('read')
        else:
            as_user.check_access_rights('read')
            as_user.check_access_rule('read')
        return {'record_checked': True, 'sender_role': user.has_group('hadir_chat.group_hadir_send')}

    # ---------------------------------------------------------------- links for customers (owner item 8, contract v4 §C)
    @api.model
    def _customer_link(self, kind, record):
        """A quotation accept link or an invoice payment link, made and signed by Hadir (bound to the customer, the
        document and its amount; single use; it dies if the document changes)."""
        import secrets
        if not self._is_paired():
            raise UserError(_('This database is not connected to Hadir Chat yet.'))
        if kind == 'accept':
            path, body = f'/api/v1/hadir/odoo/quotations/{record.id}/accept_link', {'expires_in_days': 7}
        else:
            path, body = f'/api/v1/hadir/odoo/invoices/{record.id}/payment_link', {}
        body.update({'user': self.env.user.id, 'idempotency_key': secrets.token_hex(16), **self._check_send(record)})
        messages = {'not_customer_document': _('Only a confirmed customer document can be sent from Odoo.'),
                    'record_not_this_customer': _('This document is not for this conversation\'s customer.'),
                    'document_required': _('This template needs the document: tick «Attach the document (PDF)».'),
                    'unknown_user': _('Hadir Chat does not know your user yet: ask an administrator to press «Send my team again».'),
                    'params_mismatch': _('The number of template values is not right.'),
                    'template_not_found': _('The template does not exist or is not approved.'),
                    'not_allowed': _('Hadir Chat does not allow this for your account.'),
                    'blocked': _('Stopped: ask a Hadir Chat administrator.'), 'not_open': _('This document is no longer open.'), 'payment_links_off': _('Payment links are not set up in Hadir Chat yet.'), 'no_gateway': _('Payment links are not set up in Hadir Chat yet.'), 'unavailable': _('Odoo did not answer Hadir Chat in time; try again in a minute.'), 'system_refused': _('Odoo refused to let Hadir Chat read this document.'),
                    'not_found': _('Hadir Chat cannot find this document yet; try again in a minute.'),
                    'system_changed': _('This database is not the one connected to Hadir Chat. Connect it again with a new code from Hadir Chat.')}
        try:
            answer = self.sudo()._client().request('POST', path, body)
        except HadirError as e:
            if e.code == 'no_payment_route':
                # Contract v5.4: which WhatsApp route is missing, in Hadir's words.
                raise UserError(reason_text(self.env, e.field('reason'), e.field('reason_text'))) from None
            raise UserError(messages.get(e.code, _('Hadir Chat did not make the link (%s).', e.code or e.status))) from None
        title = _('Link for the customer to accept the quotation') if kind == 'accept' else _('Link for the customer to pay')
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'type': 'success', 'sticky': True, 'title': title,
                           'message': _('%s — valid until the end of %s. Send it with the WhatsApp button.', '%s',
                                        hadir_time(answer.get('expires_at'), self._time_zone(), date_only=True)),
                           'links': [{'label': _('Open the link'), 'url': answer.get('url') or ''}]}}

    @api.model
    def _local_time(self, iso, tz=None):
        """An engine time (ISO 8601) as dd/mm/yyyy hh:mm in a time zone (default: the merchant's, the one the
        heartbeat reports), the same format the ERPNext app shows. Callers isolate it left-to-right."""
        return hadir_time(iso, tz or self._time_zone())

    @api.model
    def _request_members_sync(self):
        """Link every employee soon, from the heartbeat job (errors logged there, retried)."""
        self._set('members_pending', '1')
        cron = self.env.ref('hadir_chat.cron_hadir_heartbeat', raise_if_not_found=False)
        if cron:
            cron.sudo()._trigger()

    @api.model
    def _action_unpair(self):
        self._check_admin()
        try:
            if self._is_paired():
                self._client().request('DELETE', '/api/v1/hadir/odoo/pair')
        except HadirError as e:
            _logger.warning('Hadir Chat unpair answered %s; forgetting the pairing here anyway', _safe(e))
        finally:
            self._forget_pairing()

    @api.model
    def _forget_pairing(self):
        """This database forgets its pairing, whatever Hadir answered: every key this module made goes."""
        self._revoke_all()
        for key in ('pairing_id', 'pairing_secret', 'events_url', 'members_pending', 'members_synced_at', 'engine_settings',
                    'widget_identity_secret', 'rights_refreshed_at'):
            self._set(key, False)
        # The rights end with the pairing: a new pairing (maybe another Hadir workspace) starts with none until it fetches
        # its own, never the previous pairing's.
        self._apply_automation_rights([])
        # Every cached website config (one per channel): the chat stops on the very next page.
        self.env['ir.config_parameter'].sudo().search([('key', '=like', 'hadir_chat.website_config:%')]).unlink()
        # Every employee link ends with the pairing.
        self.env['res.users'].sudo().with_context(active_test=False).search(
            [('hadir_link_state', '!=', False)]).write({'hadir_link_state': 'unmapped'})

    @api.model
    def _database_identity(self):
        """Which database this is (Session 2, 2026-12-30): its name, and Odoo's own database.uuid, which a duplicated
        database gets new. Hadir refuses a heartbeat from another database than the paired one (409 system_changed)."""
        return {'database': self.env.cr.dbname,
                'database_uuid': icp_get(self.env['ir.config_parameter'].sudo(), 'database.uuid', '') or None}

    @api.model
    def _revoke_all(self):
        Store = self.env['hadir.member.key'].sudo()
        for rec in Store.search([]):
            self._revoke(rec.apikey_id)
        Store.search([]).unlink()
        # Keys from an earlier install or a lost record, by the name the module gives them.
        self.env['res.users.apikeys'].sudo().search([('name', '=like', 'Hadir Chat (%')])._remove()
        Users = self.env['res.users'].sudo().with_context(active_test=False)
        Users.browse([i for i in self._technical_ids() if i]).exists().write({'active': False})

    # ---------------------------------------------------------------- members
    @api.model
    def _member_row(self, user):
        """The employee as Hadir links them: by the Odoo user id and LOGIN, confirmed by the employee inside
        Hadir (contract v3). The email is sent for display only: anyone who can edit a user can change it,
        so it must never decide whose Hadir account an Odoo employee becomes."""
        return {'external_user_id': user.id, 'login': user.login, 'match_by': 'login',
                'display_email': user.email or '', 'name': user.name, 'active': bool(user.active), 'internal': not user.share}

    @api.model
    def _push_members(self, users=None, first=False):
        """All internal users on the first sync, then only the ones given. Links by email in Hadir.
        No key is made for anyone (contract v4.1): mapping only says who a reply sent from Odoo is
        attributed to in Hadir Chat."""
        self._check_admin()
        if not self._is_paired():
            return
        Users = self.env['res.users'].sudo().with_context(active_test=False)
        technical = self._technical_ids()
        if users is None:
            users = Users.search([('share', '=', False), ('id', 'not in', technical)] + ([] if first else [('active', '=', True)]))
        users = users.filtered(lambda u: u.id not in technical)
        for i in range(0, len(users), MEMBERS_PER_CALL):
            chunk = users[i:i + MEMBERS_PER_CALL]
            answer = self._client().request('PUT', '/api/v1/hadir/odoo/members', {'members': [self._member_row(u) for u in chunk]})
            for row in answer.get('members') or []:
                user = Users.browse(int(row.get('external_user_id') or 0)).exists()
                if not user:
                    continue
                user.sudo().write({'hadir_link_state': row.get('status') if row.get('status') in LINK_STATES else 'unmapped',
                                   'hadir_pending_admin': bool(row.get('pending_admin_confirmation'))})

    @api.model
    def _revoke_employee_keys(self):
        """Contract v4.1 §2: no per-employee keys. Revoke every employee key this module minted (heartbeat
        revoke_employee_keys, the 0.3.0 migration, unpairing); the «حاضر AI» and automation keys stay."""
        for rec in self.env['hadir.member.key'].sudo().search([('role', '=', 'member')]):
            self._revoke(rec.apikey_id)
            rec.unlink()
        self.env['res.users.apikeys'].sudo().search([('name', '=', 'Hadir Chat (member)')])._remove()

    @api.model
    def _rotate_company_keys(self):
        Store = self.env['hadir.member.key'].sudo()
        body, swaps = {}, []
        for role, getter in (('ai', self._ai_user), ('automation', self._bot_user)):
            rec = Store.search([('role', '=', role)], limit=1)
            if rec and not self._due(rec):
                continue
            user = getter()
            key, expires, apikey_id = self._mint(user, role)
            body[role] = {'login': user.login, 'key': key, 'expires_at': expires.isoformat() + 'Z'}
            swaps.append((rec, role, user, apikey_id, expires))
        if not body:
            return
        self._commit_for_hadir()        # Hadir signs in with the new keys before storing them
        try:
            answer = self._client().request('PUT', '/api/v1/hadir/odoo/company_credentials', body)
        except HadirError:
            for _rec, _role, _user, apikey_id, _exp in swaps:
                self._revoke(apikey_id)
            self._commit_for_hadir()
            raise
        for rec, role, user, apikey_id, expires in swaps:
            if answer.get('status') != 'stored':
                self._revoke(apikey_id)
                continue
            if rec:
                self._revoke(rec.apikey_id)
                rec.write({'apikey_id': apikey_id, 'expires_at': expires, 'status': 'stored'})
            else:
                Store.create({'user_id': user.id, 'role': role, 'apikey_id': apikey_id, 'expires_at': expires, 'status': 'stored'})

    # ---------------------------------------------------------------- heartbeat (cron, 15 min)
    @api.model
    def _cron_heartbeat(self, members=True):
        """members=False: the rights-only call at the end of pairing and on a refused right; employees stay with the cron."""
        # Staff-tool answers are kept 24 hours for their idempotency_key, then forgotten.
        self.env['ir.config_parameter'].sudo().search([
            ('key', '=like', 'hadir_chat.tool.%'), ('create_date', '<', fields.Datetime.now() - timedelta(days=1))]).unlink()
        self._retry_contacts()
        if not self._is_paired():
            return
        self._technical_companies()
        if members and self._param('members_pending'):
            try:
                self._push_members(first=True)
                self._set('members_pending', False)
            except Exception as e:  # noqa: BLE001 -- any failure: logged, the flag stays, the next run retries
                _logger.warning('Hadir Chat could not link employees yet: %s', _safe(e))
        body = {'version': release.major_version, 'module_version': self._module_version(), 'modules': self._installed_modules(),
                'companies': self._companies(), 'time_zone': self._time_zone(),
                'features': self._features(), 'capabilities': list(self.CAPABILITIES), **self._database_identity()}
        if self._mcp():
            body['mcp'] = self._mcp()
        try:
            answer = self._client().request('POST', '/api/v1/hadir/odoo/heartbeat', body)
            self._set('mcp_choice', answer.get('mcp_choice') or 'hadir')
            self._set('events', ','.join(answer.get('events') or []))
            self._store_engine_settings(answer.get('settings'))
            self._apply_widget_recommended(answer.get('settings'))
            if 'rights' in answer and ','.join(sorted(set(answer.get('rights') or []))) != (self._param('rights') or ''):
                self._apply_automation_rights(answer.get('rights') or [])
            if members and answer.get('members_changed'):
                self._read_member_states()
            if members and answer.get('sync_members'):
                self._push_members(first=True)
            self._rotate_company_keys()
            if answer.get('revoke_employee_keys'):
                self._revoke_employee_keys()
        except HadirError as e:
            if e.code == 'system_changed' or (e.status == 404 and e.code == 'unknown_pairing'):
                # system_changed: Hadir is paired with another database (this one was copied or restored).
                # unknown_pairing (404): Hadir no longer knows this pairing (connected again to another database,
                # or the connection was removed in Hadir). Either way this one forgets the pairing, and its
                # settings say so until an administrator connects it again with a new code. Any other 404 is
                # only logged: a passing error never disconnects.
                _logger.warning('Hadir Chat no longer knows this database (%s); connect it again with a new code.', e.code)
                self._forget_pairing()
                self._set('lost_reason', e.code)
                return
            # Logged, not raised: the next run tries again.
            _logger.warning('Hadir Chat heartbeat failed: %s', _safe(e))

    # ---------------------------------------------------------------- event hints (after commit)
    @api.model
    def _hint(self, model, event, records):
        """Queue a hint for after the commit; the engine re-reads every record with its own key."""
        if not records or not self._is_paired():
            return
        rows = []
        # One row per company, so the engine reads each record in its own company (multi-company).
        groups = {}
        for rec in records:
            company = rec.company_id if 'company_id' in rec._fields else self.env['res.company']
            groups.setdefault(company.id or False, (company, self.env[records._name]))
            groups[company.id or False] = (groups[company.id or False][0], groups[company.id or False][1] | rec)
        for company, group in groups.values():
            dates = group.mapped('write_date')
            rows.append({'model': model, 'event': event, 'ids': group.ids,
                         'write_date': fields.Datetime.to_string(max(dates) if dates else fields.Datetime.now()),
                         'company_id': company.id or None, 'company': company.name or None})
        client = self._client()
        time_zone = self._time_zone()
        bucket = self.env.cr.postcommit.data.setdefault('hadir_chat.events', [])
        first = not bucket
        bucket.extend(rows)

        if first:
            @self.env.cr.postcommit.add
            def _send():
                events = self.env.cr.postcommit.data.pop('hadir_chat.events', [])
                for i in range(0, len(events), EVENTS_PER_CALL):
                    try:
                        client.request('POST', '/api/v1/hadir/odoo/events',
                                       {'events': events[i:i + EVENTS_PER_CALL], 'time_zone': time_zone}, timeout=HINT_TIMEOUT)
                    except HadirError as e:
                        # Best effort: the engine also polls by write_date every 5 minutes.
                        _logger.info('Hadir Chat event hint not sent: %s', _safe(e))

    # ---------------------------------------------------------------- customers after commit
    @api.model
    def _queue_contacts(self, partners):
        """Send customers after the commit; a Hadir outage never blocks or slows saving them.
        What fails is kept (ids, at most 500) and retried by the 15-minute job."""
        if not partners:
            return
        bucket = self.env.cr.postcommit.data.setdefault('hadir_chat.contacts', set())
        first = not bucket
        bucket.update(partners.ids)
        if first:
            dbname = self.env.cr.dbname

            @self.env.cr.postcommit.add
            def _send():
                ids = self.env.cr.postcommit.data.pop('hadir_chat.contacts', set())
                from odoo import SUPERUSER_ID
                from odoo.modules.registry import Registry
                with Registry(dbname).cursor() as cr:
                    env = api.Environment(cr, SUPERUSER_ID, {})
                    env['hadir.pairing']._send_contacts(env['res.partner'].browse(sorted(ids)).exists())

    @api.model
    def _send_contacts(self, partners):
        """Customers to Hadir Chat: through the pairing when paired (contract v3 §13, 100 a call, every
        field), else through the pasted API key. A refused row is not retried; a failure is retried by the
        15-minute job up to MAX_CONTACT_TRIES times."""
        partners = partners.filtered(lambda p: p._hadir_may_send() and (p._hadir_phone() or p.email))
        if not partners:
            return
        retry = self._contact_retry()
        if self._is_paired():
            for i in range(0, len(partners), 100):
                chunk = partners[i:i + 100]
                try:
                    answer = self._client().request('POST', '/api/v1/hadir/odoo/contacts',
                                                    {'contacts': [p._hadir_contact_row() for p in chunk]})
                except HadirError as e:
                    _logger.info('Hadir Chat contact push of %s customers waits for a retry: %s', len(chunk), _safe(e))
                    for p in chunk:
                        retry[str(p.id)] = retry.get(str(p.id), 0) + 1
                    continue
                for result in answer.get('results') or []:
                    retry.pop(str(result.get('external_id')), None)
                    if result.get('status') == 'refused':
                        _logger.info('Hadir Chat refused a customer: %s', result.get('reason') or 'unknown')
        else:
            for partner in partners:
                try:
                    partner._hadir_push_now()
                    retry.pop(str(partner.id), None)
                except HadirError as e:
                    if e.status in (400, 404, 409, 422):
                        retry.pop(str(partner.id), None)   # refused as it is: retrying cannot help
                        continue
                    _logger.info('Hadir Chat contact push waits for a retry: %s', _safe(e))
                    retry[str(partner.id)] = retry.get(str(partner.id), 0) + 1
        self._set('contact_retry', json.dumps({k: v for k, v in retry.items() if v <= MAX_CONTACT_TRIES}))

    @api.model
    def _contact_retry(self):
        raw = self._param('contact_retry') or ''
        try:
            data = json.loads(raw) if raw.startswith('{') else {i: 1 for i in raw.split(',') if i.isdigit()}
        except ValueError:
            data = {}
        return {str(k): int(v) for k, v in data.items()}

    @api.model
    def _retry_contacts(self):
        ids = [int(i) for i in self._contact_retry()][:500]
        if ids:
            self._send_contacts(self.env['res.partner'].sudo().browse(ids).exists())
        self._import_next_batch()

    @api.model
    def _start_customer_import(self):
        """«Send existing customers now»: the heartbeat job sends them 500 at a time."""
        self._check_admin()
        self._set('import_cursor', '0')
        cron = self.env.ref('hadir_chat.cron_hadir_heartbeat', raise_if_not_found=False)
        if cron:
            cron.sudo()._trigger()
        return self.env['res.partner'].sudo().search_count([('customer_rank', '>', 0)])

    @api.model
    def _import_next_batch(self):
        cursor = self._param('import_cursor')
        if cursor in (None, False, ''):
            return
        batch = self.env['res.partner'].sudo().search([('customer_rank', '>', 0), ('id', '>', int(cursor))], order='id', limit=500)
        if batch:
            self._send_contacts(batch)
            self._set('import_cursor', str(batch[-1].id))
            cron = self.env.ref('hadir_chat.cron_hadir_heartbeat', raise_if_not_found=False)
            if cron:
                cron.sudo()._trigger()
        else:
            self._set('import_cursor', False)
