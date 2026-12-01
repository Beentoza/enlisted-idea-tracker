// Shared pairs never carry the sender's display filters to the recipient.
const pairLinks = (() => {
    const labels = {
        exact: siteText("Реализовано полностью", "Fully implemented"),
        part: siteText("Предложение шире (реализовано частично)", "Part of the suggestion was implemented"),
        wide: siteText("Правка шире (идея — часть патчноута)", "The suggestion is part of a broader change"),
        near: siteText("Похожее изменение", "Similar change"),
    };

    function urlFor(source, patchnoteId, suggestionId = null) {
        const url = new URL(source, window.location.href);
        for (const key of ["min_score", "show", "patchnote_id", "suggestion_id"]) url.searchParams.delete(key);
        if (suggestionId !== null) {
            url.searchParams.set("patchnote_id", patchnoteId);
            url.searchParams.set("suggestion_id", suggestionId);
        }
        url.hash = `pn-${patchnoteId}`;
        return url.href;
    }

    function copyButton(url, label, pair = false) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = `pn-action pn-copy${pair ? " pair-copy" : ""}`;
        button.title = label;
        button.setAttribute("aria-label", label);
        button.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></svg>';
        button.addEventListener("click", async () => {
            try {
                await navigator.clipboard.writeText(url);
                button.title = siteText("Ссылка скопирована", "Link copied");
                button.setAttribute("aria-label", siteText("Ссылка скопирована", "Link copied"));
                button.classList.add("copied");
            } catch {
                let input = button.parentElement.querySelector(".copy-link-fallback");
                if (!input) {
                    input = document.createElement("input");
                    input.className = "copy-link-fallback";
                    input.readOnly = true;
                    input.value = url;
                    input.setAttribute("aria-label", siteText("Ссылка: скопируйте вручную", "Copy the link manually"));
                    button.parentElement.appendChild(input);
                }
                input.focus();
                input.select();
            }
        });
        return button;
    }

    document.querySelectorAll("[data-pair-link]").forEach((holder) => {
        const url = urlFor(holder.dataset.pairLink, holder.dataset.patchnote, holder.dataset.suggestion);
        holder.appendChild(copyButton(url, siteText("Скопировать ссылку на пару предложение — патчноут", "Copy link to this suggestion and patch note match"), true));
    });
    return {labels, urlFor, copyButton};
})();
