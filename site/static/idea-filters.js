// Both pages commit the same cookie; closing a popover discards unapplied changes.
function applyIdeaFilters(cookie, minScore, show, anchor) {
    const secure = location.protocol === "https:" ? "; Secure" : "";
    document.cookie = `${cookie}=${minScore}:${show.join(".")}; Path=/; Max-Age=31536000; SameSite=Lax${secure}`;
    for (const path of ["/", "/player", "/news"]) {
        document.cookie = `idea_filters=; Path=${path}; Max-Age=0; SameSite=Lax${secure}`;
    }
    const url = new URL(location.href);
    url.searchParams.delete("show");
    url.searchParams.delete("min_score");
    if (anchor) url.hash = anchor;
    history.replaceState(history.state, "", url);
    location.reload();
}
