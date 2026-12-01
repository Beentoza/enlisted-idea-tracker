// small helpers shared by architect.js (the tab) and news.js (the news page)

// pluralize(5, ["игрок", "игрока", "игроков"]) -> "игроков"
function pluralize(count, forms) {
    const mod10 = count % 10;
    const mod100 = count % 100;
    if (mod10 === 1 && mod100 !== 11) return forms[0];
    if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return forms[1];
    return forms[2];
}

// "2021-01-17" -> "17.01.2021"
function formatDate(isoDate) {
    return siteLanguage === "en" ? isoDate : isoDate.split("-").reverse().join(".");
}

function makeLink(href, text, external) {
    const a = document.createElement("a");
    a.href = href;
    a.textContent = text;
    if (external) {
        a.target = "_blank";
        a.rel = "noopener";
    }
    return a;
}
