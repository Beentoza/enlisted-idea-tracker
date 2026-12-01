const siteLanguage = document.documentElement.dataset?.siteLanguage || "ru";
const siteLocale = siteLanguage === "en" ? "en-US" : "ru-RU";
const sitePrefix = siteLanguage === "en" ? "/en" : "";
const siteHome = sitePrefix + "/";
const isSiteHome = () => window.location.pathname === siteHome;
const siteText = (ru, en) => siteLanguage === "en" ? en : ru;
const siteUrl = path => sitePrefix + path;
const sitePlural = (count, ru, en) => siteLanguage === "en"
    ? en[count === 1 ? 0 : 1]
    : pluralize(count, ru);
