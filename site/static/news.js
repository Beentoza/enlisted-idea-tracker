// News page: hovering a marked quote previews how the LLM read it, clicking pins the card
// so its links can be clicked (and so it works at all on touch screens, which have no hover)
(() => {
    const settings = document.getElementById("news-settings");
    if (settings) {
        const score = document.getElementById("architect-score");
        const value = document.getElementById("architect-score-value");
        const scores = JSON.parse(score.dataset.scores);
        const boxes = [...settings.querySelectorAll(".architect-show")];
        settings.addEventListener("toggle", (event) => {
            if (event.newState !== "open") return;
            boxes.forEach((box) => { box.checked = newsIdeaFilters.show.includes(box.value); });
            score.value = scores.indexOf(newsIdeaFilters.min_score);
            value.textContent = newsIdeaFilters.min_score;
        });
        score.addEventListener("input", () => { value.textContent = scores[score.value]; });
        document.getElementById("news-settings-apply").addEventListener("click", () => {
            const show = boxes.filter((box) => box.checked).map((box) => box.value);
            const minScore = scores[score.value];
            applyIdeaFilters(settings.dataset.cookie, minScore, show);
        });
    }
    const popover = document.getElementById("pn-popover");
    const marks = document.querySelectorAll(".pn-mark[data-ids]");
    let pinnedMark = null;
    let visibleMark = null;
    // Share pending and successful requests; failed requests can be retried.
    const authorsCache = new Map();

    function loadAuthors(id, offset = 0, limit = 5) {
        const key = `${id}:${offset}:${limit}`;
        if (!authorsCache.has(key)) {
            const query = new URLSearchParams({ min_score: newsIdeaFilters.min_score, show: "", offset, limit });
            newsIdeaFilters.show.forEach((bucket) => query.append("show", bucket));
            const request = fetch(siteUrl(`/api/patchnotes/${id}/ideas?${query}`))
                .then((response) => {
                    if (!response.ok) throw new Error(`HTTP ${response.status}`);
                    return response.json();
                })
                .catch((error) => {
                    authorsCache.delete(key);
                    throw error;
                });
            authorsCache.set(key, request);
        }
        return authorsCache.get(key);
    }

    function row(className, text) {
        const div = document.createElement("div");
        div.className = className;
        div.textContent = text;
        return div;
    }

    function renderAuthors(container, data, patchnoteId, offset = 0, shared = false) {
        if (offset === 0) container.innerHTML = "";
        data.authors.forEach((author, index) => {
            const line = document.createElement("div");
            line.className = `patchnote-author match-author-${author.bucket}`;
            line.dataset.suggestion = author.suggestion_id;
            if (shared) line.classList.add("shared-pair");

            const head = document.createElement("div");
            head.className = "patchnote-author-head";
            // "first" only means something when there is somebody to be first among
            if (!shared && offset === 0 && index === 0 && data.total_authors > 1) {
                const badge = document.createElement("span");
                badge.className = "patchnote-first";
                badge.textContent = siteText("первым", "first");
                head.appendChild(badge);
            }
            head.appendChild(document.createTextNode(siteText("от ", "by ")));
            // players without a profile on this site are shown as plain text
            if (author.has_profile) {
                head.appendChild(makeLink(siteUrl(`/player/${encodeURIComponent(author.username)}`), author.username, false));
            } else {
                const name = document.createElement("span");
                name.className = "patchnote-author-name";
                name.textContent = author.username;
                head.appendChild(name);
            }
            head.appendChild(document.createTextNode(": "));
            head.appendChild(makeLink(author.topic_url, author.topic_title, true));
            const likes = `${author.topic_likes} ${sitePlural(author.topic_likes, ["лайк", "лайка", "лайков"], ["like", "likes"])}`;
            head.appendChild(document.createTextNode(` · ${formatDate(author.topic_created_at)} (${likes})`));

            line.appendChild(head);
            const meta = row("match-meta", "");
            const date = row("match-update-date", popover.dataset.updateDate);
            date.title = siteText("Дата обновления", "Update date");
            meta.appendChild(date);
            const scoreValue = author.ce_score == null ? siteText("нет оценки", "unavailable") : String(Number(author.ce_score.toFixed(2)));
            const score = row("match-score", `score: ${scoreValue}`);
            score.title = siteText("Оценка релевантности пары Qwen; не вероятность", "Qwen relevance score");
            meta.appendChild(score);
            line.appendChild(meta);

            const details = row("match-details", "");
            const label = pairLinks.labels[author.bucket];
            if (label) details.appendChild(row("match-kind", label));
            details.appendChild(pairLinks.copyButton(
                pairLinks.urlFor(window.location.href, patchnoteId, author.suggestion_id),
                siteText("Скопировать ссылку на пару предложение — патчноут", "Copy link to this suggestion and patch note match"), true,
            ));
            line.appendChild(details);
            line.appendChild(row("patchnote-author-idea", author.suggestion));
            const vote = document.createElement("div");
            renderPairVote(vote, author.suggestion_id, patchnoteId, author.votes);
            line.appendChild(vote);
            container.appendChild(line);
        });

        const nextOffset = offset + data.authors.length;
        const hiddenAuthors = data.total_authors - nextOffset;
        if (hiddenAuthors > 0 && data.authors.length > 0) {
            const more = document.createElement("button");
            more.type = "button";
            more.className = "patchnote-authors-more";
            const noun = sitePlural(hiddenAuthors, ["автор", "автора", "авторов"], ["contributor", "contributors"]);
            const label = siteText(`Показать ещё ${hiddenAuthors} ${noun}`, `Show ${hiddenAuthors} more ${noun}`);
            more.textContent = label;
            more.addEventListener("click", async () => {
                if (more.disabled) return;
                more.disabled = true;
                more.textContent = siteText("Загрузка…", "Loading…");
                try {
                    const next = await loadAuthors(patchnoteId, nextOffset, 25);
                    more.remove();
                    renderAuthors(container, next, patchnoteId, nextOffset);
                } catch {
                    more.disabled = false;
                    more.textContent = siteText("Не удалось загрузить. Повторить", "Could not load. Retry");
                }
            });
            container.appendChild(more);
        }
    }

    async function populateAuthors(container, id) {
        container.textContent = siteText("Загрузка…", "Loading…");
        try {
            const result = await loadAuthors(id);
            renderAuthors(container, result, id);
        } catch {
            container.textContent = siteText("Не удалось загрузить авторов. ", "Could not load contributors. ");
            const retry = document.createElement("button");
            retry.type = "button";
            retry.textContent = siteText("Повторить", "Retry");
            retry.addEventListener("click", () => {
                if (retry.disabled) return;
                retry.disabled = true;
                populateAuthors(container, id);
            });
            container.appendChild(retry);
        }
    }

    function renderPatchnote(id, shared = false) {
        const data = patchnoteData[id];
        const card = document.createElement("div");
        card.className = "pn-card";
        const copy = pairLinks.copyButton(
            pairLinks.urlFor(window.location.href, id), siteText("Скопировать ссылку на патчноут", "Copy link to patch note"),
        );
        card.appendChild(copy);
        card.appendChild(row("pn-card-text", data.text));

        if (shared) {
            card.appendChild(row("pn-card-label", siteText("Пара по ссылке", "Linked match")));
            card.appendChild(row("shared-pair-note", siteText("Показана независимо от ваших фильтров. Настройки сохранены.", "The linked match is shown with your existing filter settings preserved.")));
            const authors = row("patchnote-authors", "");
            card.appendChild(authors);
            renderAuthors(authors, {authors: [sharedPair.author], total_authors: 1}, id, 0, true);
            const normal = makeLink(pairLinks.urlFor(window.location.href, id), siteText("К обычному просмотру", "Return to article"), false);
            normal.className = "shared-pair-normal";
            card.appendChild(normal);
        } else if (data.authors > 0) {
            const noun = sitePlural(data.authors, ["игрок", "игрока", "игроков"], ["player", "players"]);
            card.appendChild(row("pn-card-label", `${siteText("Предлагали:", "Suggested by")} ${data.authors} ${noun}`));
            const authors = row("patchnote-authors", siteText("Загрузка…", "Loading…"));
            card.appendChild(authors);
            populateAuthors(authors, id);
        } else {
            card.appendChild(row("pn-card-label", siteText("Совпадений с идеями игроков нет", "No matches with player ideas")));
        }
        return card;
    }

    function show(mark, pinned, shared = false) {
        visibleMark = mark;
        popover.innerHTML = "";
        const ids = shared ? [String(sharedPair.patchnote_id)] : mark.dataset.ids.split(",");
        ids.forEach((id) => popover.appendChild(renderPatchnote(id, shared)));
        popover.classList.toggle("pinned", pinned);
        popover.classList.remove("hidden");

        positionPopover(mark);
    }

    function positionPopover(mark) {
        const rect = mark.getBoundingClientRect();
        const left = Math.min(rect.left, document.documentElement.clientWidth - popover.offsetWidth - 16);
        popover.style.left = `${Math.max(16, left) + window.scrollX}px`;
        const height = popover.offsetHeight;
        const below = window.innerHeight - rect.bottom - 8;
        const above = rect.top - 8;
        const top = below < height && above > below ? rect.top - height - 8 : rect.bottom + 8;
        popover.style.top = `${Math.max(8, Math.min(top, window.innerHeight - height - 8)) + window.scrollY}px`;
    }

    // Author loading changes the card height after it has opened.
    new ResizeObserver(() => {
        if (visibleMark && !popover.classList.contains("hidden")) positionPopover(visibleMark);
    }).observe(popover);
    window.addEventListener("resize", () => {
        if (visibleMark) positionPopover(visibleMark);
    });

    function hide() {
        popover.classList.add("hidden");
        if (pinnedMark) pinnedMark.classList.remove("active");
        pinnedMark = null;
        visibleMark = null;
    }

    function pin(mark, shared = false) {
        if (pinnedMark) pinnedMark.classList.remove("active");
        pinnedMark = mark;
        mark.classList.add("active");
        show(mark, true, shared);
    }

    marks.forEach((mark) => {
        mark.addEventListener("mouseenter", () => {
            if (!pinnedMark) show(mark, false);
        });
        mark.addEventListener("mouseleave", () => {
            if (!pinnedMark) hide();
        });
        mark.addEventListener("click", (event) => {
            event.stopPropagation();
            if (pinnedMark === mark) hide();
            else pin(mark);
        });
    });

    // a click anywhere else closes a pinned card, a click inside it (on its links) doesn't
    popover.addEventListener("click", (event) => event.stopPropagation());
    document.addEventListener("click", () => {
        if (pinnedMark) hide();
    });
    document.addEventListener("keydown", (event) => {
        if (event.key === "Escape") hide();
    });

    // right column: hovering a player lights up the lines that came from their ideas,
    // clicking the row cycles through matching quotes; the nickname opens the profile.
    // pn-lit, not active: active belongs to the pinned card and must survive the hover
    const authorRows = [...document.querySelectorAll(".news-author")];
    const authorSearch = document.getElementById("news-author-search");
    const authorSearchStatus = document.getElementById("news-author-search-status");
    if (authorSearch && authorSearchStatus) {
        function filterAuthors() {
            const query = authorSearch.value.trim().toLowerCase();
            let found = 0;
            authorRows.forEach((author) => {
                author.hidden = !author.dataset.username.toLowerCase().includes(query);
                if (!author.hidden) found++;
            });
            authorSearchStatus.hidden = !query;
            authorSearchStatus.textContent = found
                ? `${siteText("Найдено:", "Found:")} ${found} ${siteText("из", "of")} ${authorRows.length}`
                : siteText("Никого не найдено", "No contributors found");
        }
        authorSearch.addEventListener("input", filterAuthors);
        // Browsers may restore a search value when returning to this page.
        filterAuthors();
    }
    authorRows.forEach((author) => {
        const ids = author.dataset.ids.split(",");
        const theirMarks = [...marks].filter((mark) => mark.dataset.ids.split(",").some((id) => ids.includes(id)));
        let nextMatch = 0;
        const counter = author.querySelector(".news-author-count");
        author.tabIndex = 0;
        author.setAttribute("role", "group");
        author.setAttribute("aria-label", siteText("Перейти к совпадению игрока", "Go to the player’s match"));
        function advance() {
            if (!theirMarks.length) return;
            const index = nextMatch;
            const mark = theirMarks[index];
            mark.scrollIntoView({ behavior: "instant", block: "center" });
            pin(mark);
            if (counter) {
                counter.textContent = `${index + 1} ${siteText("из", "of")} ${theirMarks.length}`;
                counter.title = siteText("Текущее совпадение; нажмите ещё раз для следующего", "Current match. Select again for the next one.");
            }
            nextMatch = (index + 1) % theirMarks.length;
        }
        author.addEventListener("mouseenter", () => theirMarks.forEach((mark) => mark.classList.add("pn-lit")));
        author.addEventListener("mouseleave", () => theirMarks.forEach((mark) => mark.classList.remove("pn-lit")));
        author.addEventListener("click", (event) => {
            if (event.target.closest("a")) return;
            event.stopPropagation();
            advance();
        });
        author.addEventListener("keydown", (event) => {
            if (event.target !== author || !["Enter", " "].includes(event.key)) return;
            event.preventDefault();
            advance();
        });
    });

    // /news/778#pn-4632 comes from a search result on the architect tab: jump to that quote and open it
    const target = sharedPair ? [null, String(sharedPair.patchnote_id)] : window.location.hash.match(/^#pn-(\d+)$/);
    if (target) {
        const mark = [...marks].find((item) => item.dataset.ids.split(",").includes(target[1]));
        if (mark) {
            mark.scrollIntoView({ block: "center" });
            pin(mark, Boolean(sharedPair));
        }
    }
})();
