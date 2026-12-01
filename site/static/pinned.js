// Pinned profile: the "📌 Закрепить" button next to the nickname on a profile, and the 📌 link
// left of the dice in the menu that leads back to it. One nickname, saved in this browser only:
// the server never needs it, so no cookie that would ride along with every request.
(() => {
    const STORAGE_KEY = siteLanguage === "en" ? "pinnedPlayer.en" : "pinnedPlayer";
    const menuLink = document.getElementById("pinned-player");
    const pinButton = document.getElementById("pin-btn");

    // storage can be blocked (private mode, site data off): then there is just nothing pinned
    function load() {
        try {
            return localStorage.getItem(STORAGE_KEY);
        } catch {
            return null;
        }
    }

    function save(nickname) {
        try {
            if (nickname) {
                localStorage.setItem(STORAGE_KEY, nickname);
            } else {
                localStorage.removeItem(STORAGE_KEY);
            }
        } catch {
            // not persisted, the buttons still show the choice on this page
        }
    }

    // nothing pinned: the link is hidden, an empty button would only squeeze the search field
    function renderMenu(nickname) {
        if (!menuLink) return;
        menuLink.classList.toggle("hidden", !nickname);
        if (nickname) {
            menuLink.href = siteUrl(`/player/${encodeURIComponent(nickname)}`);
            menuLink.title = `${siteText("Закреплённый профиль:", "Pinned profile:")} ${nickname}`;
        }
    }

    function renderButton(nickname) {
        if (!pinButton) return;
        const pinned = nickname === pinButton.dataset.nickname;
        pinButton.classList.toggle("active", pinned);
        // no words on the button: the state is the frame and the pin's brightness, the words go to the tooltip
        pinButton.title = pinned ? siteText("Профиль закреплён. Нажми, чтобы открепить", "Profile pinned. Select to unpin.") : siteText("Закрепить: ссылка появится в меню слева от кубика", "Pin this profile to the sidebar.");
        pinButton.setAttribute("aria-label", pinned ? siteText("Открепить профиль", "Unpin profile") : siteText("Закрепить профиль", "Pin profile"));
        pinButton.setAttribute("aria-pressed", pinned);
    }

    let current = load();
    renderMenu(current);
    renderButton(current);

    // pinning another profile replaces the old one, clicking the pinned one unpins it
    pinButton?.addEventListener("click", () => {
        current = current === pinButton.dataset.nickname ? null : pinButton.dataset.nickname;
        save(current);
        renderMenu(current);
        renderButton(current);
    });
})();
