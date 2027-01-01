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
    // Who the visitor is: asked after every page load, never in the page (contract v6). Signed out, or someone else
    // on this browser: the chat identity is reset first.
    var SIGNED = "hadir_chat_identity";
    function remembered() {
        try {
            return window.localStorage.getItem(SIGNED) || "";
        } catch (error) {
            return "";
        }
    }
    function remember(identifier) {
        try {
            if (identifier) {
                window.localStorage.setItem(SIGNED, identifier);
            } else {
                window.localStorage.removeItem(SIGNED);
            }
        } catch (error) {
            // Private mode: asked again on each page anyway.
        }
    }
    function apply(hadir, user) {
        var before = remembered();
        var now = user && user.identifier && user.identifier_hash ? user.identifier : "";
        if (before && before !== now && typeof hadir.reset === "function") {
            hadir.reset();
        }
        if (now) {
            hadir.setUser(now, { name: user.name, email: user.email || undefined, identifier_hash: user.identifier_hash });
        }
        remember(now);
    }
    function identify(hadir) {
        if (!config.identityUrl || !window.fetch) {
            return;
        }
        window
            .fetch(config.identityUrl, { method: "POST", credentials: "same-origin", cache: "no-store" })
            .then(function (response) {
                return response.ok ? response.json() : { user: null };
            })
            .then(function (answer) {
                apply(hadir, answer && answer.user);
            })
            .catch(function () {
                // Offline or blocked: the chat works as for a visitor.
            });
    }
    window.addEventListener("hadir:ready", function () {
        var hadir = window.$hadir;
        if (!hadir) {
            return;
        }
        identify(hadir);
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
