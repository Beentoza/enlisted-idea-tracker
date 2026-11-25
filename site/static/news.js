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
    // Share pending and successful requests; failed requests can be retried.
    const authorsCache = new Map();

    function loadAuthors(id) {
        if (!authorsCache.has(id)) {
            const query = new URLSearchParams({ min_score: newsIdeaFilters.min_score, show: "" });
            newsIdeaFilters.show.forEach((bucket) => query.append("show", bucket));
            const request = fetch(`/api/patchnotes/${id}/ideas?${query}`)
                .then((response) => {
                    if (!response.ok) throw new Error(`HTTP ${response.status}`);
                    return response.json();
                })
                .catch((error) => {
                    authorsCache.delete(id);
                    throw error;
                });
            authorsCache.set(id, request);
        }
        return authorsCache.get(id);
    }

    function row(className, text) {
        const div = document.createElement("div");
        div.className = className;
        div.textContent = text;
        return div;
    }

    function renderAuthors(container, data, patchnoteId) {
        container.innerHTML = "";
        data.authors.forEach((author, index) => {
            const line = document.createElement("div");
            line.className = `patchnote-author match-author-${author.bucket}`;

            const head = document.createElement("div");
            head.className = "patchnote-author-head";
            // "first" only means something when there is somebody to be first among
            if (index === 0 && data.total_authors > 1) {
                const badge = document.createElement("span");
                badge.className = "patchnote-first";
                badge.textContent = "первым";
                head.appendChild(badge);
            }
            head.appendChild(document.createTextNode("от "));
            // players without a profile on this site are shown as plain text
            if (author.has_profile) {
                head.appendChild(makeLink(`/player/${encodeURIComponent(author.username)}`, author.username, false));
            } else {
                const name = document.createElement("span");
                name.className = "patchnote-author-name";
                name.textContent = author.username;
                head.appendChild(name);
            }
            head.appendChild(document.createTextNode(": "));
            head.appendChild(makeLink(author.topic_url, author.topic_title, true));
            const likes = `${author.topic_likes} ${pluralize(author.topic_likes, ["лайк", "лайка", "лайков"])}`;
            head.appendChild(document.createTextNode(` · ${formatDate(author.topic_created_at)} (${likes})`));

            line.appendChild(head);
            const details = row("match-details", "");
            const scoreValue = author.ce_score == null ? "нет оценки" : String(Number(author.ce_score.toFixed(2)));
            const score = row("match-score", `score: ${scoreValue}`);
            score.title = "Оценка релевантности пары Qwen; не вероятность";
            details.appendChild(score);
            line.appendChild(details);
            line.appendChild(row("patchnote-author-idea", author.suggestion));
            const vote = document.createElement("div");
            renderPairVote(vote, author.suggestion_id, patchnoteId, author.votes);
            line.appendChild(vote);
            container.appendChild(line);
        });

        const hiddenAuthors = data.total_authors - data.authors.length;
        if (hiddenAuthors > 0) {
            container.appendChild(row(
                "patchnote-authors-more",
                `и ещё ${hiddenAuthors} ${pluralize(hiddenAuthors, ["автор", "автора", "авторов"])}`,
            ));
        }
    }

    async function populateAuthors(container, id) {
        container.textContent = "Загрузка…";
        try {
            const result = await loadAuthors(id);
            renderAuthors(container, result, id);
        } catch {
            container.textContent = "Не удалось загрузить авторов. ";
            const retry = document.createElement("button");
            retry.type = "button";
            retry.textContent = "Повторить";
            retry.addEventListener("click", () => {
                if (retry.disabled) return;
                retry.disabled = true;
                populateAuthors(container, id);
            });
            container.appendChild(retry);
        }
    }

    function renderPatchnote(id) {
        const data = patchnoteData[id];
        const card = document.createElement("div");
        card.className = "pn-card";
        card.appendChild(row("pn-card-text", data.text));

        if (data.authors > 0) {
            card.appendChild(row("pn-card-label", `Предлагали: ${data.authors} ${pluralize(data.authors, ["игрок", "игрока", "игроков"])}`));
            const authors = row("patchnote-authors", "Загрузка…");
            card.appendChild(authors);
            populateAuthors(authors, id);
        } else {
            card.appendChild(row("pn-card-label", "Совпадений с идеями игроков нет"));
        }
        return card;
    }

    function show(mark, pinned) {
        popover.innerHTML = "";
        mark.dataset.ids.split(",").forEach((id) => popover.appendChild(renderPatchnote(id)));
        popover.classList.toggle("pinned", pinned);
        popover.classList.remove("hidden");

        // under the quote, kept inside the window horizontally
        const rect = mark.getBoundingClientRect();
        const left = Math.min(rect.left, document.documentElement.clientWidth - popover.offsetWidth - 16);
        popover.style.left = `${Math.max(16, left) + window.scrollX}px`;
        popover.style.top = `${rect.bottom + 8 + window.scrollY}px`;
    }

    function hide() {
        popover.classList.add("hidden");
        if (pinnedMark) pinnedMark.classList.remove("active");
        pinnedMark = null;
    }

    function pin(mark) {
        if (pinnedMark) pinnedMark.classList.remove("active");
        pinnedMark = mark;
        mark.classList.add("active");
        show(mark, true);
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
    // clicking the row (not the nick, that one opens the profile) scrolls to the first of them.
    // pn-lit, not active: active belongs to the pinned card and must survive the hover
    document.querySelectorAll(".news-author").forEach((author) => {
        const ids = author.dataset.ids.split(",");
        const theirMarks = [...marks].filter((mark) => mark.dataset.ids.split(",").some((id) => ids.includes(id)));
        author.addEventListener("mouseenter", () => theirMarks.forEach((mark) => mark.classList.add("pn-lit")));
        author.addEventListener("mouseleave", () => theirMarks.forEach((mark) => mark.classList.remove("pn-lit")));
        author.addEventListener("click", (event) => {
            if (event.target.closest("a") || theirMarks.length === 0) return;
            theirMarks[0].scrollIntoView({ behavior: "smooth", block: "center" });
        });
    });

    // /news/778#pn-4632 comes from a search result on the architect tab: jump to that quote and open it
    const target = window.location.hash.match(/^#pn-(\d+)$/);
    if (target) {
        const mark = [...marks].find((item) => item.dataset.ids.split(",").includes(target[1]));
        if (mark) {
            mark.scrollIntoView({ block: "center" });
            pin(mark);
        }
    }
})();
