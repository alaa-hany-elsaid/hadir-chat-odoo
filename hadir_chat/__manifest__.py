# -*- coding: utf-8 -*-
{
    'name': 'WhatsApp Inbox Connector',
    'summary': 'Connect Odoo to the Hadir Chat inbox: WhatsApp, Instagram, Messenger and live chat with each customer\'s Odoo orders, invoices and contacts, WhatsApp messages and templates from Odoo, contact sync, and «حاضر AI» replies. Free, full Arabic.',
    'description': 'Connects Odoo to Hadir Chat (hadir.chat). Your team answers WhatsApp, Instagram, Messenger and live chat in one inbox and sees '
                   'each customer\'s Odoo orders, deliveries and invoices beside the conversation. Send WhatsApp messages and '
                   'approved templates from customers, sales orders and invoices; keep customers in step with Hadir Chat contacts; '
                   'let «حاضر AI» read orders and invoices for the customer who asks. Free module, LGPL-3.',
    'version': '20.0.0.3.0',
    'category': 'Sales/CRM',
    'author': 'Hadir Chat',
    'website': 'https://hadir.chat',
    'license': 'LGPL-3',
    'depends': ['base', 'mail', 'sale_management', 'account', 'stock'],
    'data': [
        'security/hadir_security.xml',
        # Odoo 20: access rights and record rules are one model, ir.access (security/ir.access.csv).
        'security/ir.access.csv',
        'data/hadir_cron.xml',
        'views/res_config_settings_views.xml',
        'wizard/hadir_send_message_views.xml',
        'wizard/hadir_conversations_views.xml',
        'views/res_partner_views.xml',
        'views/sale_order_views.xml',
        'views/account_move_views.xml',
        'views/stock_picking_views.xml',
        'views/res_users_views.xml',
    ],
    'assets': {'web.assets_backend': ['hadir_chat/static/src/scss/hadir_chat.scss']},
    'uninstall_hook': 'uninstall_hook',
    'images': ['static/description/main_screenshot.png'],
    # Listed under Odoo's default «Apps» filter: merchants are told to install it from the Apps list.
    'application': True,
    'installable': True,
}
