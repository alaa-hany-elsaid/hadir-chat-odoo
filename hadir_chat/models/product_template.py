# -*- coding: utf-8 -*-
"""A product's image for Hadir (owner, 2026-12-31, agreed with Session 4): products that are not published in an online
shop can still go to a customer as a card. Hadir shows the product at its sale price and needs its picture; there is no
shop page to take it from, so the module hands it over. Only the image: never a cost, a valuation or a buying price."""
import base64

from odoo import _, api, models
from lxml import etree, html as lxml_html

from odoo.tools import html2plaintext
from odoo.exceptions import AccessError

SIZES = (128, 256, 512, 1024)


def _mimetype(data):
    head = data[:12]
    if head.startswith(b'\x89PNG'):
        return 'image/png'
    if head.startswith(b'\xff\xd8'):
        return 'image/jpeg'
    if head[:4] == b'RIFF' and head[8:12] == b'WEBP':
        return 'image/webp'
    if head.startswith(b'GIF8'):
        return 'image/gif'
    return 'application/octet-stream'


def _company_domain(user):
    """Products of no company or of one the technical user belongs to (the companies this pairing connects): the
    superuser reads below would otherwise skip Odoo's multi-company rules (Session 4, 2026-12-31)."""
    return ['|', ('company_id', '=', False), ('company_id', 'in', user.company_ids.ids)]

def _storable(template):
    """Odoo counts its stock: «Storable» (16/17 detailed_type 'product', 18+ is_storable)."""
    if 'is_storable' in template._fields:
        return bool(template.is_storable)
    return getattr(template, 'detailed_type', getattr(template, 'type', '')) == 'product'


def _plain(html_text):
    """The words of an HTML field, nothing else (html2plaintext would add * and [links] for a customer to read)."""
    if not html_text or not str(html_text).strip():
        return ''
    try:
        return lxml_html.fromstring(str(html_text)).text_content()
    except (ValueError, etree.ParserError):
        return html2plaintext(str(html_text))


def _description(template):
    """What a customer may read: the website description first (description_ecommerce from Odoo 17, website_description
    on 16), then the sale description. NEVER `description`: in Odoo that is «Internal Notes», for staff only (owner,
    2027-01-02)."""
    website = 'description_ecommerce' if 'description_ecommerce' in template._fields else 'website_description'
    text = _plain(template[website]) if website in template._fields else ''
    if not text.strip():
        text = template.description_sale or ''
    return ' '.join(str(text).split())[:2000]


def _details(template):
    lines = template.attribute_line_ids.filtered(lambda line: line.attribute_id.create_variant != 'no_variant')
    options = [{'name': line.attribute_id.name, 'values': line.value_ids.mapped('name')} for line in lines]
    currency = template.currency_id or template.env.company.currency_id
    counted = _storable(template) and 'qty_available' in template.product_variant_ids._fields
    variants = []
    for variant in template.product_variant_ids[:200]:
        values = {v.attribute_id.name: v.name for v in variant.product_template_attribute_value_ids
                  if v.attribute_id.create_variant != 'no_variant'}
        variants.append({'id': variant.id, 'values': values,
                         'price': '%.*f' % (currency.decimal_places, variant.lst_price), 'currency': currency.name,
                         'stock': variant.qty_available if counted else None, 'sku': variant.default_code or None})
    return {'description': _description(template), 'options': options, 'variants': variants}



def _pos_helpers(env):
    """Odoo's own products, never offered to a customer: POS's tip and discount products (pos.config), and every product
    an Odoo module created (gift card, eWallet top-up, donation, delivery…). A merchant's products have no external id,
    or one whose prefix is not an installed or known module (an export, an import, a migration)."""
    ids = set()
    if 'pos.config' in env:
        configs = env['pos.config'].sudo().search([])
        for field in ('tip_product_id', 'discount_product_id'):
            if field in configs._fields:
                ids |= set(configs.mapped(f'{field}.product_tmpl_id').ids)
    # Only a real module's records: a CSV import with ids like «oldshop.product_12» stores «oldshop» as the module name,
    # and those are the merchant's own products (Session 4).
    modules = env['ir.module.module'].sudo().search([]).mapped('name')
    data = env['ir.model.data'].sudo().search([('model', 'in', ('product.template', 'product.product')),
                                               ('module', 'in', modules)])
    templates = {d.res_id for d in data if d.model == 'product.template'}
    variants = [d.res_id for d in data if d.model == 'product.product']
    if variants:
        templates |= set(env['product.product'].sudo().with_context(active_test=False).browse(variants).exists().mapped('product_tmpl_id').ids)
    return list(ids | templates)

class ProductTemplate(models.Model):
    _inherit = 'product.template'

    @api.model
    def hadir_product_image(self, product_id, size=512):
        """{mimetype, data (base64), write_date} for one product that is active and for sale, at most `size` pixels
        (128, 256, 512 or 1024); {error: not_found | not_for_sale | no_image} otherwise. Hadir's AI or automation user only."""
        user = self.env.user
        if not (user.has_group('hadir_chat.group_hadir_ai_read') or user.has_group('hadir_chat.group_hadir_automation')):
            raise AccessError(_('Only Hadir Chat may ask for this.'))
        size = max((s for s in SIZES if s <= int(size or 512)), default=128)
        product = self.with_context(active_test=False).browse(int(product_id)).exists()
        if not product or not product.sudo().filtered_domain(_company_domain(user)):
            return {'error': 'not_found'}
        if not product.active or not product.sale_ok:
            return {'error': 'not_for_sale'}
        raw = product.sudo()[f'image_{size}']
        if not raw:
            return {'error': 'no_image'}
        # Odoo 20 reads a BinaryValue (raw bytes in .content); 16-19 read base64 bytes.
        data = raw.content if hasattr(raw, 'content') else base64.b64decode(raw)
        if not data:
            return {'error': 'no_image'}
        return {'mimetype': _mimetype(data), 'data': base64.b64encode(data).decode(),
                'write_date': product.write_date.isoformat() if product.write_date else None}

    @api.model
    def hadir_stock(self, product_ids):
        """{template id: quantity on hand} for active products for sale that Odoo counts in stock, None for one it does not
        count (a service, a consumable). Hadir's AI or automation user only. Read with Odoo's own computation as the
        superuser: qty_available needs stock moves, which the read-only user is never given (final round 2026-12-31:
        every product read with qty_available was refused). Only the number: never a cost, a location or a move."""
        user = self.env.user
        if not (user.has_group('hadir_chat.group_hadir_ai_read') or user.has_group('hadir_chat.group_hadir_automation')):
            raise AccessError(_('Only Hadir Chat may ask for this.'))
        ids = [int(i) for i in (product_ids or [])][:200]
        products = self.sudo().with_context(active_test=False).browse(ids).exists().filtered(lambda p: p.active and p.sale_ok)
        products = products.filtered_domain(_company_domain(user))
        counted_field = 'is_storable' if 'is_storable' in products._fields else 'detailed_type' if 'detailed_type' in products._fields else 'type'
        out = {}
        for product in products:
            value = product[counted_field]
            counted = value is True or value == 'product'
            out[str(product.id)] = float(product.qty_available) if counted and 'qty_available' in product._fields else None
        return out

    @api.model
    def hadir_product_details(self, template_ids=None):
        """What «حاضر AI» says about sizes, colours and stock (contract v6.9, owner 2027-01-02), read-only:
        {"<template_id>": {description, options: [{name, values}], variants: [{id, values: {option: value}, price,
        currency, stock, sku}]}}. At most 50 templates and 200 variants each; a template that is missing, archived or
        not for sale is left out. description: the website description, else the sale one, as plain text (≤ 2000);
        never the «Internal Notes» (`description`).
        price: the variant's sale price with its extras, in the company currency, as text; stock: on hand, or None
        when Odoo does not count it. Never a cost or a buying price. Hadir's AI or automation user only."""
        user = self.env.user
        if not (user.has_group('hadir_chat.group_hadir_ai_read') or user.has_group('hadir_chat.group_hadir_automation')):
            raise AccessError(_('Only Hadir Chat may ask for this.'))
        ids = [int(i) for i in (template_ids or [])][:50]
        if not ids:
            return {}
        rows = self.sudo().search([('id', 'in', ids), ('sale_ok', '=', True), ('active', '=', True)] + _company_domain(user))
        return {str(t.id): _details(t) for t in rows}

    @api.model
    def hadir_unpublished(self, query=None, ids=None, limit=10):
        """Products for sale that are not published on the website, for Hadir's «إرسال منتجات غير منشورة» (owner,
        2026-12-31): [{id, name, list_price, currency, default_code, quantity}], quantity None when Odoo does not count
        it. Hadir's AI or automation user only. Read as the superuser: on Odoo 16 the read-only user is a portal user, and
        the website's portal rule shows it published products only (final round). The sale price only: never a cost,
        a vendor price or a valuation."""
        user = self.env.user
        if not (user.has_group('hadir_chat.group_hadir_ai_read') or user.has_group('hadir_chat.group_hadir_automation')):
            raise AccessError(_('Only Hadir Chat may ask for this.'))
        domain = [('sale_ok', '=', True), ('active', '=', True)] + _company_domain(user)
        helpers = _pos_helpers(self.env)
        if helpers:
            domain.append(('id', 'not in', helpers))
        if 'is_published' in self._fields:
            domain.append(('is_published', '=', False))
        if ids:
            domain.append(('id', 'in', [int(i) for i in ids][:50]))
        if query:
            q = str(query)[:80]
            domain += ['|', ('name', 'ilike', q), ('default_code', 'ilike', q)]
        rows = self.sudo().search(domain, limit=max(1, min(int(limit or 10), 50)), order='name, id')
        stock = self.hadir_stock(rows.ids) if 'qty_available' in rows._fields else {}
        return [{'id': r.id, 'name': r.name, 'list_price': r.list_price, 'currency': r.currency_id.name,
                 'default_code': r.default_code or False, 'quantity': stock.get(str(r.id))} for r in rows]

