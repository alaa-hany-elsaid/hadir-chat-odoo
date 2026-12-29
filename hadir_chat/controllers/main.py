# -*- coding: utf-8 -*-
"""Engine → module calls.

/hadir/api/sync_members  signed with the pairing secret: push the employees now.
/hadir/mcp               MCP (Streamable HTTP, JSON answers), Bearer = one employee's own key: every
                         tool runs with THAT Odoo user's access rights.
"""
import json
import logging
import time

from odoo import SUPERUSER_ID, api, http
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.http import request

from ..models.hadir_client import verify
from ..params import icp_get

_logger = logging.getLogger(__name__)

PROTOCOL = '2025-06-18'
_SEEN = {}  # signature -> time, so one signature is accepted once (per worker; the timestamp window bounds it)


def _json(payload, status=200):
    return request.make_response(json.dumps(payload, ensure_ascii=False, default=str), headers=[('Content-Type', 'application/json')], status=status)


def _minor(amount, currency):
    return int(round((amount or 0.0) * (10 ** (currency.decimal_places if currency else 2))))


def _money(amount, currency):
    return {'amount_minor': _minor(amount, currency), 'currency': currency.name if currency else None}


def _iso(value):
    return value.isoformat() + 'Z' if value else None


# ---------------------------------------------------------------- the tools (§4)
def _partners(env, args):
    q = (args.get('query') or '').strip()
    domain = ['|', '|', ('name', 'ilike', q), ('email', 'ilike', q), ('phone', 'ilike', q)] if q else []
    return [{'id': p.id, 'name': p.name, 'email': p.email, 'phone': p.phone} for p in env['res.partner'].search(domain, limit=20)]


def _partner_summary(env, args):
    p = env['res.partner'].browse(int(args['partner_id'])).exists()
    if not p:
        return {'error': 'not_found'}
    cur = p.company_id.currency_id or env.company.currency_id
    orders = env['sale.order'].search([('partner_id', 'child_of', p.commercial_partner_id.id)], order='date_order desc', limit=5)
    overdue = env['account.move'].search([('partner_id', 'child_of', p.commercial_partner_id.id), ('move_type', '=', 'out_invoice'),
                                          ('state', '=', 'posted'), ('payment_state', 'not in', ('paid', 'in_payment', 'reversed')),
                                          ('invoice_date_due', '<', time.strftime('%Y-%m-%d'))])
    return {'id': p.id, 'name': p.name, 'balance': _money(p.credit - p.debit, cur),
            'overdue': _money(sum(overdue.mapped('amount_residual')), cur),
            'last_orders': [{'id': o.id, 'ref': o.name, 'state': o.state, 'total': _money(o.amount_total, o.currency_id), 'date': _iso(o.date_order)} for o in orders]}


def _products(env, args):
    q = (args.get('query') or '').strip()
    rows = env['product.product'].search([('name', 'ilike', q)] if q else [], limit=min(int(args.get('limit') or 10), 50))
    return [{'id': r.id, 'name': r.display_name, 'default_code': r.default_code, 'price': _money(r.lst_price, r.currency_id)} for r in rows]


def _stock(env, args):
    r = env['product.product'].browse(int(args['product_id'])).exists()
    return {'id': r.id, 'qty_available': r.qty_available, 'virtual_available': r.virtual_available} if r else {'error': 'not_found'}


def _order_status(env, args):
    o = env['sale.order'].search([('name', '=', args.get('order_ref'))], limit=1)
    if not o:
        return {'error': 'not_found'}
    return {'id': o.id, 'ref': o.name, 'state': o.state, 'invoice_status': o.invoice_status,
            'delivery': [{'ref': p.name, 'state': p.state} for p in o.picking_ids], 'total': _money(o.amount_total, o.currency_id)}


def _invoices(env, args):
    domain = [('partner_id', 'child_of', int(args['partner_id'])), ('move_type', 'in', ('out_invoice', 'out_refund'))]
    if args.get('status'):
        domain.append(('payment_state', '=', args['status']))
    return [{'id': m.id, 'number': m.name, 'state': m.state, 'payment_state': m.payment_state, 'total': _money(m.amount_total, m.currency_id),
             'due': _money(m.amount_residual, m.currency_id), 'due_on': str(m.invoice_date_due or '')} for m in env['account.move'].search(domain, limit=20)]


def _invoice_link(env, args):
    m = env['account.move'].browse(int(args['invoice_id'])).exists()
    if not m:
        return {'error': 'not_found'}
    m._portal_ensure_token()
    return {'id': m.id, 'url': m.get_base_url() + m.get_portal_url(report_type='pdf', download=True)}


def _quotations(env, args):
    rows = env['sale.order'].search([('partner_id', 'child_of', int(args['partner_id'])), ('state', 'in', ('draft', 'sent'))], limit=20)
    return [{'id': o.id, 'ref': o.name, 'total': _money(o.amount_total, o.currency_id), 'valid_until': str(o.validity_date or '')} for o in rows]


def _leads(env, args):
    if 'crm.lead' not in env:
        return {'error': 'crm_not_installed'}
    domain = []
    if args.get('partner_id'):
        domain.append(('partner_id', '=', int(args['partner_id'])))
    if args.get('stage'):
        domain.append(('stage_id.name', 'ilike', args['stage']))
    return [{'id': l.id, 'name': l.name, 'stage': l.stage_id.name, 'expected_revenue': _money(l.expected_revenue, l.company_currency)} for l in env['crm.lead'].search(domain, limit=20)]


def _activities(env, args):
    rows = env['mail.activity'].search([('res_model', '=', args['res_model']), ('res_id', '=', int(args['res_id']))], limit=20)
    return [{'id': a.id, 'summary': a.summary, 'type': a.activity_type_id.name, 'deadline': str(a.date_deadline), 'user': a.user_id.name} for a in rows]


def _create_quotation(env, args):
    order = env['sale.order'].create({'partner_id': int(args['partner_id']),
                                      'order_line': [(0, 0, {'product_id': int(l['product_id']), 'product_uom_qty': float(l.get('qty') or 1)}) for l in args.get('lines') or []]})
    return {'id': order.id, 'ref': order.name, 'total': _money(order.amount_total, order.currency_id)}


def _confirm(env, args):
    o = env['sale.order'].browse(int(args['order_id'])).exists()
    o.action_confirm()
    return {'id': o.id, 'state': o.state}


def _cancel(env, args):
    o = env['sale.order'].browse(int(args['order_id'])).exists()
    o.with_context(disable_cancel_warning=True)._action_cancel()
    if args.get('reason'):
        o.message_post(body=args['reason'])
    return {'id': o.id, 'state': o.state}


def _create_lead(env, args):
    if 'crm.lead' not in env:
        return {'error': 'crm_not_installed'}
    vals = {k: args[k] for k in ('name', 'phone', 'email') if args.get(k)}
    if args.get('partner_id'):
        vals['partner_id'] = int(args['partner_id'])
    if args.get('expected_revenue_minor') is not None:
        vals['expected_revenue'] = int(args['expected_revenue_minor']) / (10 ** env.company.currency_id.decimal_places)
    lead = env['crm.lead'].create(vals)
    return {'id': lead.id}


def _log_note(env, args):
    rec = env[args['res_model']].browse(int(args['res_id'])).exists()
    msg = rec.message_post(body=args['body'], message_type='comment', subtype_xmlid='mail.mt_note')
    return {'id': msg.id}


def _schedule(env, args):
    rec = env[args['res_model']].browse(int(args['res_id'])).exists()
    act = rec.activity_schedule('mail.mail_activity_data_todo', date_deadline=args['date_deadline'], summary=args.get('summary'), user_id=env.uid)
    return {'id': act.id}


def _schema(props, required=()):
    return {'type': 'object', 'properties': props, 'required': list(required)}


INT, STR = {'type': 'integer'}, {'type': 'string'}
TOOLS = {
    'odoo.search_partners': (_partners, 'read', 'Find customers by name, email or phone', _schema({'query': STR}, ['query'])),
    'odoo.partner_summary': (_partner_summary, 'read', 'A customer\'s balance, overdue amount and last orders', _schema({'partner_id': INT}, ['partner_id'])),
    'odoo.search_products': (_products, 'read', 'Find products', _schema({'query': STR, 'limit': INT}, ['query'])),
    'odoo.product_stock': (_stock, 'read', 'Stock of one product', _schema({'product_id': INT}, ['product_id'])),
    'odoo.order_status': (_order_status, 'read', 'A sales order\'s status and deliveries', _schema({'order_ref': STR}, ['order_ref'])),
    'odoo.list_invoices': (_invoices, 'read', 'A customer\'s invoices', _schema({'partner_id': INT, 'status': STR}, ['partner_id'])),
    'odoo.invoice_pdf_link': (_invoice_link, 'read', 'A link to an invoice PDF', _schema({'invoice_id': INT}, ['invoice_id'])),
    'odoo.list_quotations': (_quotations, 'read', 'A customer\'s open quotations', _schema({'partner_id': INT}, ['partner_id'])),
    'odoo.list_leads': (_leads, 'read', 'CRM leads', _schema({'partner_id': INT, 'stage': STR})),
    'odoo.list_activities': (_activities, 'read', 'Activities on a record', _schema({'res_model': STR, 'res_id': INT}, ['res_model', 'res_id'])),
    'odoo.create_quotation': (_create_quotation, 'write', 'Create a quotation', _schema({'partner_id': INT, 'lines': {'type': 'array', 'items': _schema({'product_id': INT, 'qty': {'type': 'number'}}, ['product_id'])}}, ['partner_id', 'lines'])),
    'odoo.confirm_order': (_confirm, 'write', 'Confirm a quotation into an order', _schema({'order_id': INT}, ['order_id'])),
    'odoo.cancel_order': (_cancel, 'write', 'Cancel an order', _schema({'order_id': INT, 'reason': STR}, ['order_id', 'reason'])),
    'odoo.create_lead': (_create_lead, 'write', 'Create a CRM lead', _schema({'name': STR, 'partner_id': INT, 'phone': STR, 'email': STR, 'expected_revenue_minor': INT, 'currency': STR}, ['name'])),
    'odoo.log_note': (_log_note, 'write', 'Log an internal note on a record', _schema({'res_model': STR, 'res_id': INT, 'body': STR}, ['res_model', 'res_id', 'body'])),
    'odoo.schedule_activity': (_schedule, 'write', 'Schedule an activity on a record', _schema({'res_model': STR, 'res_id': INT, 'summary': STR, 'date_deadline': STR}, ['res_model', 'res_id', 'summary', 'date_deadline'])),
}


class HadirController(http.Controller):

    @staticmethod
    def _signed_by_hadir(env):
        """True when the request is signed with this database's pairing secret and is not a replay."""
        params = env['ir.config_parameter']
        req = request.httprequest
        path = req.path + (('?' + req.query_string.decode()) if req.query_string else '')
        sig = req.headers.get('X-Hadir-Signature', '')
        pairing_id = icp_get(params, 'hadir_chat.pairing_id')
        ok = (bool(pairing_id) and req.headers.get('X-Hadir-Pairing') == pairing_id
              and verify(icp_get(params, 'hadir_chat.pairing_secret'), req.headers.get('X-Hadir-Timestamp'), sig, 'POST', path, req.get_data(as_text=True))
              and sig not in _SEEN)
        if ok:
            _SEEN[sig] = time.time()
        return ok

    @http.route('/hadir/api/sync_members', type='http', auth='none', methods=['POST'], csrf=False, save_session=False)
    def sync_members(self, **kw):
        env = api.Environment(request.cr, SUPERUSER_ID, {})
        if not self._signed_by_hadir(env):
            return _json({'error_code': 'signature_invalid'}, 401)
        for s, t in list(_SEEN.items()):
            if time.time() - t > 600:
                _SEEN.pop(s, None)
        env['hadir.pairing']._push_members(first=True)
        return _json({'status': 'pushed'}, 202)

    @http.route('/hadir/api/settings_changed', type='http', auth='none', methods=['POST'], csrf=False, save_session=False)
    def settings_changed(self, **kw):
        """Engine -> module (contract v3 §7): an administrator saved the settings in Hadir; keep them at once."""
        env = api.Environment(request.cr, SUPERUSER_ID, {})
        if not self._signed_by_hadir(env):
            return _json({'error_code': 'signature_invalid'}, 401)
        try:
            body = json.loads(request.httprequest.get_data(as_text=True) or '{}')
        except ValueError:
            return _json({'error_code': 'invalid_body'}, 422)
        env['hadir.pairing']._store_engine_settings(body.get('settings'))
        if isinstance(body.get('rights'), list):
            env['hadir.pairing']._apply_automation_rights(body['rights'])
        return _json({'status': 'stored'}, 200)

    @http.route('/hadir/mcp', type='http', auth='none', methods=['POST', 'GET'], csrf=False, save_session=False)
    def mcp(self, **kw):
        req = request.httprequest
        if req.method == 'GET':
            return _json({'error': 'use POST (Streamable HTTP, JSON answers)'}, 405)
        auth = req.headers.get('Authorization', '')
        key = auth[7:].strip() if auth.lower().startswith('bearer ') else ''
        uid = None
        if key:
            try:
                uid = request.env['res.users.apikeys'].sudo()._check_credentials(scope='rpc', key=key)
            except Exception:  # noqa: BLE001 -- any refusal is a 401, logged below
                _logger.info('Hadir MCP: key refused')
        if not uid:
            return _json({'jsonrpc': '2.0', 'id': None, 'error': {'code': -32001, 'message': 'unauthorized'}}, 401)
        try:
            msg = json.loads(req.get_data(as_text=True) or '{}')
        except ValueError:
            return _json({'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': 'parse error'}}, 400)
        env = api.Environment(request.cr, uid, {'lang': 'ar_001'})
        mid, method, params = msg.get('id'), msg.get('method'), msg.get('params') or {}
        if method == 'initialize':
            return _json({'jsonrpc': '2.0', 'id': mid, 'result': {'protocolVersion': PROTOCOL, 'capabilities': {'tools': {}},
                                                                   'serverInfo': {'name': 'hadir-odoo', 'version': '0.1.0'}}})
        if method and method.startswith('notifications/'):
            return request.make_response('', status=202)
        if method == 'tools/list':
            return _json({'jsonrpc': '2.0', 'id': mid, 'result': {'tools': [
                {'name': name, 'description': desc, 'inputSchema': schema, 'annotations': {'readOnlyHint': kind == 'read'}}
                for name, (_fn, kind, desc, schema) in TOOLS.items()]}})
        if method == 'tools/call':
            tool = TOOLS.get(params.get('name'))
            if not tool:
                return _json({'jsonrpc': '2.0', 'id': mid, 'error': {'code': -32602, 'message': 'unknown tool'}})
            try:
                result = tool[0](env, params.get('arguments') or {})
            except (AccessError, UserError, ValidationError, KeyError, ValueError) as e:
                env.cr.rollback()
                return _json({'jsonrpc': '2.0', 'id': mid, 'result': {'isError': True, 'content': [{'type': 'text', 'text': str(e)}]}})
            return _json({'jsonrpc': '2.0', 'id': mid, 'result': {'content': [{'type': 'text', 'text': json.dumps(result, ensure_ascii=False, default=str)}]}})
        return _json({'jsonrpc': '2.0', 'id': mid, 'error': {'code': -32601, 'message': 'method not found'}})
