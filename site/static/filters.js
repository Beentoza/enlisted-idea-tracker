// Players filters shared by the "Игроки" table, the dice links and the menu's "⋯" popover.
// One store, saved in the browser, so filters set once survive dice rolls and page changes.
// Every input with data-filter="<API parameter>" is bound to it, wherever on the page it sits.
const playerFilters = (() => {
    const STORAGE_KEY = siteLanguage === "en" ? "playerFilters.en" : "playerFilters";
    const NAMES = ["posts_min", "posts_max", "likes_min", "ideas_min"];
    // [min, max] pairs: max must not end up below min
    const RANGES = [["posts_min", "posts_max"]];
    const listeners = [];
    let values = load();

    function isCount(value) {
        return /^\d+$/.test(value ?? "");
    }

    function load() {
        // storage can be blocked (private mode, site data off): then filters just don't persist
        try {
            const saved = (isSiteHome() && siteNavigation.get("catalog")?.filters) || JSON.parse(localStorage.getItem(STORAGE_KEY) || "{}");
            // only known names with whole numbers: a stale or hand-edited entry can't break the API call
            return Object.fromEntries(NAMES.filter((name) => isCount(saved[name])).map((name) => [name, saved[name]]));
        } catch {
            return {};
        }
    }

    function save() {
        try {
            localStorage.setItem(STORAGE_KEY, JSON.stringify(values));
        } catch {
            // not persisted, still works for this page
        }
    }

    function inputs() {
        return document.querySelectorAll("[data-filter]");
    }

    // source = the input being typed into: rewriting it would wipe a half-typed value
    function syncInputs(source) {
        inputs().forEach((input) => {
            if (input !== source) input.value = values[input.dataset.filter] ?? "";
        });
    }

    function commit(source) {
        save();
        syncInputs(source);
        listeners.forEach((listener) => listener());
    }

    function set(name, rawValue, source) {
        const value = rawValue.trim();
        // "1.5", "-3" or "" mean no filter: the API only takes whole non-negative numbers
        if (isCount(value)) values[name] = value;
        else delete values[name];
        commit(source);
    }

    // runs on "change" (typing finished), not on every key: typing 5000 into "до" passes 5, 50, 500,
    // and clamping on each of those would drag "от" down along the way
    function clamp(changed) {
        let moved = false;
        for (const [minName, maxName] of RANGES) {
            if (!(minName in values) || !(maxName in values)) continue;
            if (Number(values[maxName]) >= Number(values[minName])) continue;
            // the field just edited wins, the other one follows it
            if (changed === minName) values[maxName] = values[minName];
            else values[minName] = values[maxName];
            moved = true;
        }
        if (moved) commit();
    }

    function reset() {
        values = {};
        commit();
    }

    inputs().forEach((input) => {
        input.addEventListener("input", () => set(input.dataset.filter, input.value, input));
        input.addEventListener("change", () => clamp(input.dataset.filter));
    });
    document.querySelectorAll("[data-filters-reset]").forEach((btn) => btn.addEventListener("click", reset));
    syncInputs();

    return {
        params: () => new URLSearchParams(values),
        count: () => Object.keys(values).length,
        onChange: (listener) => listeners.push(listener),
        reset,
    };
})();

// dice links, the "⋯" toggle and its popover
(() => {
    const diceLinks = document.querySelectorAll("[data-random-player]");
    const toggle = document.getElementById("filters-toggle");
    const popover = document.getElementById("filters-popover");
    const matchLabel = document.getElementById("filters-match");
    let countTimer = null;
    let latestRequest = 0;

    function setDisabled(disabled) {
        diceLinks.forEach((link) => link.classList.toggle("disabled", disabled));
    }

    // how many players pass the filters: shown in the popover, and a dice with nobody to pick is turned off
    async function refreshCount() {
        const requestId = ++latestRequest;
        if (playerFilters.count() === 0) {
            if (matchLabel) matchLabel.textContent = "";
            setDisabled(false);
            return;
        }
        const params = playerFilters.params();
        params.set("page_size", 1);
        const response = await fetch(siteUrl(`/api/players?${params}`));
        if (requestId !== latestRequest || !response.ok) return;
        const data = await response.json();
        if (matchLabel) {
            const noun = sitePlural(data.total, ["игрок", "игрока", "игроков"], ["player", "players"]);
            matchLabel.textContent = `${siteText("Подходит:", "Matches:")} ${data.total} ${noun}`;
        }
        setDisabled(data.total === 0);
    }

    function update() {
        const query = playerFilters.params().toString();
        diceLinks.forEach((link) => {
            link.href = siteUrl("/players/random" + (query ? `?${query}` : ""));
        });
        // the dot on "⋯" says the dice is filtered, or you'd wonder why it keeps picking the same kind of players
        if (toggle) toggle.classList.toggle("has-filters", playerFilters.count() > 0);
        clearTimeout(countTimer);
        countTimer = setTimeout(refreshCount, 300);
    }

    // a disabled dice is still an <a>; don't follow it into a 404
    diceLinks.forEach((link) => {
        link.addEventListener("click", (event) => {
            if (link.classList.contains("disabled")) event.preventDefault();
        });
    });

    if (toggle && popover) {
        function setOpen(open) {
            popover.classList.toggle("hidden", !open);
            toggle.setAttribute("aria-expanded", String(open));
        }
        toggle.addEventListener("click", () => setOpen(popover.classList.contains("hidden")));
        document.addEventListener("click", (event) => {
            if (!popover.contains(event.target) && !toggle.contains(event.target)) setOpen(false);
        });
        document.addEventListener("keydown", (event) => {
            if (event.key === "Escape") setOpen(false);
        });
    }

    playerFilters.onChange(update);
    update();
})();
