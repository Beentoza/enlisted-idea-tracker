// "Идеи в обновлениях" tab: a searchable list of news. It only picks the news;
// what was done and who asked for it is shown on the news page itself
(() => {
    const box = document.getElementById("architect-box");
    // the admin turned the section off, there is nothing to fill
    if (!box) return;

    const searchInput = document.getElementById("patchnote-search");
    const mode = document.getElementById("patchnote-search-mode");
    const kind = document.getElementById("patchnote-search-kind");
    const types = {feature: siteText("Новое", "New features"), balance: siteText("Баланс", "Balance"), bugfix: siteText("Исправления", "Fixes")};
    const list = document.getElementById("patchnote-list");
    const totalLabel = document.getElementById("patchnote-total");
    const moreBtn = document.getElementById("patchnote-more");
    const pageSize = 20;
    const saved = siteNavigation.get("updates");
    if (saved?.query) searchInput.value = saved.query;
    if (saved?.mode === "patchnotes") mode.value = saved.mode;
    if (types[saved?.kind]) kind.value = saved.kind;
    function syncControls() {
        kind.hidden = mode.value !== "patchnotes";
        searchInput.placeholder = mode.value === "patchnotes" ? siteText("Текст патчноута, например MP 40", "Patch note text, e.g. MP 40") : siteText("Поиск по новостям", "Search news");
        searchInput.setAttribute("aria-label", mode.value === "patchnotes" ? siteText("Поиск по тексту патчноута", "Search patch note text") : siteText("Поиск по новостям", "Search news"));
    }
    syncControls();
    function saveView(pages) {
        siteNavigation.set("updates", {query: searchInput.value, mode: mode.value, kind: kind.value, pages});
    }
    let restoring = true;
    let loading = false;
    let retryReset = false;
    let currentPage = 0;
    let searchTimer = null;
    // every load gets a number; a response that isn't the latest one is dropped, otherwise
    // a slow answer for "обн" could arrive after the one for "обновление" and overwrite it
    let latestRequest = 0;

    function newsCard(item) {
        const link = document.createElement("a");
        link.className = "update-row";
        link.href = siteUrl(`/news/${item.news_id}?lang=${item.lang}`);

        const body = document.createElement("div");
        body.className = "update-row-body";
        const title = document.createElement("div");
        title.className = "update-row-title";
        title.textContent = item.title;
        const date = document.createElement("div");
        date.className = "update-row-date";
        date.textContent = formatDate(item.published_at);
        const count = document.createElement("span");
        count.className = "update-row-count";
        count.textContent = `${item.with_ideas} ${siteText("из", "of")} ${item.patchnotes}`;
        count.title = siteText("Патчноуты с идеями игроков / всего патчноутов", "Patch notes matching player ideas / all patch notes");
        count.setAttribute("aria-label", count.textContent + siteText(" патчноутов с идеями игроков", " patch notes match player ideas"));
        body.appendChild(title);
        body.appendChild(date);
        link.appendChild(body);
        link.appendChild(count);
        return link;
    }

    function patchnoteCard(item) {
        const link = document.createElement("a");
        link.className = "update-row patchnote-search-result";
        link.href = siteUrl(`/news/${item.news_id}?lang=${item.lang}#pn-${item.patchnote_id}`);
        const body = document.createElement("div");
        body.className = "update-row-body";
        const text = document.createElement("div");
        text.className = "update-row-title";
        text.textContent = item.patchnote;
        const meta = document.createElement("div");
        meta.className = "update-row-date";
        meta.textContent = `${types[item.type] || item.type} · ${formatDate(item.published_at.slice(0, 10))} · ${item.title}`;
        body.append(text, meta);
        link.appendChild(body);
        return link;
    }

    async function loadPage(reset) {
        if (!reset && loading) return;
        loading = true;
        const requestId = ++latestRequest;
        const page = reset ? 1 : currentPage + 1;
        if (reset) moreBtn.classList.add("hidden");

        const params = new URLSearchParams({ page: page, page_size: pageSize });
        params.set("lang", siteLanguage);
        const query = searchInput.value.trim();
        if (query) params.set("query", query);
        const searchingPatchnotes = mode.value === "patchnotes";
        if (searchingPatchnotes && kind.value) params.set("kind", kind.value);

        let data;
        try {
            const path = searchingPatchnotes ? "/api/patchnotes/search" : "/api/updates";
            const response = await fetch(siteUrl(`${path}?${params}`));
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
            data = await response.json();
            if (requestId !== latestRequest) return;
        } catch {
            if (requestId === latestRequest) {
                totalLabel.textContent = siteText("Не удалось загрузить результаты", "Could not load results");
                retryReset = reset;
                moreBtn.textContent = siteText("Повторить", "Retry");
                moreBtn.classList.remove("hidden");
            }
            return;
        } finally {
            if (requestId === latestRequest) loading = false;
        }

        retryReset = false;
        if (reset) list.innerHTML = "";
        data.items.forEach((item) => list.appendChild(searchingPatchnotes ? patchnoteCard(item) : newsCard(item)));
        currentPage = data.page;
        if (!restoring) saveView(currentPage);
        const noun = searchingPatchnotes
            ? sitePlural(data.total, ["патчноут", "патчноута", "патчноутов"], ["patch note", "patch notes"])
            : sitePlural(data.total, ["новость", "новости", "новостей"], ["article", "articles"]);
        totalLabel.textContent = data.total ? `${siteText("Найдено:", "Found:")} ${data.total} ${noun}` : siteText("Ничего не найдено", "No results");

        const left = data.total - currentPage * pageSize;
        moreBtn.textContent = siteText("Показать ещё", "Show more");
        moreBtn.classList.toggle("hidden", left <= 0);
    }

    function searchChanged(immediate = false) {
        restoring = false;
        latestRequest++;
        loading = false;
        currentPage = 0;
        list.innerHTML = "";
        moreBtn.classList.add("hidden");
        totalLabel.textContent = siteText("Поиск…", "Searching…");
        saveView(1);
        clearTimeout(searchTimer);
        searchTimer = setTimeout(() => loadPage(true), immediate ? 0 : 300);
    }
    searchInput.addEventListener("input", () => searchChanged());
    mode.addEventListener("change", () => { syncControls(); searchChanged(true); });
    kind.addEventListener("change", () => searchChanged(true));
    moreBtn.addEventListener("click", () => loadPage(retryReset));

    // nothing is fetched until the tab is opened for the first time
    let started = false;
    document.querySelector('.tab-btn[data-tab="3"]').addEventListener("click", () => {
        if (started) return;
        started = true;
        (async () => {
            await loadPage(true);
            if (!restoring) return;
            const target = Number.isInteger(saved?.pages) ? saved.pages : 1;
            while (currentPage > 0 && currentPage < target && !moreBtn.classList.contains("hidden")) {
                const before = currentPage;
                await loadPage(false);
                if (!restoring) return;
                if (currentPage === before) break;
            }
            restoring = false;
            saveView(currentPage);
            siteNavigation.restoreScroll();
        })();
    });
})();
