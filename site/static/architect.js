// "Идеи в обновлениях" tab: a searchable list of news. It only picks the news;
// what was done and who asked for it is shown on the news page itself
(() => {
    const box = document.getElementById("architect-box");
    // the admin turned the section off, there is nothing to fill
    if (!box) return;

    const searchInput = document.getElementById("patchnote-search");
    const list = document.getElementById("patchnote-list");
    const totalLabel = document.getElementById("patchnote-total");
    const moreBtn = document.getElementById("patchnote-more");
    const pageSize = 20;
    const saved = siteNavigation.get("updates");
    if (saved?.query) searchInput.value = saved.query;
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
        link.href = `/news/${item.news_id}?lang=${item.lang}`;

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
        count.textContent = `${item.with_ideas} из ${item.patchnotes}`;
        count.title = "Патчноуты с идеями игроков / всего патчноутов";
        count.setAttribute("aria-label", `${item.with_ideas} из ${item.patchnotes} патчноутов с идеями игроков`);
        body.appendChild(title);
        body.appendChild(date);
        link.appendChild(body);
        link.appendChild(count);
        return link;
    }

    async function loadPage(reset) {
        if (!reset && loading) return;
        loading = true;
        const requestId = ++latestRequest;
        const page = reset ? 1 : currentPage + 1;
        if (reset) moreBtn.classList.add("hidden");

        const params = new URLSearchParams({ page: page, page_size: pageSize });
        params.set("lang", new URLSearchParams(window.location.search).get("lang") || "ru");
        const query = searchInput.value.trim();
        if (query) params.set("query", query);

        let data;
        try {
            const response = await fetch(`/api/updates?${params}`);
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
            data = await response.json();
            if (requestId !== latestRequest) return;
        } catch {
            if (requestId === latestRequest) {
                totalLabel.textContent = "Не удалось загрузить обновления";
                retryReset = reset;
                moreBtn.textContent = "Повторить";
                moreBtn.classList.remove("hidden");
            }
            return;
        } finally {
            if (requestId === latestRequest) loading = false;
        }

        retryReset = false;
        if (reset) list.innerHTML = "";
        data.items.forEach((item) => list.appendChild(newsCard(item)));
        currentPage = data.page;
        if (!restoring) siteNavigation.set("updates", { query: searchInput.value, pages: currentPage });
        totalLabel.textContent = `Найдено: ${data.total} ${pluralize(data.total, ["новость", "новости", "новостей"])}`;

        const left = data.total - currentPage * pageSize;
        moreBtn.textContent = `Показать ещё (${Math.min(pageSize, left)})`;
        moreBtn.classList.toggle("hidden", left <= 0);
    }

    searchInput.addEventListener("input", () => {
        siteNavigation.set("updates", { query: searchInput.value, pages: 1 });
        clearTimeout(searchTimer);
        searchTimer = setTimeout(() => loadPage(true), 300);
    });
    moreBtn.addEventListener("click", () => loadPage(retryReset));

    // nothing is fetched until the tab is opened for the first time
    let started = false;
    document.querySelector('.tab-btn[data-tab="3"]').addEventListener("click", () => {
        if (started) return;
        started = true;
        (async () => {
            await loadPage(true);
            const target = Number.isInteger(saved?.pages) ? saved.pages : 1;
            while (currentPage > 0 && currentPage < target && !moreBtn.classList.contains("hidden")) {
                const before = currentPage;
                await loadPage(false);
                if (currentPage === before) break;
            }
            restoring = false;
            siteNavigation.set("updates", { query: searchInput.value, pages: currentPage });
            siteNavigation.restoreScroll();
        })();
    });
})();
