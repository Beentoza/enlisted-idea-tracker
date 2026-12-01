// "верно / неверно" under an idea <-> patch note pair the LLM judge made: in the profile's
// "Идеи в игре" and in the news page card. One vote per visitor (the visitor_id cookie),
// a second click on the chosen button takes the vote back

// votes is {up, down, mine}; it is updated in place after each click, so whoever keeps the object
// (news.js caches the card's response) shows the new counts when the card is opened again
function renderPairVote(container, suggestionId, patchnoteId, votes) {
    container.className = "pair-vote";
    container.innerHTML = "";

    [[true, "✓", siteText("Предложение верно", "Accurate match"), votes.up], [false, "✗", siteText("Предложение неверно", "Inaccurate match"), votes.down]].forEach(([correct, icon, title, count]) => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = `pair-vote-btn ${correct ? "pair-vote-yes" : "pair-vote-no"}`;
        button.classList.toggle("chosen", votes.mine === correct);
        button.title = title;
        button.textContent = `${icon} ${count}`;
        button.addEventListener("click", async () => {
            container.querySelectorAll("button").forEach((item) => { item.disabled = true; });
            const takeBack = votes.mine === correct;
            const options = takeBack ? { method: "DELETE" } : {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ correct }),
            };
            // a network error leaves the buttons as they were, re-enabled
            const response = await fetch(siteUrl(`/api/pairs/${suggestionId}/${patchnoteId}/vote`), options).catch(() => null);
            if (response && response.ok) Object.assign(votes, await response.json());
            renderPairVote(container, suggestionId, patchnoteId, votes);
        });
        container.appendChild(button);
    });
}

// the profile renders empty containers with the counts in data-votes
document.querySelectorAll(".pair-vote[data-votes]").forEach((container) => {
    const { suggestion, patchnote, votes } = container.dataset;
    renderPairVote(container, suggestion, patchnote, JSON.parse(votes));
});
