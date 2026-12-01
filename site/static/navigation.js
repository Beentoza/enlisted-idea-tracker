// Only view settings live in sessionStorage/history; API rows and visibility are reloaded.
const siteNavigation = (() => {
    const home = isSiteHome();
    const key = siteLanguage === "en" ? "forum.homeView.en" : "forum.homeView";
    const defaultTab = document.body.dataset.initialTab || "0";
    const landingTab = new URLSearchParams(location.search).get("tab") || defaultTab;
    function readStorage(name) {
        try { return JSON.parse(sessionStorage.getItem(name) || "null"); } catch { return null; }
    }
    function store(name, value) {
        try { sessionStorage.setItem(name, JSON.stringify(value)); } catch { /* storage is optional */ }
    }
    const saved = history.state?.forumView || (home ? readStorage(key) : null);
    const view = saved ? { ...saved } : {};
    const entryId = history.state?.forumEntry || crypto.randomUUID();
    if (home) history.replaceState({ ...history.state, forumEntry: entryId }, "");
    const scrollKey = "forum.scroll:" + entryId;
    const savedScroll = readStorage(scrollKey);
    const restoreY = savedScroll?.tab === landingTab ? savedScroll.y : saved?.tab === landingTab ? saved.scroll || 0 : 0;
    const referrer = document.referrer ? new URL(document.referrer) : null;
    const sameLanguagePath = path => (path === "/en" || path.startsWith("/en/")) === (siteLanguage === "en");
    const canGoBack = history.state?.forumBack ?? (referrer?.origin === location.origin
        && referrer.pathname !== location.pathname && sameLanguagePath(referrer.pathname));
    if (!home) history.replaceState({ ...history.state, forumBack: canGoBack }, "");
    if (home) history.scrollRestoration = "manual";
    function save() {
        if (!home) return;
        view.tab = new URLSearchParams(location.search).get("tab") || defaultTab;
        view.scroll = window.scrollY;
        history.replaceState({ ...history.state, forumView: view }, "");
        store(key, view);
        store(scrollKey, { tab: view.tab, y: view.scroll });
    }
    window.addEventListener("pagehide", save);
    let scrollPending = false;
    window.addEventListener("scroll", () => {
        if (!home || scrollPending) return;
        scrollPending = true;
        requestAnimationFrame(() => {
            scrollPending = false;
            store(scrollKey, { tab: new URLSearchParams(location.search).get("tab") || defaultTab, y: window.scrollY });
        });
    }, { passive: true });
    document.addEventListener("click", event => {
        const link = event.target.closest("a[href]");
        if (!link || link.hasAttribute("download")) return;
        const url = new URL(link.href, location.href);
        if (url.origin !== location.origin || url.pathname === location.pathname) return;
        save();
        store("forum.previous:" + url.pathname, location.pathname + location.search + location.hash);
    }, true);
    document.querySelectorAll("[data-back]").forEach(link => {
        const previous = readStorage("forum.previous:" + location.pathname);
        if (typeof previous === "string" && previous.startsWith("/") && !previous.startsWith("//")
                && sameLanguagePath(new URL(previous, location.href).pathname)) link.href = previous;
        link.addEventListener("click", event => {
            if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
            if (history.length > 1 && canGoBack) {
                event.preventDefault();
                history.back();
            }
        });
    });
    return {
        get: name => view[name],
        set: (name, value) => { view[name] = value; save(); },
        restoreScroll: () => requestAnimationFrame(() => requestAnimationFrame(() => {
            window.scrollTo(0, restoreY);
            save();
        })),
    };
})();
