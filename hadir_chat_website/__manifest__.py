# -*- coding: utf-8 -*-
{
    'name': 'WhatsApp Inbox Connector: Website live chat',
    'summary': 'Installed by itself with Website: Hadir Chat live chat and sales popup on your Odoo website, when you turn them on.',
    'version': '17.0.0.3.0',
    'category': 'Hidden',
    'author': 'Hadir Chat',
    'website': 'https://hadir.chat',
    'license': 'LGPL-3',
    'depends': ['hadir_chat', 'website'],
    'data': ['views/website_layout.xml'],
    'assets': {'web.assets_frontend': ['hadir_chat_website/static/src/js/hadir_widget.js']},
    'auto_install': True,
    'installable': True,
    'application': False,
}
