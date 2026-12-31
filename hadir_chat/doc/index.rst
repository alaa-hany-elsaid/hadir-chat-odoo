==================================================
Hadir Chat – Omnichannel Inbox & AI Sales for Odoo
==================================================

This module connects Odoo 20.0 to `Hadir Chat <https://hadir.chat>`_.

Install
=======

1. Put the ``hadir_chat`` folder in your addons path.
2. Restart Odoo and update the apps list (developer mode, Apps, Update Apps List).
3. Install **Hadir Chat**. It depends only on Odoo Community modules: base, mail, sale_management, account, stock.

Connect
=======

1. In Hadir Chat: Settings, Integrations, Odoo, «ربط وحدة حاضر». Copy the pairing code (``HOP-...``, valid 30 minutes, once).
2. In Odoo: Settings, Hadir Chat. Paste the code and press **Pair** (system administrators only).
3. Each employee who wants to work from Hadir Chat with their own Odoo access turns on
   «Use Hadir Chat with my Odoo access» in their own preferences.

What syncs
==========

* Nothing is sent before an administrator pairs on purpose.
* When you pair: the Odoo address, company name and currency, keys for the module's two technical users, and the
  list of internal users (login, email, name, active) so Hadir Chat can match them to your team.
* Customers (name, phone, email) when they are created or changed, if «Send new and changed customers» is on.
* Short change notices for sales orders, deliveries, invoices and users, so Hadir Chat re-reads them with its own key.
* Hadir Chat and «حاضر AI» read orders, stock and invoices through the access rights of the key they use.
  «حاضر AI» has read-only access to the listed records and customer invoices only.

Disconnect
==========

Press **Disconnect** in Settings, Hadir Chat. Every key the module made is revoked at once, even if Hadir Chat
cannot be reached. Uninstalling the module does the same and switches the module's two users off.

العربية
=======

**التثبيت:** ضع مجلد ``hadir_chat`` في مسار الإضافات، وأعد تشغيل أودو وحدّث قائمة التطبيقات، ثم ثبّت **Hadir Chat**.

**الربط:** في حاضر شات افتح الإعدادات ثم التكاملات ثم Odoo ثم «ربط وحدة حاضر» وانسخ رمز الربط. وفي أودو افتح الإعدادات
ثم Hadir Chat والصق الرمز واضغط **Pair** (لمدير النظام فقط). ويفعّل كل موظف «Use Hadir Chat with my Odoo access» من تفضيلاته.

**ما يُزامن:** لا يُرسل شيء قبل أن يربط المدير عمدًا. عند الربط يُرسل عنوان أودو واسم الشركة وعملتها ومفاتيح مستخدمَي الوحدة وقائمة المستخدمين الداخليين (اسم الدخول والبريد والاسم). ثم العملاء (الاسم والجوال والبريد) عند إنشائهم أو تعديلهم إن فُعّل الخيار،
وإشعارات قصيرة بتغيّر الطلبات والشحنات والفواتير. ويقرأ حاضر شات و«حاضر AI» البيانات بصلاحيات المفتاح المستخدم فقط.

**إلغاء الربط:** اضغط **Disconnect** في الإعدادات ثم Hadir Chat، فتُلغى كل مفاتيح الوحدة فورًا، وحذف الوحدة يفعل الشيء نفسه.
