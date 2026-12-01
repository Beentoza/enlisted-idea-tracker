// "Игроки" tab: the players catalog. Filters come from the shared store in filters.js
// (the same ones the menu's "⋯" sets), the sort from clicks on the column headers
(() => {
    const box = document.getElementById("players-box");
    // the admin turned the section off, there is nothing to fill
    if (!box) return;

    const rows = document.getElementById("players-rows");
    const totalLabel = document.getElementById("players-total");
    const moreBtn = document.getElementById("players-more");
    const filtersBlock = document.getElementById("players-filters");
    const filtersCount = document.getElementById("players-filters-count");
    const sortHeaders = box.querySelectorAll("th[data-sort]");
    const pageSize = 25;
    const numberFormat = new Intl.NumberFormat(siteLocale);
    const saved = siteNavigation.get("catalog");
    let sort = ["name", "posts", "topics", "likes", "ideas", "registered", "last_seen"].includes(saved?.sort) ? saved.sort : "posts";
    let order = saved?.order === "asc" ? "asc" : "desc";
    let restoring = true;
    let loading = false;
    let retryReset = false;
    let currentPage = 0;
    let started = false;
    let filterTimer = null;
    // same guard as architect.js: a slow old response must not overwrite a newer one
    let latestRequest = 0;

    function cell(content, className) {
        const td = document.createElement("td");
        if (className) td.className = className;
        if (content instanceof Node) td.appendChild(content);
        else td.textContent = content;
        return td;
    }

    function playerRow(item) {
        const tr = document.createElement("tr");

        const name = document.createElement("a");
        name.className = "players-name";
        name.href = siteUrl(`/player/${encodeURIComponent(item.username)}`);
        if (item.avatar_url) {
            const avatar = document.createElement("img");
            avatar.src = item.avatar_url;
            avatar.alt = "";
            avatar.loading = "lazy";
            name.appendChild(avatar);
        }
        name.appendChild(document.createTextNode(item.username));

        tr.appendChild(cell(name));
        tr.appendChild(cell(numberFormat.format(item.posts)));
        tr.appendChild(cell(numberFormat.format(item.topics)));
        tr.appendChild(cell(numberFormat.format(item.likes)));
        tr.appendChild(item.ideas ? cell(numberFormat.format(item.ideas)) : cell("—", "muted"));
        tr.appendChild(item.registered_at ? cell(formatDate(item.registered_at)) : cell("—", "muted"));
        tr.appendChild(item.last_seen_at ? cell(formatDate(item.last_seen_at)) : cell("—", "muted"));
        return tr;
    }

    function markSort() {
        sortHeaders.forEach((th) => {
            const active = th.dataset.sort === sort;
            th.classList.toggle("sorted", active);
            th.dataset.arrow = active ? (order === "desc" ? " ▼" : " ▲") : "";
        });
    }

    function markFilters() {
        const active = playerFilters.count();
        filtersCount.textContent = active ? ` · ${active}` : "";
    }

    async function loadPage(reset) {
        if (!reset && loading) return;
        loading = true;
        const requestId = ++latestRequest;
        const page = reset ? 1 : currentPage + 1;
        if (reset) moreBtn.classList.add("hidden");

        const params = playerFilters.params();
        params.set("sort", sort);
        params.set("order", order);
        params.set("page", page);
        params.set("page_size", pageSize);

        let data;
        try {
            const response = await fetch(siteUrl(`/api/players?${params}`));
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
            data = await response.json();
            if (requestId !== latestRequest) return;
        } catch {
            if (requestId === latestRequest) {
                totalLabel.textContent = siteText("Не удалось загрузить игроков", "Could not load players");
                retryReset = reset;
                moreBtn.textContent = siteText("Повторить", "Retry");
                moreBtn.classList.remove("hidden");
            }
            return;
        } finally {
            if (requestId === latestRequest) loading = false;
        }

        retryReset = false;
        if (reset) rows.innerHTML = "";
        data.items.forEach((item) => rows.appendChild(playerRow(item)));
        if (data.total === 0) {
            const tr = document.createElement("tr");
            const td = cell(siteText("Под эти фильтры никто не подходит", "No players match these filters"), "players-empty");
            td.colSpan = sortHeaders.length;
            tr.appendChild(td);
            rows.appendChild(tr);
        }
        currentPage = data.page;
        if (!restoring) siteNavigation.set("catalog", { sort, order, pages: currentPage, filters: Object.fromEntries(playerFilters.params()) });
        totalLabel.textContent = numberFormat.format(data.total);
        markSort();

        const left = data.total - currentPage * pageSize;
        moreBtn.textContent = siteText("Показать ещё", "Show more");
        moreBtn.classList.toggle("hidden", left <= 0);
    }

    sortHeaders.forEach((th) => {
        th.addEventListener("click", () => {
            if (th.dataset.sort === sort) {
                order = order === "desc" ? "asc" : "desc";
            } else {
                sort = th.dataset.sort;
                // a nick reads А→Я, every number and date is more interesting biggest/latest first
                order = sort === "name" ? "asc" : "desc";
            }
            siteNavigation.set("catalog", { sort, order, pages: 1, filters: Object.fromEntries(playerFilters.params()) });
            loadPage(true);
        });
    });

    // filters can change here or in the menu popover; either way the table follows
    playerFilters.onChange(() => {
        markFilters();
        siteNavigation.set("catalog", { sort, order, pages: 1, filters: Object.fromEntries(playerFilters.params()) });
        if (!started) return;
        clearTimeout(filterTimer);
        filterTimer = setTimeout(() => loadPage(true), 400);
    });
    markFilters();
    // saved filters narrow the table from the first load, so show them instead of hiding why
    if (playerFilters.count() > 0) filtersBlock.open = true;

    moreBtn.addEventListener("click", () => loadPage(retryReset));

    // nothing is fetched until the tab is opened for the first time
    document.querySelector('.tab-btn[data-tab="2"]').addEventListener("click", () => {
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
            siteNavigation.set("catalog", { sort, order, pages: currentPage, filters: Object.fromEntries(playerFilters.params()) });
            siteNavigation.restoreScroll();
        })();
    });
})();
