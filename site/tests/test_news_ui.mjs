// Event-level regression tests without a browser or external packages.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

class Element {
    constructor(tag = 'div') {
        this.tagName = tag; this.children = []; this.handlers = {}; this.dataset = {};
        this.style = {}; this.attributes = {}; this.className = ''; this.textContent = '';
        this.classList = {
            contains: value => this.className.split(' ').includes(value),
            add: value => { if (!this.classList.contains(value)) this.className += ` ${value}`; },
            remove: value => { this.className = this.className.split(' ').filter(x => x !== value).join(' '); },
            toggle: (value, active) => this.classList[active ? 'add' : 'remove'](value),
        };
    }
    set innerHTML(value) { this.children = []; }
    appendChild(child) { this.children.push(child); child.parent = this; return child; }
    remove() { this.parent.children = this.parent.children.filter(child => child !== this); }
    setAttribute(key, value) { this.attributes[key] = value; }
    addEventListener(key, handler) { (this.handlers[key] ??= []).push(handler); }
    async emit(type, extra = {}) {
        for (const handler of this.handlers[type] ?? [])
            await handler({target: this, stopPropagation() {}, preventDefault() {}, ...extra});
    }
    querySelector(selector) { return this.counter; }
    closest() { return null; }
    getBoundingClientRect() { return {left: 30, top: 500, bottom: 520}; }
    get offsetWidth() { return 400; }
    get offsetHeight() { return 240; }
    scrollIntoView() { this.scrolled = true; }
    focus() { this.focused = true; }
    select() { this.selected = true; }
}

const popover = new Element(); popover.className = 'pn-popover hidden';
const marks = [new Element(), new Element()];
marks[0].dataset.ids = '1'; marks[1].dataset.ids = '2';
const authorRow = new Element(); authorRow.dataset.ids = '1,2'; authorRow.counter = new Element();
authorRow.dataset.username = 'ИгрокAlpha';
const otherAuthor = new Element(); otherAuthor.dataset.ids = '2'; otherAuthor.counter = new Element();
otherAuthor.dataset.username = 'Beta';
const authorSearch = new Element('input'); authorSearch.value = '';
const authorSearchStatus = new Element('p');
const doc = new Element();
doc.documentElement = {clientWidth: 900};
doc.getElementById = id => ({'pn-popover': popover, 'news-author-search': authorSearch,
    'news-author-search-status': authorSearchStatus}[id] ?? null);
doc.createElement = tag => new Element(tag);
doc.createTextNode = text => Object.assign(new Element('text'), {textContent: text});
doc.querySelectorAll = selector => selector.startsWith('.pn-mark') ? marks : [authorRow, otherAuthor];
const win = new Element();
Object.assign(win, {innerHeight: 600, scrollX: 0, scrollY: 100,
    location: {href: 'http://localhost:8000/news/10?lang=ru', hash: ''}});
let failNextPage = true, copied, fetchCount = 0, observedResize;
const people = Array.from({length: 8}, (_, i) => ({username: `Player${i}`, has_profile: true,
    bucket: 'exact', topic_likes: 0, topic_created_at: `2020-01-0${i + 1}`, topic_title: 'Topic',
    topic_url: 'https://example.org/topic', ce_score: 3, suggestion: 'Idea', suggestion_id: i}));
const context = {
    document: doc, window: win, URL, URLSearchParams,
    ResizeObserver: class { constructor(fn) { observedResize = fn; } observe() {} },
    navigator: {clipboard: {writeText: async value => {copied = value;}}},
    sharedPair: null,
    newsIdeaFilters: {min_score: 3, show: []}, patchnoteData: {1: {text: 'One', authors: 8}, 2: {text: 'Two', authors: 0}},
    makeLink: () => new Element('a'), pluralize: () => 'авторов', formatDate: value => value,
    renderPairVote() {},
    fetch: async url => {
        fetchCount++;
        const query = new URL(url, win.location.href).searchParams;
        const offset = Number(query.get('offset')), limit = Number(query.get('limit'));
        if (offset === 5 && failNextPage) { failNextPage = false; return {ok: false, status: 503}; }
        return {ok: true, json: async () => ({authors: people.slice(offset, offset + limit), total_authors: 8})};
    },
};
vm.createContext(context);
// Profile holders are absent in this news-page fixture.
const originalQuery = doc.querySelectorAll;
doc.querySelectorAll = selector => selector === '[data-pair-link]' ? [] : originalQuery(selector);
vm.runInContext(readFileSync(new URL('../static/locale.js', import.meta.url), 'utf8'), context);
vm.runInContext(readFileSync(new URL('../static/pair-links.js', import.meta.url), 'utf8'), context);
const newsSource = readFileSync(new URL('../static/news.js', import.meta.url), 'utf8');
vm.runInContext(newsSource, context);
const settle = () => new Promise(resolve => setImmediate(resolve));
function descendants(element) { return element.children.flatMap(child => [child, ...descendants(child)]); }
function matching(className) { return descendants(popover).filter(el => el.classList.contains(className)); }

await marks[0].emit('click'); await settle();
assert.equal(matching('patchnote-author').length, 5);
assert.deepEqual(matching('match-date-score').map(row => row.textContent),
    people.slice(0, 5).map(author => `${author.topic_created_at} · `));
assert.equal(matching('match-kind').length, 0, 'implementation labels are absent for exact matches');
assert.equal(matching('patchnote-first').length, 1);
assert.equal(popover.style.top, '352px', 'card flips above a low quote');
const more = matching('patchnote-authors-more')[0];
await more.emit('click');
assert.match(more.textContent, /Повторить/);
assert.equal(more.disabled, false);
await more.emit('click');
assert.equal(matching('patchnote-author').length, 8);
assert.equal(matching('patchnote-first').length, 1);
assert.equal(matching('patchnote-authors-more').length, 0);
assert.equal(fetchCount, 3, 'failed page is retried');
assert.equal(matching('pn-close').length, 0);
const copy = matching('pn-copy')[0];
assert.equal(copy.attributes['aria-label'], 'Скопировать ссылку на патчноут');
await copy.emit('click');
assert.equal(copied, 'http://localhost:8000/news/10?lang=ru#pn-1');
assert.equal(copy.title, 'Ссылка скопирована');
assert.equal(copy.textContent, '', 'copy stays an icon after copying');
const pairCopy = matching('pair-copy')[0];
win.location.href = 'http://localhost:8000/news/10?lang=en&min_score=2&show=near&patchnote_id=2&suggestion_id=100#pn-2';
await pairCopy.emit('click');
assert.equal(copied, 'http://localhost:8000/news/10?lang=ru&patchnote_id=1&suggestion_id=0#pn-1');
await authorRow.emit('click'); await settle();
assert.equal(authorRow.counter.textContent, '1 из 2');
const beforeSearch = fetchCount;
authorSearch.value = '  иГрОкaLPHa  ';
await authorSearch.emit('input');
assert.equal(authorRow.hidden, false, 'nickname search ignores case and surrounding whitespace');
assert.equal(otherAuthor.hidden, true);
assert.equal(authorSearchStatus.textContent, 'Найдено: 1 из 2');
assert.equal(authorSearchStatus.hidden, false);
await authorRow.emit('click');
assert.equal(authorRow.counter.textContent, '2 из 2');
assert.equal(marks[1].classList.contains('active'), true);
authorSearch.value = '<missing>';
await authorSearch.emit('input');
assert.equal(authorRow.hidden, true);
assert.equal(otherAuthor.hidden, true);
assert.equal(authorSearchStatus.textContent, 'Никого не найдено');
authorSearch.value = '';
await authorSearch.emit('input');
assert.equal(authorRow.hidden, false);
assert.equal(otherAuthor.hidden, false);
assert.equal(authorSearchStatus.hidden, true);
assert.equal(fetchCount, beforeSearch, 'search filters local rows without requests');
await authorRow.emit('keydown', {key: 'Enter'}); await settle();
assert.equal(authorRow.counter.textContent, '1 из 2');
observedResize();
await doc.emit('click');
assert.equal(popover.classList.contains('hidden'), true);

// A pair excluded by both recipient filters is shown without loading/deduplicating authors.
context.sharedPair = {patchnote_id: 2, author: {...people[6], bucket: 'near', ce_score: 2}};
win.location.href = 'http://localhost:8000/news/10?lang=en&patchnote_id=2&suggestion_id=6#pn-1';
win.location.hash = '#pn-1';
const beforeShared = fetchCount;
vm.runInContext(newsSource, context);
assert.equal(marks[1].classList.contains('active'), true, 'pair id overrides a conflicting hash');
assert.equal(matching('patchnote-author').length, 1);
assert.equal(matching('patchnote-author')[0].dataset.suggestion, 6);
assert.equal(matching('patchnote-first').length, 0, 'shared pair does not claim first authorship');
assert.equal(matching('match-kind').length, 0, 'a similar change has no implementation label');
const [dateScore, copyHolder] = matching('match-meta')[0].children;
assert.equal(dateScore.textContent, `${people[6].topic_created_at} · `);
assert.equal(dateScore.children[0].textContent, 'score: 2');
assert.equal(copyHolder.children[0], matching('pair-copy')[0]);
assert.equal(fetchCount, beforeShared, 'selected pair needs no filtered authors request');
assert.deepEqual(context.newsIdeaFilters, {min_score: 3, show: []});
assert.equal(doc.cookie, undefined, 'opening shared pair never writes filters');
await matching('pn-copy')[0].emit('click');
assert.equal(copied, 'http://localhost:8000/news/10?lang=en#pn-2', 'patchnote copy clears pair selection');
await matching('pair-copy')[0].emit('click');
assert.equal(copied, 'http://localhost:8000/news/10?lang=en&patchnote_id=2&suggestion_id=6#pn-2');
console.log('News UI: author search, pagination, retry, copy, cycling, positioning, exact shared pair and unchanged filters passed.');
