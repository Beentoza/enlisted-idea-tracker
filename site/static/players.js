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
    const numberFormat = new Intl.NumberFormat("ru-RU");
    let sort = "posts";
    let order = "desc";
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
        name.href = `/player/${encodeURIComponent(item.username)}`;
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
        const requestId = ++latestRequest;
        const page = reset ? 1 : currentPage + 1;
        if (reset) moreBtn.classList.add("hidden");

        const params = playerFilters.params();
        params.set("sort", sort);
        params.set("order", order);
        params.set("page", page);
        params.set("page_size", pageSize);

        const response = await fetch(`/api/players?${params}`);
        if (requestId !== latestRequest || !response.ok) return;
        const data = await response.json();

        if (reset) rows.innerHTML = "";
        data.items.forEach((item) => rows.appendChild(playerRow(item)));
        if (data.total === 0) {
            const tr = document.createElement("tr");
            const td = cell("Под эти фильтры никто не подходит", "players-empty");
            td.colSpan = sortHeaders.length;
            tr.appendChild(td);
            rows.appendChild(tr);
        }
        currentPage = data.page;
        totalLabel.textContent = numberFormat.format(data.total);
        markSort();

        const left = data.total - currentPage * pageSize;
        moreBtn.textContent = `Показать ещё (${left})`;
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
            loadPage(true);
        });
    });

    // filters can change here or in the menu popover; either way the table follows
    playerFilters.onChange(() => {
        markFilters();
        if (!started) return;
        clearTimeout(filterTimer);
        filterTimer = setTimeout(() => loadPage(true), 400);
    });
    markFilters();
    // saved filters narrow the table from the first load, so show them instead of hiding why
    if (playerFilters.count() > 0) filtersBlock.open = true;

    moreBtn.addEventListener("click", () => loadPage(false));

    // nothing is fetched until the tab is opened for the first time
    document.querySelector('.tab-btn[data-tab="2"]').addEventListener("click", () => {
        if (started) return;
        started = true;
        loadPage(true);
    });
})();
