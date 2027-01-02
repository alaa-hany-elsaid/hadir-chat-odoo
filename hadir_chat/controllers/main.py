# -*- coding: utf-8 -*-
"""Engine → module calls.

/hadir/api/sync_members  signed with the pairing secret: push the employees now.
/hadir/mcp               MCP (Streamable HTTP, JSON answers), Bearer = one employee's own key: every
                         tool runs with THAT Odoo user's access rights.
"""
import hashlib
import json
import logging
import time

from odoo import SUPERUSER_ID, api, http
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.http import request

from ..models.hadir_client import verify
from ..params import icp_get, icp_set

_logger = logging.getLogger(__name__)

PROTOCOL = '2025-06-18'
_SEEN = {}  # signature -> time, so one signature is accepted once (per worker; the timestamp window bounds it)


def _json(payload, status=200):
    return request.make_response(json.dumps(payload, ensure_ascii=False, default=str), headers=[('Content-Type', 'application/json')], status=status)


def _minor(amount, currency):
    return int(round((amount or 0.0) * (10 ** (currency.decimal_places if currency else 2))))


def _money(amount, currency):
    """Minor units with this database's own decimals for the currency, said beside the amount (currency_digits)."""
    return {'amount_minor': _minor(amount, currency), 'currency': currency.name if currency else None,
            'currency_digits': currency.decimal_places if currency else 2}


def _iso(value):
    return value.isoformat() + 'Z' if value else None


# ---------------------------------------------------------------- the tools (§4)
CUSTOMERS = ['|', ('customer_rank', '>', 0), ('commercial_partner_id.customer_rank', '>', 0)]


def _customers_only(partners):
    """Customers only (owner, 2027-01-02): a contact that is a customer, or a person of one; never a supplier, an
    employee or an Odoo user of the company itself."""
    return partners.filtered(lambda p: (p.customer_rank > 0 or p.commercial_partner_id.customer_rank > 0)
                             and not p.user_ids.filtered(lambda u: not u.share))


def _partners(env, args):
    q = (args.get('query') or '').strip()
    domain = ['|', '|', ('name', 'ilike', q), ('email', 'ilike', q), ('phone', 'ilike', q)] if q else []
    found = _customers_only(env['res.partner'].search(domain + CUSTOMERS, limit=60))[:20]
    return [{'id': p.id, 'name': p.name, 'email': p.email, 'phone': p.phone} for p in found]


def _partner_summary(env, args):
    p = _customers_only(env['res.partner'].browse(int(args['partner_id'])).exists())
    if not p:
        return {'error': 'not_found'}
    cur = p.company_id.currency_id or env.company.currency_id
    orders = env['sale.order'].search([('partner_id', 'child_of', p.commercial_partner_id.id)], order='date_order desc', limit=5)
    overdue = env['account.move'].search([('partner_id', 'child_of', p.commercial_partner_id.id), ('move_type', '=', 'out_invoice'),
                                          ('state', '=', 'posted'), ('payment_state', 'not in', ('paid', 'in_payment', 'reversed')),
                                          ('invoice_date_due', '<', time.strftime('%Y-%m-%d'))])
    # The customer's own phone and e-mail: Hadir hides a customer marked secret by them, in a summary as in a
    # search (owner, 2027-01-02).
    return {'id': p.id, 'name': p.name, 'phone': p.phone or None, 'email': p.email or None,
            'mobile': (p.mobile or None) if 'mobile' in p._fields else None,
            'balance': _money(p.credit - p.debit, cur),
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
    _note(order, args)
    return {'id': order.id, 'ref': order.name, 'total': _money(order.amount_total, order.currency_id)}


def _confirm(env, args):
    o = env['sale.order'].browse(int(args['order_id'])).exists()
    o.action_confirm()
    _note(o, args)
    return {'id': o.id, 'state': o.state}


def _cancel(env, args):
    o = env['sale.order'].browse(int(args['order_id'])).exists()
    o.with_context(disable_cancel_warning=True)._action_cancel()
    if args.get('reason'):
        _post(o, str(args['reason'])[:500])
    _note(o, args)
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
    _note(lead, args)
    return {'id': lead.id}


def _log_note(env, args):
    rec = env[args['res_model']].browse(int(args['res_id'])).exists()
    # The employee's name with the note itself (one message, not two).
    body = str(args['body']) + (f"\n\n{str(args['note'])[:500]}" if args.get('note') else '')
    msg = _post(rec, body)
    return {'id': msg.id}


def _schedule(env, args):
    rec = env[args['res_model']].browse(int(args['res_id'])).exists()
    user_id = env.uid
    if _is_hadir_user(env):
        # Run by Hadir's own user, the follow-up would be nobody's: it goes to the employee's linked Odoo user
        # (staff_user_id, sent by Hadir), or it is refused (owner, 2027-01-02).
        staff = env['res.users'].sudo().browse(int(args.get('staff_user_id') or 0)).exists()
        if not staff or not staff.active or staff.share or staff.id in _pairing(env)._technical_ids():
            raise ToolRefused('no_linked_user', 'Link your Hadir account to your Odoo user first: the follow-up is assigned to that user.')
        user_id = staff.id
    if not env.user.partner_id.email:
        # Odoo e-mails the assignee from the caller; Hadir's user has no address (Odoo 16-18 refuse the e-mail). The
        # follow-up still shows in the employee's activities.
        rec = rec.with_context(mail_activity_quick_update=True)
    act = rec.activity_schedule('mail.mail_activity_data_todo', date_deadline=args['date_deadline'], summary=args.get('summary'), user_id=user_id)
    _note(rec, args)
    return {'id': act.id}


def _pairing(env):
    return env['hadir.pairing'].sudo()


def _is_hadir_user(env):
    """The caller is one of the module's own users (contract v4.1: staff act through the connection, not their own key)."""
    return env.uid in _pairing(env)._technical_ids()


def _schema(props, required=()):
    return {'type': 'object', 'properties': props, 'required': list(required)}


INT, STR = {'type': 'integer'}, {'type': 'string'}
class ToolRefused(Exception):
    """A staff tool that cannot run here, answered as a tool error with a stable code."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _post(record, body):
    """An internal note on the record. Hadir's own users have no email address, and Odoo 16-18 refuse a message whose
    sender has none: the company's address, else Hadir Chat's, is given as the sender."""
    env = record.env
    kwargs = {}
    if not env.user.partner_id.email:
        kwargs['email_from'] = env.company.partner_id.email_formatted or 'Hadir Chat <noreply@hadir.chat>'
    return record.message_post(body=body, message_type='comment', subtype_xmlid='mail.mt_note', **kwargs)


def _note(record, args):
    """The engine's audit note («تمّت من حاضر بواسطة <الاسم>», contract v4.1 §2), posted on the record."""
    if args.get('note') and hasattr(record, 'message_post'):
        _post(record, str(args['note'])[:500])


def _hold_stock(env, args):
    """Reserve the order's stock (check availability on its outgoing pickings), run by Hadir on the automation
    user after a staff member allowed to write confirmed it in Hadir."""
    order = env['sale.order'].browse(int(args.get('order_id') or 0)).exists()
    if not order:
        raise ToolRefused('needs_sales_order', 'Odoo reserves stock through a sales order.')
    pickings = order.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel') and p.picking_type_code == 'outgoing')
    if not pickings:
        raise ToolRefused('not_found', 'The order has no open delivery to reserve for.')
    pickings.action_assign()
    _note(order, args)
    return {'order_id': order.id, 'pickings': [{'id': p.id, 'state': p.state} for p in pickings]}


def _confirm_delivery(env, args):
    """Validate the order's open outgoing delivery (or the given picking), with the reserved quantities."""
    if bool(args.get('order_id')) == bool(args.get('picking_id')):
        raise ToolRefused('invalid_args', 'Give exactly one of order_id or picking_id.')
    if args.get('picking_id'):
        pickings = env['stock.picking'].browse(int(args['picking_id'])).exists()
    else:
        order = env['sale.order'].browse(int(args['order_id'])).exists()
        pickings = order.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel') and p.picking_type_code == 'outgoing')
    if not pickings:
        raise ToolRefused('not_found', 'No open delivery.')
    for picking in pickings:
        for move in picking.move_ids:
            if 'quantity_done' in move._fields:          # Odoo 16
                move.quantity_done = move.product_uom_qty
            else:
                move.quantity = move.product_uom_qty
                if 'picked' in move._fields:
                    move.picked = True
        picking.with_context(skip_backorder=True, skip_sms=True, skip_immediate=True).button_validate()
        _note(picking, args)
    return {'pickings': [{'id': p.id, 'state': p.state} for p in pickings]}


def _record_payment(env, args):
    """Register a customer payment on an invoice (v2, module freeze 2026-12-30): in the invoice's own currency, never
    more than is open, optional date / external_ref / allow_partial, a duplicate external_ref returns the same payment."""
    from ..models.hadir_money import HadirRefused, record_payment
    # Owner, 2026-12-31: reading an invoice is not enough to mark it paid. The employee's own Odoo user needs the
    # Invoicing / Billing rights (account.group_account_invoice, or any group that implies it).
    pairing = _pairing(env)
    if env.uid == int(pairing._param('ai_user_id') or 0):
        # The «حاضر AI» user is read-only: it never records a payment, whatever is switched on (owner, 2027-01-02).
        raise ToolRefused('not_allowed', 'The Hadir AI user only reads; it cannot record a payment.')
    if env.uid == int(pairing._param('bot_user_id') or 0):
        # Hadir's automation user never gets Billing (it posts through hadir_money): Hadir's «write» right decides,
        # which Hadir gives only to employees allowed to write (owner, 2027-01-02).
        if 'erp_write' not in set((pairing._param('rights') or '').split(',')):
            raise ToolRefused('right_missing', 'Hadir Chat has not turned on writing to Odoo for this database.')
    elif not env.user.has_group('account.group_account_invoice'):
        raise ToolRefused('not_allowed', 'Recording a payment needs Odoo\'s Invoicing (Billing) rights on your own Odoo user. '
                                         'Ask an administrator to give them to you in Odoo, then try again.')
    try:
        answer = record_payment(env, args['invoice_id'], args['amount_minor'], currency=args.get('currency'),
                                currency_digits=args.get('currency_digits'),
                                journal_id=args.get('journal_id'), payment_date=args.get('payment_date'),
                                external_ref=args.get('external_ref'), allow_partial=args.get('allow_partial', True),
                                reference=args.get('reference'))
    except HadirRefused as e:
        raise ToolRefused(e.code, str(e).split(': ', 1)[-1]) from None
    if not answer['duplicate']:
        _note(env['account.move'].browse(answer['invoice_id']), args)
    return answer


def _create_customer(env, args):
    partner = env['res.partner'].create({'name': args['name'], 'phone': args.get('phone') or False,
                                         'email': args.get('email') or False, 'customer_rank': 1})
    _note(partner, args)
    return {'partner_id': partner.id}


# The reserved, not yet answered, value of a staff tool's idempotency key.
PENDING = '__hadir_pending__'


def _reserve(env, seen_key, uid):
    """Reserve a staff tool's idempotency key BEFORE the tool runs (owner, 2026-12-31): two identical actions at the
    same moment record once. None: reserved, run the tool. Otherwise the answer to give instead: the first call's
    answer, or {"error": "in_progress"} while it is still running in this transaction. The insert waits for a
    concurrent one with the same key; if that one committed, its answer comes back; if it rolled back (refused), this
    one goes ahead. A refusal in this transaction rolls its reservation back with it."""
    env.cr.execute(
        "INSERT INTO ir_config_parameter (key, value, create_uid, create_date, write_uid, write_date) "
        "VALUES (%s, %s, %s, now() at time zone 'UTC', %s, now() at time zone 'UTC') "
        "ON CONFLICT (key) DO NOTHING RETURNING id", (seen_key, PENDING, uid, uid))
    if env.cr.fetchone():
        return None
    env.cr.execute("SELECT value FROM ir_config_parameter WHERE key = %s", (seen_key,))
    row = env.cr.fetchone()
    return row[0] if row and row[0] != PENDING else json.dumps({'error': 'in_progress'})
STAFF_TOOLS = {'odoo.hold_stock', 'odoo.confirm_delivery', 'odoo.record_payment', 'odoo.create_customer'}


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
    'odoo.create_quotation': (_create_quotation, 'write', 'Create a quotation', _schema({'partner_id': INT, 'note': STR, 'lines': {'type': 'array', 'items': _schema({'product_id': INT, 'qty': {'type': 'number'}}, ['product_id'])}}, ['partner_id', 'lines'])),
    'odoo.confirm_order': (_confirm, 'write', 'Confirm a quotation into an order', _schema({'order_id': INT, 'note': STR}, ['order_id'])),
    'odoo.cancel_order': (_cancel, 'write', 'Cancel an order', _schema({'order_id': INT, 'reason': STR, 'note': STR}, ['order_id', 'reason'])),
    'odoo.create_lead': (_create_lead, 'write', 'Create a CRM lead', _schema({'name': STR, 'partner_id': INT, 'phone': STR, 'email': STR, 'expected_revenue_minor': INT, 'currency': STR, 'note': STR}, ['name'])),
    'odoo.log_note': (_log_note, 'write', 'Log an internal note on a record', _schema({'res_model': STR, 'res_id': INT, 'body': STR, 'note': STR}, ['res_model', 'res_id', 'body'])),
    'odoo.hold_stock': (_hold_stock, 'write', 'Staff (confirmed in Hadir): reserve the stock of a sales order',
                        _schema({'order_id': INT, 'idempotency_key': STR, 'note': STR}, ['order_id', 'idempotency_key'])),
    'odoo.confirm_delivery': (_confirm_delivery, 'write', 'Staff (confirmed in Hadir): validate the delivery of an order',
                              _schema({'order_id': INT, 'picking_id': INT, 'idempotency_key': STR, 'note': STR}, ['idempotency_key'])),
    'odoo.record_payment': (_record_payment, 'write', 'Staff (confirmed in Hadir): register a customer payment on an invoice',
                            _schema({'invoice_id': INT, 'amount_minor': INT, 'currency': STR, 'currency_digits': INT, 'journal_id': INT, 'reference': STR,
                                     'payment_date': STR, 'external_ref': STR, 'allow_partial': {'type': 'boolean'},
                                     'idempotency_key': STR, 'note': STR}, ['invoice_id', 'amount_minor', 'currency', 'currency_digits', 'idempotency_key'])),
    'odoo.create_customer': (_create_customer, 'write', 'Staff (confirmed in Hadir): create a customer',
                             _schema({'name': STR, 'phone': STR, 'email': STR, 'idempotency_key': STR, 'note': STR}, ['name', 'idempotency_key'])),
    'odoo.schedule_activity': (_schedule, 'write', 'Schedule an activity on a record', _schema({'res_model': STR, 'res_id': INT, 'summary': STR, 'date_deadline': STR, 'staff_user_id': INT, 'note': STR}, ['res_model', 'res_id', 'summary', 'date_deadline'])),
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
        env['hadir.pairing']._apply_widget_recommended(body.get('settings'))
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
            args = params.get('arguments') or {}
            seen_key = None
            if params.get('name') in STAFF_TOOLS:
                if not args.get('idempotency_key'):
                    return _json({'jsonrpc': '2.0', 'id': mid, 'result': {'isError': True, 'content': [
                        {'type': 'text', 'text': json.dumps({'error': 'idempotency_key_required'})}]}})
                seen_key = 'hadir_chat.tool.' + hashlib.sha256(f"{uid}:{params.get('name')}:{args['idempotency_key'][:64]}".encode()).hexdigest()[:40]
                done = _reserve(env, seen_key, uid)
                if done is not None:
                    return _json({'jsonrpc': '2.0', 'id': mid, 'result': {'isError': done.startswith('{"error"'), 'content': [{'type': 'text', 'text': done}]}})
            try:
                result = tool[0](env, args)
            except ToolRefused as e:
                env.cr.rollback()
                return _json({'jsonrpc': '2.0', 'id': mid, 'result': {'isError': True, 'content': [
                    {'type': 'text', 'text': json.dumps({'error': e.code, 'message': str(e)})}]}})
            except (AccessError, UserError, ValidationError, KeyError, ValueError) as e:
                env.cr.rollback()
                return _json({'jsonrpc': '2.0', 'id': mid, 'result': {'isError': True, 'content': [{'type': 'text', 'text': str(e)}]}})
            text = json.dumps(result, ensure_ascii=False, default=str)
            if seen_key:
                # Kept with the tool's own write, so a repeated idempotency_key returns this answer and does nothing.
                env.cr.execute("UPDATE ir_config_parameter SET value = %s, write_date = now() at time zone 'UTC' WHERE key = %s", (text, seen_key))
            return _json({'jsonrpc': '2.0', 'id': mid, 'result': {'content': [{'type': 'text', 'text': text}]}})
        return _json({'jsonrpc': '2.0', 'id': mid, 'error': {'code': -32601, 'message': 'method not found'}})
