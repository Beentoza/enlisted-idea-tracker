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
    let currentPage = 0;
    let searchTimer = null;
    // every load gets a number; a response that isn't the latest one is dropped, otherwise
    // a slow answer for "обн" could arrive after the one for "обновление" and overwrite it
    let latestRequest = 0;

    function newsCard(item) {
        const link = document.createElement("a");
        link.className = "architect-topic patchnote";
        link.href = `/news/${item.news_id}?lang=${item.lang}`;

        const body = document.createElement("div");
        body.className = "patchnote-body";
        const title = document.createElement("div");
        title.className = "architect-topic-title";
        title.textContent = item.title;
        const date = document.createElement("div");
        date.className = "architect-news-meta";
        // "из 1 патчноута / из 5 патчноутов": after "из" both 2–4 and 5+ take the plural genitive
        const lines = pluralize(item.patchnotes, ["патчноута", "патчноутов", "патчноутов"]);
        date.textContent = `${formatDate(item.published_at)} · *${item.with_ideas} из ${item.patchnotes} ${lines} — идеи игроков`;
        body.appendChild(title);
        body.appendChild(date);
        link.appendChild(body);
        return link;
    }

    async function loadPage(reset) {
        const requestId = ++latestRequest;
        const page = reset ? 1 : currentPage + 1;
        if (reset) moreBtn.classList.add("hidden");

        const params = new URLSearchParams({ page: page, page_size: pageSize });
        params.set("lang", new URLSearchParams(window.location.search).get("lang") || "ru");
        const query = searchInput.value.trim();
        if (query) params.set("query", query);

        const response = await fetch(`/api/updates?${params}`);
        if (requestId !== latestRequest || !response.ok) return;
        const data = await response.json();

        if (reset) list.innerHTML = "";
        data.items.forEach((item) => list.appendChild(newsCard(item)));
        currentPage = data.page;
        totalLabel.textContent = `Найдено: ${data.total} ${pluralize(data.total, ["новость", "новости", "новостей"])}`;

        const left = data.total - currentPage * pageSize;
        moreBtn.textContent = `Показать ещё (${left})`;
        moreBtn.classList.toggle("hidden", left <= 0);
    }

    searchInput.addEventListener("input", () => {
        clearTimeout(searchTimer);
        searchTimer = setTimeout(() => loadPage(true), 300);
    });
    moreBtn.addEventListener("click", () => loadPage(false));

    // nothing is fetched until the tab is opened for the first time
    let started = false;
    document.querySelector('.tab-btn[data-tab="3"]').addEventListener("click", () => {
        if (started) return;
        started = true;
        loadPage(true);
    });
})();
