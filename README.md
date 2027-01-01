# Hadir Chat – Omnichannel Inbox & AI Sales for Odoo

> حاضر شات: كل قنواتك في صندوق واحد، من واتساب وإنستغرام وماسنجر وتليجرام لمحادثة الموقع، ومعاها حاضر AI بيرد ويبيع ويحصّل من داخل Odoo

A free Odoo module (LGPL-3) that connects Odoo to [Hadir Chat](https://hadir.chat): your customers' WhatsApp, Instagram, Messenger and live-chat conversations in one inbox, with their Odoo orders, invoices and contacts beside each conversation.

- **Supported versions:** Odoo 16, 17, 18, 19 and 20 (Community and Enterprise), one branch per version. This branch is for **Odoo 19.0**.
- **Depends on** Odoo Community modules only: `base`, `mail`, `sale_management`, `account`, `stock`.

## Install

1. Copy the `hadir_chat` folder into your Odoo addons path (or add this repository's `19.0` branch to it).
2. Restart Odoo and update the apps list (Apps → Update Apps List, in developer mode).
3. Search for **Hadir Chat** and install it.

## Connect

1. In Hadir Chat, open Settings → Integrations → Odoo → «ربط وحدة حاضر» and copy the pairing code (`HOP-…`, valid 30 minutes, once).
2. In Odoo, open Settings → Hadir Chat, paste the code and press **Pair**. Only a system administrator can pair.
3. Each employee who wants to work from Hadir Chat with their own Odoo access turns on «Use Hadir Chat with my Odoo access» in their own preferences.

To disconnect, press **Disconnect** in Settings → Hadir Chat: every key the module made is revoked at once, even if Hadir Chat cannot be reached. Uninstalling the module does the same.

## What it does

- Sends new and changed customers to Hadir Chat (optional), and shows each conversation's Odoo orders, deliveries and invoices to your team.
- Lets your team, and «حاضر AI» when you allow it, read orders, stock and invoices through your own Odoo access rights, and create quotations, leads, notes and activities.
- A **WhatsApp** button on customers, sales orders and invoices sends a message or an approved template through Hadir Chat (needs the «Hadir Chat: send WhatsApp» group).

## Security

- The module talks only to `https://app.hadir.chat`. A test address can be set only in the Odoo server's configuration file (`hadir_chat_engine_url`).
- Pairing, disconnecting and sending employees are for system administrators, checked inside the module.
- No employee gets a key unless they turn on the option themselves; turning it off revokes their key.
- «حاضر AI» is a portal-type user with read-only access to the listed records (customer invoices only).
- Saving in Odoo never waits for Hadir Chat: customers and updates are sent after saving and retried.

## Support

[hadir.chat](https://hadir.chat) · License: LGPL-3

---

<div dir="rtl">

# حاضر شات لأودو

وحدة أودو مجانية (رخصة LGPL-3) تربط أودو بـ [حاضر شات](https://hadir.chat): محادثات عملائك في واتساب وإنستغرام وماسنجر والدردشة المباشرة في صندوق وارد واحد، ومعها طلباتهم وفواتيرهم وجهات اتصالهم من أودو بجانب كل محادثة.

- **الإصدارات المدعومة:** أودو 16 و17 و18 و19 و20 (المجتمعي والمؤسسي)، فرع لكل إصدار. هذا الفرع لـ **أودو 19.0**.
- **تعتمد** على وحدات أودو المجتمعية فقط: `base` و`mail` و`sale_management` و`account` و`stock`.

## التثبيت

1. انسخ مجلد `hadir_chat` إلى مسار الإضافات في أودو (أو أضف فرع `19.0` من هذا المستودع إليه).
2. أعد تشغيل أودو وحدّث قائمة التطبيقات (التطبيقات ← تحديث قائمة التطبيقات، في وضع المطوّر).
3. ابحث عن **Hadir Chat** وثبّتها.

## الربط

1. في حاضر شات افتح الإعدادات ← التكاملات ← Odoo ← «ربط وحدة حاضر» وانسخ رمز الربط (`HOP-…`، صالح 30 دقيقة ولمرة واحدة).
2. في أودو افتح الإعدادات ← Hadir Chat، والصق الرمز واضغط **Pair**. الربط لمدير النظام فقط.
3. كل موظف يريد العمل من حاضر شات بصلاحياته في أودو يفعّل «Use Hadir Chat with my Odoo access» من تفضيلاته.

لإلغاء الربط اضغط **Disconnect** في الإعدادات ← Hadir Chat: تُلغى فورًا كل المفاتيح التي أنشأتها الوحدة حتى لو تعذّر الوصول إلى حاضر شات. وحذف الوحدة يفعل الشيء نفسه.

## ماذا تفعل

- ترسل العملاء الجدد والمعدّلين إلى حاضر شات (اختياري)، وتعرض لفريقك طلبات أودو وشحناته وفواتيره في كل محادثة.
- تتيح لفريقك، ولـ «حاضر AI» إن سمحت، قراءة الطلبات والمخزون والفواتير بصلاحياتك في أودو، وإنشاء عروض الأسعار والعملاء المحتملين والملاحظات والأنشطة.
- زر **WhatsApp** على العملاء وأوامر البيع والفواتير يرسل رسالة أو قالبًا معتمدًا عبر حاضر شات (يحتاج مجموعة «Hadir Chat: send WhatsApp»).

## الأمان

- تتصل الوحدة بـ `https://app.hadir.chat` فقط، ولا يُضبط عنوان تجريبي إلا في ملف إعدادات خادم أودو (`hadir_chat_engine_url`).
- الربط وإلغاؤه وإرسال الموظفين لمدير النظام، ويُتحقق من ذلك داخل الوحدة.
- لا يحصل موظف على مفتاح إلا إذا فعّل الخيار بنفسه، وإيقافه يلغي مفتاحه.
- «حاضر AI» مستخدم من نوع البوابة بصلاحية قراءة فقط على السجلات المحددة (فواتير العملاء فقط).
- الحفظ في أودو لا ينتظر حاضر شات أبدًا: تُرسل البيانات بعد الحفظ ويُعاد المحاولة.

## الدعم

[hadir.chat](https://hadir.chat) · الرخصة: LGPL-3

</div>
