const input = document.getElementById("nickname-input");
const suggestionsBox = document.getElementById("suggestions");
const tabTargets = document.querySelectorAll(".tab-target");

const tabButtons = document.querySelectorAll(".tab-btn");
const languageSwitch = document.querySelector("[data-language-switch]");

// highlight the menu item whose section is currently shown
function markActiveTab() {
    tabButtons.forEach((btn) => {
        if (!btn.dataset.tab) return;
        const target = document.querySelector(`.tab-target[data-tab-target="${btn.dataset.tab}"]`);
        btn.classList.toggle("active", Boolean(target) && !target.classList.contains("hidden"));
    });
}

tabButtons.forEach((btn) => {
    if (!btn.dataset.tab) return;
    btn.addEventListener("click", () => {
        if (!isSiteHome()) {
            window.location.href = `${siteHome}?tab=${btn.dataset.tab}`;
            return;
        }

        tabTargets.forEach((el) => {
            el.classList.toggle("hidden", el.dataset.tabTarget !== btn.dataset.tab);
        });
        const url = new URL(location.href);
        url.searchParams.set("tab", btn.dataset.tab);
        history.replaceState(history.state, "", url);
        if (languageSwitch) {
            const alternate = new URL(languageSwitch.href);
            if (["1", "2", "3", "4"].includes(btn.dataset.tab)) alternate.searchParams.set("tab", btn.dataset.tab);
            else alternate.searchParams.delete("tab");
            languageSwitch.href = alternate.href;
        }
        markActiveTab();
    });
});

markActiveTab();

document.querySelectorAll(".theme-link").forEach((link) => {
    link.addEventListener("click", async (event) => {
        event.preventDefault();

        const container = link.parentElement.querySelector(".theme-messages");
        const arrow = link.querySelector(".theme-arrow");

        if (!container.classList.contains("hidden")) {
            container.classList.add("hidden");
            if (arrow) arrow.textContent = "▶";
            return;
        }

        if (container.dataset.loaded !== "1") {
            const nickname = document.getElementById("pin-btn").dataset.nickname;
            const response = await fetch(
                siteUrl(`/player/${encodeURIComponent(nickname)}/theme/${link.dataset.partId}/${link.dataset.themeId}/messages`)
            );
            // e.g. the profile got hidden after this page was opened
            if (!response.ok) return;
            const data = await response.json();

            container.innerHTML = "";
            for (const message of data.messages) {
                const item = document.createElement("div");
                item.className = "theme-message";

                const text = message.text || "";
                const short = text.length > 100 ? text.slice(0, 100) + "…" : text;

                if (message.topic_id && message.post_number) {
                    const postLink = document.createElement("a");
                    postLink.className = "theme-message-link";
                    const forum = siteLanguage === "en" ? "forum.enlisted.net" : "forum-ru.enlisted.net";
                    postLink.href = `https://${forum}/t/${message.topic_id}/${message.post_number}`;
                    postLink.target = "_blank";
                    postLink.rel = "noopener";
                    postLink.textContent = siteText("[ссылка]", "[link]");
                    item.appendChild(postLink);
                    item.appendChild(document.createTextNode(` ${short}`));
                } else {
                    item.textContent = short;
                }

                container.appendChild(item);
            }

            container.dataset.loaded = "1";
        }

        container.classList.remove("hidden");
        if (arrow) arrow.textContent = "▼";
    });
});

const loginForm = document.getElementById("login-form");
const loginMessage = document.getElementById("login-message");
const adminSettingsBox = document.getElementById("admin-settings");
const settingsMessage = document.getElementById("settings-message");
const settingKeys = [
    "section_1_visible",
    "section_2_visible",
    "section_3_visible",
    "section_4_visible",
    "radar_enabled",
    "activity_chart_enabled",
];

const adminUsersBox = document.getElementById("admin-users");
const adminUsersList = document.getElementById("admin-users-list");
const usersPrevBtn = document.getElementById("users-prev");
const usersNextBtn = document.getElementById("users-next");
const usersPageLabel = document.getElementById("users-page-label");
const usersSearchInput = document.getElementById("users-search");
const usersPageSize = 20;
let usersCurrentPage = 1;
let usersCurrentQuery = "";
let usersDebounceTimer = null;

const adminVisitsBox = document.getElementById("admin-visits");
const visitsFromInput = document.getElementById("visits-from");
const visitsToInput = document.getElementById("visits-to");
const visitsFilterLabel = document.getElementById("visits-filter-label");
const visitsFilterReset = document.getElementById("visits-filter-reset");
const visitsTotals = document.getElementById("visits-totals");
const visitsMessage = document.getElementById("visits-message");
const visitsSearchInput = document.getElementById("visits-search");
let visitsSearchTimer = null;
let visitsGranularity = "day";
let visitsFilter = null; // {route} or {path} the chart is narrowed to, null = whole site
let visitsChart = null;

function showAdminSettings(settings) {
    loginForm.classList.add("hidden");
    loginMessage.classList.add("hidden");
    adminSettingsBox.classList.remove("hidden");
    adminUsersBox.classList.remove("hidden");
    adminVisitsBox.classList.remove("hidden");
    loginForm.parentElement.classList.add("admin-mode");

    for (const key of settingKeys) {
        document.getElementById(`setting-${key}`).checked = settings[key];
    }

    usersCurrentQuery = "";
    usersSearchInput.value = "";
    loadUsersPage(1);
    loadVisits();
}

function showLoginForm() {
    adminSettingsBox.classList.add("hidden");
    adminUsersBox.classList.add("hidden");
    adminVisitsBox.classList.add("hidden");
    loginForm.parentElement.classList.remove("admin-mode");
    loginForm.classList.remove("hidden");
}

async function loadUsersPage(page) {
    const queryParam = usersCurrentQuery ? `&query=${encodeURIComponent(usersCurrentQuery)}` : "";
    const response = await fetch(`/admin/users?page=${page}&page_size=${usersPageSize}${queryParam}`);
    if (!response.ok) {
        return;
    }

    const data = await response.json();
    usersCurrentPage = data.page;

    adminUsersList.innerHTML = "";
    for (const item of data.items) {
        const label = document.createElement("label");
        label.className = "setting-row";

        const checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.checked = !item.site_hidden;
        const errorMessage = document.createElement("p");
        errorMessage.className = "login-message login-message-error hidden";
        errorMessage.setAttribute("role", "alert");
        checkbox.addEventListener("change", async () => {
            if (checkbox.disabled) return;
            const siteHidden = !checkbox.checked;
            checkbox.disabled = true;
            errorMessage.classList.add("hidden");
            try {
                const response = await fetch(`/admin/users/${encodeURIComponent(item.username)}`, {
                    method: "PATCH",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ site_hidden: siteHidden }),
                });
                if (!response.ok) throw new Error(`HTTP ${response.status}`);
                const saved = await response.json();
                if (saved.site_hidden !== siteHidden) throw new Error("Visibility was not saved");
                item.site_hidden = saved.site_hidden;
                checkbox.checked = !saved.site_hidden;
            } catch {
                checkbox.checked = !item.site_hidden;
                errorMessage.textContent = `Не удалось сохранить видимость пользователя ${item.username}. Попробуйте ещё раз.`;
                errorMessage.classList.remove("hidden");
            } finally {
                checkbox.disabled = false;
            }
        });

        label.appendChild(checkbox);
        label.appendChild(document.createTextNode(` ${item.username}`));
        adminUsersList.appendChild(label);
        adminUsersList.appendChild(errorMessage);
    }

    const totalPages = Math.max(1, Math.ceil(data.total / data.page_size));
    usersPageLabel.textContent = `${data.page} / ${totalPages}`;
    usersPrevBtn.disabled = data.page <= 1;
    usersNextBtn.disabled = data.page >= totalPages;
}

function visitsQuery() {
    // empty date inputs (first load) let the server pick its default: the last 30 days
    const params = new URLSearchParams();
    if (visitsFromInput.value) params.set("date_from", visitsFromInput.value);
    if (visitsToInput.value) params.set("date_to", visitsToInput.value);
    return params;
}

function formatBucket(bucket) {
    // bucket is "YYYY-MM-DDTHH:MM:SS" in the server's stats timezone: slice it, don't run it through Date
    const [datePart, timePart] = bucket.split("T");
    const [year, month, day] = datePart.split("-");
    if (visitsGranularity === "hour") return `${day}.${month} ${timePart.slice(0, 5)}`;
    if (visitsGranularity === "day") return `${day}.${month}`;
    return `${month}.${year}`;
}

async function loadVisits() {
    const seriesParams = visitsQuery();
    seriesParams.set("granularity", visitsGranularity);
    if (visitsFilter) {
        for (const [key, value] of Object.entries(visitsFilter)) seriesParams.set(key, value);
    }

    const [seriesResponse, pagesResponse, sourcesResponse] = await Promise.all([
        fetch(`/admin/stats/visits?${seriesParams}`),
        fetch(`/admin/stats/pages?${pagesQuery()}`),
        fetch(`/admin/stats/sources?${visitsQuery()}`),
    ]);

    if (!seriesResponse.ok) {
        const error = await seriesResponse.json().catch(() => ({}));
        visitsMessage.textContent = error.detail || error.error || "Не удалось загрузить статистику";
        visitsMessage.classList.remove("hidden");
        return;
    }
    visitsMessage.classList.add("hidden");

    const series = await seriesResponse.json();
    visitsFromInput.value = series.date_from;
    visitsToInput.value = series.date_to;
    visitsTotals.textContent = `${series.total_views} просмотров · ${series.total_visitors} посетителей`;
    renderVisitsChart(series.points);

    if (sourcesResponse.ok) {
        const { sources } = await sourcesResponse.json();
        renderVisitsTable("visits-sources", sources, null, (row) => sourceLabel(row.source));
    }

    if (pagesResponse.ok) {
        renderPages(await pagesResponse.json());
    }
}

function pagesQuery() {
    const params = visitsQuery();
    const search = visitsSearchInput.value.trim();
    if (search) params.set("query", search);
    return params;
}

async function loadTopPages() {
    // typing in the search box only changes the pages table, so the chart isn't refetched
    const response = await fetch(`/admin/stats/pages?${pagesQuery()}`);
    if (response.ok) renderPages(await response.json());
}

function renderPages(pages) {
    const emptyText = visitsSearchInput.value.trim() ? "Ничего не найдено" : "За этот период посещений нет";
    renderVisitsTable("visits-routes", pages.routes, (row) => ({ route: row.route }), (row) => row.route);
    renderVisitsTable("visits-pages", pages.pages, (row) => ({ path: row.path }), (row) => row.path, emptyText);
}

function renderVisitsChart(points) {
    if (visitsChart) visitsChart.destroy();

    visitsChart = new Chart(document.getElementById("visits-chart"), {
        type: "line",
        data: {
            labels: points.map((point) => formatBucket(point.bucket)),
            datasets: [
                {
                    label: "Просмотры",
                    data: points.map((point) => point.views),
                    fill: true,
                    tension: 0.3,
                    backgroundColor: "rgba(120, 170, 255, 0.15)",
                    borderColor: "rgba(120, 170, 255, 0.9)",
                    pointRadius: points.length > 60 ? 0 : 3,
                },
                {
                    label: "Посетители",
                    data: points.map((point) => point.visitors),
                    tension: 0.3,
                    borderColor: "rgba(255, 170, 90, 0.9)",
                    backgroundColor: "rgba(255, 170, 90, 0.9)",
                    pointRadius: points.length > 60 ? 0 : 3,
                },
            ],
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            interaction: { mode: "index", intersect: false },
            plugins: { legend: { labels: { color: "#e0e0e0" } } },
            scales: {
                x: {
                    // hour labels ("12.10 14:00") are twice as wide, so fewer of them fit
                    ticks: { color: "#e0e0e0", maxRotation: 0, autoSkip: true, maxTicksLimit: visitsGranularity === "hour" ? 6 : 10 },
                    grid: { color: "rgba(255, 255, 255, 0.1)" },
                },
                y: {
                    beginAtZero: true,
                    ticks: { color: "#e0e0e0", precision: 0 },
                    grid: { color: "rgba(255, 255, 255, 0.1)" },
                },
            },
        },
    });
}

function sourceLabel(source) {
    // "(direct)" comes from middleware.DIRECT_SOURCE; a tag from ?from=tg is shown as it was typed
    if (source === "(direct)") return "Напрямую / из приложения";
    return source.includes(".") ? source : `метка ?from=${source}`;
}

function renderVisitsTable(tbodyId, rows, toFilter, toLabel, emptyText = "За этот период посещений нет") {
    const tbody = document.getElementById(tbodyId);
    tbody.innerHTML = "";

    if (rows.length === 0) {
        const tr = document.createElement("tr");
        tr.className = "visits-empty";
        const td = document.createElement("td");
        td.colSpan = 3;
        td.textContent = emptyText;
        tr.appendChild(td);
        tbody.appendChild(tr);
        return;
    }

    for (const row of rows) {
        const tr = document.createElement("tr");
        // toFilter null = a table the chart can't be narrowed by: plain rows, no click
        const filter = toFilter ? toFilter(row) : null;
        if (filter && JSON.stringify(filter) === JSON.stringify(visitsFilter)) tr.classList.add("active");

        // textContent, not innerHTML: paths contain nicknames, which are user-controlled text
        for (const value of [toLabel(row), row.views, row.visitors]) {
            const td = document.createElement("td");
            td.textContent = value;
            tr.appendChild(td);
        }

        if (!filter) {
            tbody.appendChild(tr);
            continue;
        }
        tr.addEventListener("click", () => {
            visitsFilter = filter;
            visitsFilterLabel.textContent = toLabel(row);
            visitsFilterReset.classList.remove("hidden");
            loadVisits();
        });
        tbody.appendChild(tr);
    }
}

async function checkAdminAuth() {
    const response = await fetch("/admin/settings");
    if (response.ok) {
        showAdminSettings(await response.json());
    } else {
        showLoginForm();
    }
}

if (loginForm) {
    document.querySelector('.tab-btn[data-tab="5"]').addEventListener("click", checkAdminAuth);

    loginForm.addEventListener("submit", async (event) => {
        event.preventDefault();

        const username = document.getElementById("login-username").value;
        const password = document.getElementById("login-password").value;

        const response = await fetch("/auth/login", {
            method: "POST",
            body: new URLSearchParams({ username, password }),
        });

        if (response.ok) {
            checkAdminAuth();
        } else {
            loginMessage.classList.remove("hidden");
            loginMessage.textContent = "Неверный логин или пароль";
            loginMessage.classList.add("login-message-error");
        }
    });

    document.getElementById("settings-save").addEventListener("click", async () => {
        const payload = {};
        for (const key of settingKeys) {
            payload[key] = document.getElementById(`setting-${key}`).checked;
        }

        const response = await fetch("/admin/settings", {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
        });

        settingsMessage.classList.remove("hidden");
        if (response.ok) {
            settingsMessage.textContent = "Сохранено, обновляю страницу...";
            settingsMessage.classList.remove("login-message-error");
            setTimeout(() => window.location.reload(), 600);
        } else {
            settingsMessage.textContent = "Не удалось сохранить";
            settingsMessage.classList.add("login-message-error");
        }
    });

    document.getElementById("settings-logout").addEventListener("click", async () => {
        await fetch("/auth/logout", { method: "POST" });
        showLoginForm();
    });

    for (const button of document.querySelectorAll(".visits-step-btn")) {
        button.addEventListener("click", () => {
            document.querySelector(".visits-step-btn.active").classList.remove("active");
            button.classList.add("active");
            visitsGranularity = button.dataset.granularity;
            loadVisits();
        });
    }

    visitsFromInput.addEventListener("change", loadVisits);
    visitsToInput.addEventListener("change", loadVisits);

    visitsSearchInput.addEventListener("input", () => {
        clearTimeout(visitsSearchTimer);
        visitsSearchTimer = setTimeout(loadTopPages, 200);
    });

    visitsFilterReset.addEventListener("click", () => {
        visitsFilter = null;
        visitsFilterLabel.textContent = "Весь сайт";
        visitsFilterReset.classList.add("hidden");
        loadVisits();
    });

    usersPrevBtn.addEventListener("click", () => loadUsersPage(usersCurrentPage - 1));
    usersNextBtn.addEventListener("click", () => loadUsersPage(usersCurrentPage + 1));

    usersSearchInput.addEventListener("input", () => {
        clearTimeout(usersDebounceTimer);
        usersDebounceTimer = setTimeout(() => {
            usersCurrentQuery = usersSearchInput.value.trim();
            loadUsersPage(1);
        }, 200);
    });
}

let debounceTimer = null;

function goToPlayer(nickname) {
    window.location.href = siteUrl("/player/" + encodeURIComponent(nickname));
}

function renderSuggestions(nicknames) {
    suggestionsBox.innerHTML = "";

    if (nicknames.length === 0) {
        suggestionsBox.classList.add("hidden");
        return;
    }

    for (const nickname of nicknames) {
        const item = document.createElement("li");
        item.textContent = nickname;
        item.addEventListener("click", () => goToPlayer(nickname));
        suggestionsBox.appendChild(item);
    }

    suggestionsBox.classList.remove("hidden");
}

async function fetchSuggestions(query) {
    const response = await fetch(siteUrl(`/search?query=${encodeURIComponent(query)}`));
    const data = await response.json();
    renderSuggestions(data.results);
}

if (input) {
    input.addEventListener("input", () => {
        const query = input.value.trim();

        clearTimeout(debounceTimer);

        if (query.length === 0) {
            renderSuggestions([]);
            return;
        }

        // ждём 200мс после последнего нажатия, чтобы не слать запрос на каждую букву
        debounceTimer = setTimeout(() => fetchSuggestions(query), 200);
    });

    input.addEventListener("keydown", (event) => {
        if (event.key === "Enter" && input.value.trim().length > 0) {
            goToPlayer(input.value.trim());
        }
    });
}

document.addEventListener("click", (event) => {
    if (suggestionsBox && !event.target.closest(".top-search")) {
        suggestionsBox.classList.add("hidden");
    }
});
