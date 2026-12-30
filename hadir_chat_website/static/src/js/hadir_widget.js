/** @odoo-module ignore **/
// Hadir Chat on the Odoo website: start Hadir's chat window with what the page knows (the same browser side as the
// WordPress plugin). Nothing runs without the server's page data (the chat is off, unpaired, or this page is left out).
(function () {
    "use strict";
    var holder = document.getElementById("hadir_chat_page");
    if (!holder) {
        return;
    }
    var config;
    try {
        config = JSON.parse(holder.getAttribute("data-config") || "null");
    } catch (error) {
        return;
    }
    if (!config || !config.websiteToken || String(config.baseUrl).indexOf("https://") !== 0) {
        return;
    }
    if (!config.showOnMobile && window.matchMedia && window.matchMedia("(max-width: 767px)").matches) {
        return;
    }
    window.hadirSettings = Object.assign({}, window.hadirSettings, { locale: config.locale, position: config.dir === "rtl" ? "left" : "right" });
    window.addEventListener("hadir:ready", function () {
        var hadir = window.$hadir;
        if (!hadir) {
            return;
        }
        if (config.user && config.user.identifier && config.user.identifier_hash) {
            hadir.setUser(config.user.identifier, {
                name: config.user.name,
                email: config.user.email || undefined,
                identifier_hash: config.user.identifier_hash,
            });
        }
        var attrs = { page_url: window.location.href, page_title: document.title, source: config.source || "odoo" };
        var ctx = config.context || {};
        ["product_id", "product_name"].forEach(function (key) {
            if (ctx[key]) {
                attrs[key] = ctx[key];
            }
        });
        hadir.setConversationCustomAttributes(attrs);
    });
    var script = document.createElement("script");
    script.src = config.baseUrl + config.sdkPath;
    script.defer = true;
    script.async = true;
    script.onload = function () {
        if (window.hadirSDK) {
            window.hadirSDK.run({ websiteToken: config.websiteToken, baseUrl: config.baseUrl });
        }
    };
    document.body.appendChild(script);
})();
