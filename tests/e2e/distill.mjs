// Distill web scenario: library -> book page -> reader, on the shared reader platform.
//
//   DISTILL_USER_DB=$TMPDIR/distill_user_e2e.db PORT=5003 venv/bin/python -m distill.app
//   cd tests/e2e && node distill.mjs
//
// Exits 1 on any FAIL or console error. Screenshots go to screenshots/distill_*.png.

import { chromium } from 'playwright';
import { mkdirSync } from 'node:fs';

const BASE = process.env.BASE_URL || 'http://localhost:5003';
const SLUG = process.env.DISTILL_SLUG || 'atomic-habits';
const ZH_SLUG = process.env.DISTILL_ZH_SLUG || 'quanqiutongshi-zhangjie-zongjie';
// Books that hold real keypoints blocks (the two above have none); the label check falls back to an
// injected element, and says so, if a book has none.
const KEYPOINTS_SLUG = process.env.DISTILL_KEYPOINTS_SLUG || 'numbers-dont-lie';
const KEYPOINTS_ZH_SLUG = process.env.DISTILL_KEYPOINTS_ZH_SLUG || 'why-nations-fail';
const SHOTS = new URL('./screenshots/', import.meta.url).pathname;
mkdirSync(SHOTS, { recursive: true });

let failures = 0;
const fail = (msg) => { failures++; console.error(`FAIL: ${msg}`); };
const check = (ok, msg) => { if (!ok) fail(msg); else console.log(`ok   ${msg}`); };

const browser = await chromium.launch({ headless: !process.env.HEADED });
const problems = [];
async function newPage(options) {
  const context = await browser.newContext(options);
  const pg = await context.newPage();
  pg.on('pageerror', (e) => problems.push(`pageerror: ${e.message}`));
  pg.on('console', (m) => { if (m.type() === 'error') problems.push(`console: ${m.text()}`); });
  pg.on('requestfailed', (r) => {
    if (r.url().startsWith(BASE)) problems.push(`request failed: ${r.url()} ${r.failure()?.errorText}`);
  });
  pg.on('response', (r) => {
    if (r.url().startsWith(BASE) && r.status() >= 400) problems.push(`HTTP ${r.status()}: ${r.url()} (page ${pg.url()})`);
  });
  return pg;
}
const page = await newPage({ viewport: { width: 1280, height: 900 } });

// An installed app must render its sign-in entry without an account cookie.
// Simulate the gateway's expired session, then use the local authenticated login.
await page.route('**/api/auth/check', route => route.fulfill({status: 200, contentType: 'application/json', body: '{"authenticated":false}'}));
await page.goto(`${BASE}/launch`);
check(await page.locator('a', {hasText: 'Sign in'}).isVisible(), 'PWA launch offers sign-in with an expired session');
check(await page.locator('link[rel="stylesheet"],script[src]').count() === 0, 'signed-out launch requires no private assets');
await page.unroute('**/api/auth/check');
await page.locator('a', {hasText: 'Sign in'}).click();
await page.waitForURL(`${BASE}/`);
check(new URL(page.url()).pathname === '/', 'sign-in returns to the library');
await page.goto(`${BASE}/launch`);
await page.waitForURL(`${BASE}/`);
check(new URL(page.url()).pathname === '/', 'PWA launch resumes an authenticated session');

const anchorsReady = (pg = page) => pg.waitForSelector('#continuous-reader-content [data-reader-anchor]', { timeout: 15000 });

// The first anchored block on the current page: what "where I am" means after a reload.
const firstAnchor = () => page.evaluate(() => {
  const el = [...document.querySelectorAll('#continuous-reader-content [data-reader-anchor]')].find((e) => {
    const r = e.getBoundingClientRect();
    return r.height > 0 && r.bottom > 0 && r.top < innerHeight && getComputedStyle(e).display !== 'none';
  });
  return el ? el.getAttribute('data-reader-anchor') : null;
});

// Per-page checks, run on every page turned: anchored blocks fit the page, and
// list items / table cells keep their separating whitespace in the DOM text.
const inspectPage = (pg = page) => pg.evaluate(() => {
  const wrapper = document.querySelector('.pagination-wrapper');
  const pageBottom = wrapper ? wrapper.getBoundingClientRect().bottom : innerHeight;
  const overflowing = [];
  for (const el of document.querySelectorAll('#continuous-reader-content [data-reader-anchor]')) {
    const r = el.getBoundingClientRect();
    if (r.height === 0 || getComputedStyle(el).display === 'none') continue;
    if (r.bottom > pageBottom + 1) {
      overflowing.push(`${el.tagName}.${el.className} bottom=${Math.round(r.bottom)} page=${Math.round(pageBottom)}`);
    }
  }
  const nestedScrollers = [...document.querySelectorAll('#continuous-reader-content .pagination-page-container *')]
    .filter(el => {
      const css = getComputedStyle(el);
      return (el.scrollHeight > el.clientHeight + 1 && ['auto', 'scroll'].includes(css.overflowY))
        || (el.scrollWidth > el.clientWidth + 1 && ['auto', 'scroll'].includes(css.overflowX));
    }).map(el => `${el.tagName}.${el.className}`);
  const merged = [];
  for (const list of document.querySelectorAll('#continuous-reader-content ul, #continuous-reader-content ol')) {
    const items = [...list.children].filter((c) => c.tagName === 'LI').map((c) => c.textContent);
    for (let i = 1; i < items.length; i++) if (!list.textContent.includes(`${items[i - 1]}\n${items[i]}`)) merged.push(`li: ${items[i - 1]} | ${items[i]}`);
  }
  for (const row of document.querySelectorAll('#continuous-reader-content table.reader-table tr')) {
    const cells = [...row.children].map((c) => c.textContent);
    for (let i = 1; i < cells.length; i++) if (!row.textContent.includes(`${cells[i - 1]} ${cells[i]}`)) merged.push(`td: ${cells[i - 1]} | ${cells[i]}`);
  }
  const img = [...document.querySelectorAll('#continuous-reader-content figure.reader-figure img')]
    .find((i) => i.getBoundingClientRect().height > 0);
  return {
    overflowing, merged, nestedScrollers,
    imageOk: img ? img.complete && img.naturalWidth > 0 : null,
    hasTable: !!document.querySelector('#continuous-reader-content .reader-flow-table-cell'),
    hasList: !!document.querySelector('#continuous-reader-content .reader-flow-item'),
  };
});

// Fetch every unit of a book and record which chapters hold which block types. Runs in the page.
const scanBlocks = (pg) => pg.evaluate(async () => {
  const id = JSON.parse(document.getElementById('page-root').dataset.book).id;
  const api = withBasePath(window.READER_CONFIG.api_base);
  const manifest = (await (await fetch(`${api}/reader/books/${id}/manifest`)).json()).manifest;
  const kinds = new Map();
  for (const segment of manifest.segments) {
    const data = (await (await fetch(`${api}/reader/books/${id}/segments/${segment.id}?mode=summary`)).json()).segment;
    for (const unit of data.units) {
      const type = JSON.parse(unit.content).type;
      if (!kinds.has(unit.chapter_id)) kinds.set(unit.chapter_id, new Set());
      kinds.get(unit.chapter_id).add(type);
    }
  }
  return [...kinds].map(([chapter, types]) => ({ chapter, types: [...types] }));
});

// Page through a chapter with ArrowRight, inspecting every page. Stops once an image and a table
// have both been seen and at least `minPages` pages were walked.
async function walkChapter(pg, chapter, minPages, shotPrefix) {
  await pg.goto(`${BASE}/books/${SLUG}/read?chapter=${chapter}`, { waitUntil: 'networkidle' });
  await anchorsReady(pg);
  const seen = { image: false, table: false, list: false, nestedScrollers: [], imageBroken: false, pages: 0, overflow: [], merged: [] };
  for (let i = 0; i < 150 && (!(seen.image && seen.table) || i < minPages); i++, seen.pages++) {
    const info = await inspectPage(pg);
    seen.overflow.push(...info.overflowing);
    seen.nestedScrollers.push(...info.nestedScrollers);
    seen.merged.push(...info.merged);
    if (info.imageOk !== null) {
      if (!seen.image) await pg.screenshot({ path: `${SHOTS}${shotPrefix}_figure.png` });
      seen.image = true;
      if (!info.imageOk) seen.imageBroken = true;
    }
    if (info.hasTable && !seen.table) { seen.table = true; await pg.screenshot({ path: `${SHOTS}${shotPrefix}_table.png` }); }
    if (info.hasList && !seen.list) { seen.list = true; await pg.screenshot({ path: `${SHOTS}${shotPrefix}_list.png` }); }
    await pg.keyboard.press('ArrowRight');
    await pg.waitForTimeout(120);
  }
  return seen;
}

// The ::before label of a real rendered keypoints block, found by paging to one; null if the
// book has none. `chapters` come from scanBlocks.
async function realKeypointsLabel(pg, slug, chapters) {
  const target = chapters.find((c) => c.types.includes('keypoints'));
  if (!target) return null;
  await pg.goto(`${BASE}/books/${slug}/read?chapter=${target.chapter}`, { waitUntil: 'networkidle' });
  await anchorsReady(pg);
  for (let i = 0; i < 120; i++) {
    const content = await pg.evaluate(() => {
      const el = [...document.querySelectorAll('#continuous-reader-content .reader-flow-keypoints-label')]
        .find((e) => e.getBoundingClientRect().height > 0);
      return el ? JSON.stringify(el.textContent) : null;
    });
    if (content) return content;
    await pg.keyboard.press('ArrowRight');
    await pg.waitForTimeout(100);
  }
  return null;
}
const syntheticKeypointsLabel = (pg) => pg.evaluate(() => {
  const ul = document.createElement('ul');
  ul.className = 'reader-keypoints';
  document.body.appendChild(ul);
  const content = getComputedStyle(ul, '::before').content;
  ul.remove();
  return content;
});
async function keypointsLabel(pg, slug) {
  await pg.goto(`${BASE}/books/${slug}/read`, { waitUntil: 'networkidle' });
  await anchorsReady(pg);
  const real = await realKeypointsLabel(pg, slug, await scanBlocks(pg));
  if (real) { console.log(`     (${slug}: label read from a real keypoints block)`); return real; }
  console.log(`     (${slug}: no keypoints block in the book, using an injected element)`);
  return syntheticKeypointsLabel(pg);
}

try {
  // --- Library -> book page -> reader -------------------------------------
  await page.goto(`${BASE}/`, { waitUntil: 'networkidle' });
  check(await page.locator('.distill-tile').count() > 0, 'library lists books');
  check(await page.locator('.distill-tabs').count() === 0, 'no tabs');
  check(await page.locator('#library .distill-grid').count() === 1, 'home holds the whole library');
  const panel = page.locator('.distill-filter-panel');
  check(await panel.isVisible() && await page.locator('.distill-filter-toggle').isHidden(), 'desktop: filters stay visible');
  const desktopSize = page.viewportSize();
  await page.setViewportSize({ width: 375, height: 667 });
  check(await panel.isHidden(), 'phone: filters start hidden');
  await page.locator('.distill-filter-toggle').click();
  check(await panel.isVisible(), 'phone: the Filters button opens them');
  await page.setViewportSize(desktopSize);
  await page.selectOption('select[name="lang"]', 'en');
  await page.waitForURL(/lang=en/);
  check(await page.locator('.distill-tile[lang="zh"]').count() === 0, 'choosing a filter applies at once');
  check(new URL(page.url()).hash === '#library', 'a filter returns to the library section');
  await page.goto(`${BASE}/`, { waitUntil: 'networkidle' });
  check(await page.locator('.distill-tile .distill-cover').count() === await page.locator('.distill-tile').count(), 'every book has a cover image or placeholder');
  await page.emulateMedia({ colorScheme: 'dark' });
  check(await page.evaluate(() => getComputedStyle(document.body).colorScheme.includes('light') && getComputedStyle(document.body).backgroundColor === 'rgb(246, 241, 231)'), 'home stays daylight with an OS dark preference');
  check(await page.title() === 'Distill', 'home tab title is exactly Distill');
  const chineseTitle = page.locator('.distill-tile[lang="zh"] h3').first();
  if (await chineseTitle.count()) check(await chineseTitle.evaluate(el => getComputedStyle(el).fontFamily.includes('Distill Kai')), 'home Chinese titles use the approved Kai face');
  await page.screenshot({ path: `${SHOTS}distill_library.png`, fullPage: false });

  await page.click(`a.distill-tile[href*="/books/${SLUG}?"]`);
  await page.waitForSelector('main.distill-book');
  check(/\/books\/[^/]+$/.test(new URL(page.url()).pathname) && (await page.locator('h1').innerText()).length > 0, 'library leads to the book page with an h1');
  check(await page.locator('.toc-part-title').count() > 0, 'book page has part headings');
  check(await page.evaluate(() => getComputedStyle(document.body).colorScheme.includes('light')), 'book page stays daylight with an OS dark preference');
  const firstPart = page.locator('details.distill-toc-part').first();
  if (await firstPart.count()) {
    if (await firstPart.getAttribute('open') !== null) await firstPart.locator('summary').click();
    await firstPart.locator('summary').click();
    check(await firstPart.locator('a').first().isVisible(), 'opening a contents part exposes its chapter links');
  }
  for (const width of [320, 390]) {
    await page.setViewportSize({width, height: 844});
    check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `English book page fits ${width}px`);
  }
  await page.goto(`${BASE}/books/${ZH_SLUG}`);
  await page.evaluate(() => document.fonts.ready);
  check(await page.locator('h1').evaluate(el => getComputedStyle(el).fontFamily.includes('Distill Kai')), 'Chinese book heading uses Kai');
  check(await page.evaluate(() => document.fonts.check('16px "Distill Kai"', '全球通史')), 'self-hosted Kai font loads');
  for (const width of [320, 390]) {
    await page.setViewportSize({width, height: 844});
    check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `Chinese book page fits ${width}px`);
  }
  await page.setViewportSize({width:1280, height:900});
  await page.goto(`${BASE}/books/${SLUG}`);
  await page.emulateMedia({ colorScheme: 'light' });
  await page.screenshot({ path: `${SHOTS}distill_book.png`, fullPage: false });

  await page.click('a.home-action-primary');
  await anchorsReady();
  check(new URL(page.url()).pathname.endsWith(`/books/${SLUG}/read`), 'read link opens the reader');
  check(await page.locator('#continuous-reader-content [data-reader-anchor]').count() > 0, 'reader shows anchored blocks');
  const modeSelector = page.locator('#reader-mode-settings');
  check(await modeSelector.count() === 0 || !(await modeSelector.isVisible()), 'mode selector is absent or hidden');
  check(!(await page.locator('#reader-toc-panel').isVisible()) && !(await page.locator('#reading-settings-panel').isVisible()),
    'contents and settings panels start closed');
  await page.screenshot({ path: `${SHOTS}distill_reader.png` });
  await page.click('#reader-toc-button');
  check(await page.locator('.reader-toc-part').count() > 0, 'reader TOC preserves part headings');
  check(await page.locator('#reader-toc-list [aria-current="location"]').count() === 1, 'reader TOC marks the current chapter');
  check(await page.evaluate(() => document.getElementById('reader-toc-panel').contains(document.activeElement)), 'opening Contents transfers focus');
  await page.keyboard.press('Escape');
  check(!(await page.locator('#reader-toc-panel').isVisible()), 'Escape closes Contents');
  check(await page.evaluate(() => document.activeElement.id === 'reader-toc-button'), 'closing Contents restores focus');


  // --- Find a chapter with both an image and a table, via the API ---------
  const found = await scanBlocks(page);
  const both = found.find((c) => c.types.includes('image') && c.types.includes('table'));
  check(!!both, `a chapter with an image and a table exists (chapter ${both?.chapter})`);

  if (both) {
    // Desktop, then a small phone (375x667), where lists taller than a page used to be clipped.
    for (const [name, options, minPages] of [
      ['desktop', { viewport: { width: 1280, height: 900 } }, 20],
      ['mobile', { viewport: { width: 375, height: 667 }, isMobile: true, hasTouch: true }, 60],
    ]) {
      // Leave the desktop reader first: two live sessions on one book legitimately conflict (409).
      if (name === 'mobile') await page.goto(`${BASE}/`, { waitUntil: 'networkidle' });
      const pg = name === 'desktop' ? page : await newPage(options);
      const seen = await walkChapter(pg, both.chapter, minPages, name === 'desktop' ? 'distill' : 'distill_mobile');
      check(seen.image && !seen.imageBroken, `${name}: figure images load (naturalWidth > 0)`);
      check(seen.image && seen.table, `${name}: paged through ${seen.pages} pages to an image and a table`);
      check(seen.nestedScrollers.length === 0, `${name}: no nested scrollable reading components`);
      check(seen.overflow.length === 0, `${name}: no anchored block overflows its page${seen.overflow.length ? ': ' + [...new Set(seen.overflow)].slice(0, 3).join('; ') : ''}`);
      check(seen.merged.length === 0, `${name}: list items and table cells keep separating whitespace${seen.merged.length ? ': ' + seen.merged.slice(0, 3).join('; ') : ''}`);
      if (name === 'mobile') await pg.screenshot({ path: `${SHOTS}distill_mobile_reader.png` });
    }
  }

  // --- Key points label comes from CSS, per language ----------------------
  const label = await keypointsLabel(page, KEYPOINTS_SLUG);
  check(label === '"Key points"', `.reader-keypoints::before is ${label}`);

  // --- A reload restores the same place -----------------------------------
  // Deliberately navigates to /read with no ?chapter instead of page.reload(): a reload of
  // ?chapter=X would legitimately reopen chapter X's start, so only a saved place can explain a match.
  await page.goto(`${BASE}/books/${SLUG}/read?chapter=${found.find((c) => c.types.length)?.chapter ?? ''}`, { waitUntil: 'networkidle' });
  await anchorsReady();
  // Pause past the reader's 600 ms save debounce so each forward turn is saved as sequential reading.
  for (let i = 0; i < 3; i++) { await page.keyboard.press('ArrowRight'); await page.waitForTimeout(750); }
  await page.waitForTimeout(1500);
  const before = await firstAnchor();
  await page.goto(`${BASE}/books/${SLUG}/read`, { waitUntil: 'networkidle' });
  await anchorsReady();
  await page.waitForTimeout(500);
  const after = await firstAnchor();
  check(!!before && before === after, `reload restores the first anchor (${before} -> ${after})`);

  // --- Library shows it under Reading now ---------------------------------
  await page.goto(`${BASE}/`, { waitUntil: 'networkidle' });
  check(await page.locator(`.home-now a.home-action-primary[href*="/books/${SLUG}/read?"]`).count() === 1, 'home leads with the book in progress');
  check(/(Chapter \d+ of \d+|Overview).*min left/.test(await page.locator('.home-where').innerText()), 'home shows where you are and the time left');
  check(await page.locator('.home-now').evaluate(el => el.compareDocumentPosition(document.getElementById('library')) & Node.DOCUMENT_POSITION_FOLLOWING), 'library follows the current book');
  const sideBySide = async () => {
    const [a, b] = await page.locator('.home-now .home-action').all();
    const [x, y] = [await a.boundingBox(), await b.boundingBox()];
    return Math.abs(x.y - y.y) < 2 && Math.abs(x.width - y.width) < 2;
  };
  check(await sideBySide(), 'desktop: Continue and Listen are side by side, the same size');
  const desk = await page.evaluate(() => { const n = document.querySelector('.home-now').getBoundingClientRect(), l = document.getElementById('library').getBoundingClientRect(); return { beside: l.left >= n.right - 1, top: Math.abs(l.top - n.top) < 2, width: l.width }; });
  check(desk.beside && desk.top && desk.width > 700, `desktop: book on the left, library fills the rest (${JSON.stringify(desk)})`);
  await page.evaluate(() => scrollTo(0, 800));
  await page.waitForTimeout(100);
  check(Math.abs(await page.locator('.home-now').evaluate(el => el.getBoundingClientRect().top)) < 2, 'desktop: the book stays put while the library scrolls');
  await page.screenshot({ path: `${SHOTS}distill_home_desktop.png` });
  await page.evaluate(() => scrollTo(0, 0));
  const logoInPanel = await page.evaluate(() => { const h = document.querySelector('.distill-header').getBoundingClientRect(), n = document.querySelector('.home-now').getBoundingClientRect(); return h.left >= n.left && h.right <= n.right && h.top >= n.top; });
  check(logoInPanel, 'desktop: the logo sits inside the book panel');
  check(await page.locator('#library').evaluate(el => el.getBoundingClientRect().top + scrollY) < 2, 'desktop: the library starts at the top of the window');
  const fit = await page.evaluate(() => { const lib = document.getElementById('library').getBoundingClientRect(), box = s => document.querySelector(s).getBoundingClientRect(); return { sort: box('select[name="sort"]').right <= lib.right, sameLine: Math.abs(box('.distill-status-switch').top - box('.distill-search').top) < 24 && box('.distill-search').left >= box('.distill-status-switch').right, wide: document.documentElement.scrollWidth <= innerWidth }; });
  check(fit.sort && fit.sameLine && fit.wide, `desktop: filters fit, status and search share a line (${JSON.stringify(fit)})`);
  await page.locator('.distill-status-switch a', { hasText: 'Unread' }).click();
  await page.waitForURL(/status=unread/);
  await page.waitForTimeout(150);
  check(await page.evaluate(() => scrollY) === 0 && await page.locator('.distill-header').isVisible(), 'desktop: Unread does not scroll the page');
  await page.goto(`${BASE}/`, { waitUntil: 'networkidle' });
  await page.evaluate(() => scrollTo(0, 0));
  const deskSize = page.viewportSize();
  for (const width of [320, 390]) {
    await page.setViewportSize({ width, height: 844 });
    check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `home fits ${width}px`);
    check(await sideBySide(), `${width}px: Continue and Listen are side by side`);
    check(await page.locator('.home-now .home-action').first().evaluate(el => el.getBoundingClientRect().bottom <= innerHeight), `${width}px: Continue is on the first screen`);
  }
  await page.locator('.home-search-link').click();
  await page.waitForTimeout(100);
  check(Math.abs(await page.locator('#library').evaluate(el => el.getBoundingClientRect().top)) < 2, 'phone: Search jumps to the library');
  await page.evaluate(() => scrollTo(0, 0));
  await page.screenshot({ path: `${SHOTS}distill_home_phone.png` });
  await page.setViewportSize(deskSize);
  await page.screenshot({ path: `${SHOTS}distill_library_reading_now.png` });

  // --- Cache isolation from Plainly (same origin in production) -----------
  const dbs = (await page.evaluate(() => indexedDB.databases())).map((d) => d.name);
  check(dbs.includes('distill-reader-v1'), `IndexedDB has distill-reader-v1 (${dbs.join(', ')})`);
  check(!dbs.includes('summra-reader-v2'), 'IndexedDB has no summra-reader-v2');

  // --- Chinese book -------------------------------------------------------
  await page.goto(`${BASE}/books/${ZH_SLUG}/read`, { waitUntil: 'networkidle' });
  await anchorsReady();
  check(await page.evaluate(() => document.documentElement.lang) === 'zh', 'zh reader has lang=zh');
  // Both apps use this same platform. A no-space Chinese paragraph must fill
  // the preceding page and continue, retaining formatting, anchors and place.
  const chineseSplit = await page.evaluate(async () => {
    const {applyReaderPlatform} = await import('/static/shared/js/platform.js');
    class Fixture {}
    applyReaderPlatform(Fixture);
    const app = new Fixture();
    app.initReaderPlatform();
    app.continuousReader = {active: true, mode: 'summary', unitsById: new Map([
      ['1.0', {word_count: 1}], ['1.1', {word_count: 1}],
    ])};
    const container = document.createElement('div');
    container.className = 'continuous-reader-content';
    container.style.cssText = 'position:absolute;left:-9999px;width:335px';
    const short = '本章以鲁道夫菲尔绍的生平开篇。'.repeat(3);
    const long = '细胞是生命的基本单位，研究者用显微镜发现了隐形的世界。'.repeat(100);
    container.innerHTML = `<p data-reader-anchor="1.0" data-reader-word-count="1">${short}</p><p data-reader-anchor="1.1" data-reader-word-count="1"><em>${long}</em>𠮷野家DNA</p>`;
    document.querySelector('#continuous-reader-section').appendChild(container);
    const style = getComputedStyle(container);
    const box = `width:${container.offsetWidth}px;padding:${style.padding};box-sizing:${style.boxSizing};font-size:${style.fontSize};line-height:${style.lineHeight}`;
    app.calculatePages(container);
    const overflows = [], texts = [], slacks = [], markers = [];
    let emphasis = true;
    for (const [index, html] of app.pagination.pages.entries()) {
      const el = document.createElement('div');
      el.className = 'pagination-page-container';
      el.style.cssText = `position:absolute;left:-9999px;${box};height:${app.pagination.containerHeight}px;overflow:hidden`;
      el.innerHTML = html;
      container.parentElement.appendChild(el);
      overflows.push(el.scrollHeight > app.pagination.containerHeight + 1);
      texts.push(el.textContent.replace(/\s/g, ''));
      const last = el.lastElementChild;
      slacks.push(el.getBoundingClientRect().bottom - last.getBoundingClientRect().bottom);
      const longFragment = el.querySelector('[data-reader-anchor="1.1"]');
      if (longFragment?.textContent.includes('细胞') && !longFragment.querySelector('em')) emphasis = false;
      app.pagination.currentPage = index;
      const anchor = el.querySelector('[data-reader-anchor]');
      const offset = app.continuousMarkerOffset(anchor);
      markers.push(app.findContinuousPageForMarker({paragraph_id: anchor.dataset.readerAnchor, offset}) === index);
      el.remove();
    }
    const first = app.pagination.pages[0];
    container.remove();
    return {pages: texts.length, allText: texts.join('') === short + long + '𠮷野家DNA',
      overflows, slacks, markers, emphasis, fillsFirst: first.includes('data-reader-anchor="1.1"')};
  });
  check(chineseSplit.pages > 2 && chineseSplit.fillsFirst, 'Chinese paragraph splits and starts in remaining page space');
  check(chineseSplit.allText && chineseSplit.emphasis, 'Chinese paragraph retains every character, inline markup and anchors');
  check(!chineseSplit.overflows.some(Boolean), 'Chinese continuation pages never clip content');
  check(chineseSplit.slacks.slice(0, -1).every(gap => gap < 90), 'Chinese continuation pages fill available height');
  check(chineseSplit.markers.every(Boolean), 'Chinese saved offsets restore each continuation page');

  await page.screenshot({ path: `${SHOTS}distill_zh.png` });
  const flatFlow = await page.evaluate(async () => {
    const {applyReaderPlatform} = await import('/static/shared/js/platform.js');
    class Fixture {classifyUnit(text) {return JSON.parse(text);}}
    applyReaderPlatform(Fixture);
    const app = new Fixture(); app.initReaderPlatform();
    app.continuousReader = {active: true, mode: 'summary', unitsById: new Map()};
    const words = (prefix, n) => Array.from({length:n}, (_, i) => `${prefix}${i}`).join(' ');
    const blocks = [
      {type:'ol', items:[words('L',500), 'Second item']},
      {type:'table', header:['Topic','Explanation'], rows:[['Cell',words('T',650)],['Energy','All preserved']]},
      {type:'keypoints', items:[words('K',450)]},
    ];
    const container = document.createElement('div'); container.className='continuous-reader-content';
    container.style.cssText='position:absolute;left:-9999px;width:335px';
    container.innerHTML=blocks.map((block,i)=>app.continuousReaderBlocks(JSON.stringify(block)).map(part=>
      `<${part.tag} class="${part.className}" data-reader-flow="true" data-reader-anchor="90.${i}" data-reader-word-count="1">${part.content}</${part.tag}>`).join('')).join('');
    const expected=container.textContent.replace(/\s/g,'');
    document.querySelector('#continuous-reader-section').appendChild(container);
    const cs=getComputedStyle(container);
    const box=`width:${container.offsetWidth}px;padding:${cs.padding};box-sizing:${cs.boxSizing};font-size:${cs.fontSize};line-height:${parseFloat(cs.lineHeight)/parseFloat(cs.fontSize)}`;
    app.calculatePages(container);
    let text='', overflow=false, scroll=false, restore=true;
    const details=[];
    const sources=new Set();
    for (const [index,html] of app.pagination.pages.entries()) {
      const el=document.createElement('div'); el.className='pagination-page-container';
      el.setAttribute('data-font',document.getElementById('continuous-reader-section').getAttribute('data-font'));
      el.style.cssText=`position:absolute;left:-9999px;${box};height:${app.pagination.containerHeight}px;overflow:hidden`;
      el.innerHTML=html; container.parentElement.appendChild(el);
      text+=el.textContent.replace(/\s/g,'');
      overflow ||= el.scrollHeight > app.pagination.containerHeight+1;
      if (el.scrollHeight > app.pagination.containerHeight+1) details.push({index,scroll:el.scrollHeight,height:app.pagination.containerHeight,font:getComputedStyle(el).fontFamily,line:getComputedStyle(el).lineHeight,last:el.lastElementChild?.outerHTML.slice(-300)});
      for (const child of el.querySelectorAll('*')) {
        const css=getComputedStyle(child);
        scroll ||= ['auto','scroll'].includes(css.overflowY) || ['auto','scroll'].includes(css.overflowX);
      }
      const anchor=el.querySelector('[data-reader-anchor]'); sources.add(anchor.dataset.readerAnchor);
      app.pagination.currentPage=index;
      restore &&= app.findContinuousPageForMarker({paragraph_id:anchor.dataset.readerAnchor,offset:app.continuousMarkerOffset(anchor)})===index;
      el.remove();
    }
    container.remove();
    return {pages:app.pagination.pages.length, exact:text===expected, overflow,scroll,restore,sources:sources.size,details};
  });
  check(flatFlow.pages > 5 && flatFlow.exact && flatFlow.sources === 3, 'long list items and table cells span pages with every word and source anchor preserved');
  check(!flatFlow.overflow && !flatFlow.scroll, `flat list/table/keypoint pages neither clip nor create nested scroll areas (${JSON.stringify(flatFlow)})`);
  check(flatFlow.restore, 'saved positions restore across all flattened-list and table pages');

  const zhLabel = await keypointsLabel(page, KEYPOINTS_ZH_SLUG);
  check(zhLabel === '"要点"', `zh .reader-keypoints::before is ${zhLabel}`);

  // --- Kindle e-ink mode (own context: a second live session on one book makes saves 409) -------
  const KINDLE_UA = 'Mozilla/5.0 (X11; U; Linux armv7l like Android; en-us) AppleWebKit/531.2+ '
    + '(KHTML, like Gecko) Version/5.0 Safari/533.2+ Kindle/3.0+';
  const kp = await newPage({ userAgent: KINDLE_UA, viewport: { width: 758, height: 950 } });
  await kp.goto(`${BASE}/`, { waitUntil: 'load' });
  check(await kp.locator('html.kindle').count() === 1, 'Kindle UA gets the Kindle library');
  check(await kp.locator('script[type="module"]').count() === 0, 'Kindle library loads no module script');
  check(await kp.locator('.list li a').count() > 0, 'Kindle library lists books');
  // The library's text and controls are twice the shared Kindle size.
  const px = (sel, prop) => kp.locator(sel).first().evaluate((e, p) => parseFloat(getComputedStyle(e)[p]), prop);
  check(await px('body', 'fontSize') === 40, 'Kindle library body text is 2x (40px)');
  check(await px('.wordmark', 'fontSize') === 60, 'Kindle library wordmark is 2x (60px)');
  check(await px('h2.section', 'fontSize') === 40, 'Kindle library section heading is 2x (40px)');
  check(await px('.list .title', 'fontSize') === 42, 'Kindle library titles are 2x (42px)');
  check(await px('.list .author', 'fontSize') === 34, 'Kindle library authors are 2x (34px)');
  check(await px('.list a', 'minHeight') === 88, 'Kindle library rows are 2x tap targets (88px)');
  check(await px('.pager .btn', 'minHeight') === 88 && await px('.pager .btn', 'fontSize') === 36, 'Kindle library pager buttons are 2x');
  check(await kp.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'Kindle library does not overflow sideways');
  await kp.screenshot({ path: `${SHOTS}distill_kindle_library.png` });

  await kp.goto(`${BASE}/books/${SLUG}`, { waitUntil: 'load' });
  check(await kp.locator('html.kindle').count() === 1 && await kp.locator('.contents li a').count() > 0, 'Kindle contents are listed');
  check(await kp.locator('.contents li.part').count() > 0, 'Kindle contents have part headings');
  // The contents page follows the library's 2x size.
  check(await px('body', 'fontSize') === 40, 'Kindle contents body text is 2x (40px)');
  check(await px('.book-meta h1', 'fontSize') === 56, 'Kindle contents title is 2x (56px)');
  check(await px('.contents .title', 'fontSize') === 42 && await px('.contents li.part', 'fontSize') === 34, 'Kindle contents chapters and parts are 2x');
  check(await px('.book-meta .btn', 'minHeight') === 88 && await px('.book-meta .btn', 'fontSize') === 36, 'Kindle contents buttons are 2x');
  check(await px('.cover', 'width') === 260, 'Kindle contents cover is 2x (260px)');
  check(await kp.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'Kindle contents do not overflow sideways');
  await kp.screenshot({ path: `${SHOTS}distill_kindle_book.png` });

  // The first chapter of the book with both a table and an image, found from the Kindle HTML itself.
  let target = null;
  for (let ch = 0; ch < 60 && !target; ch++) {
    const html = await kp.evaluate(async (u) => { const r = await fetch(u); return r.ok ? r.text() : ''; }, `${BASE}/books/${SLUG}/read?ch=${ch}`);
    if (!html) break;
    if (html.includes('<table') && html.includes('<figure')) target = ch;
  }
  check(target !== null, `a Kindle chapter with a table and an image exists (ch=${target})`);

  if (target !== null) {
    await kp.goto(`${BASE}/books/${SLUG}/read?ch=${target}`, { waitUntil: 'load' });
    check(await kp.locator('html.kindle').count() === 1 && await kp.locator('script[src*="kindle.js"]').count() === 1
      && await kp.locator('script[type="module"]').count() === 0, 'Kindle reader loads kindle.js and no module script');
    await kp.waitForFunction(() => /\S/.test(document.getElementById('right')?.textContent || ''), null, { timeout: 5000 });
    const right = () => kp.locator('#right').innerText();
    const flowLeft = () => kp.evaluate(() => document.getElementById('flow').style.left);
    check(await kp.evaluate(() => document.documentElement.scrollHeight <= innerHeight + 1), 'Kindle reader does not scroll');
    // Kindle-book texture: open line spacing, and soft hyphens so justified lines do not gap.
    const leading = await kp.evaluate(() => { const s = getComputedStyle(document.getElementById('flow')); return parseFloat(s.lineHeight) / parseFloat(s.fontSize); });
    check(leading >= 1.69, `Kindle reader line spacing is open (${leading.toFixed(2)} >= 1.7)`);
    if (await kp.evaluate(() => document.documentElement.lang.startsWith('en'))) {
      check(await kp.evaluate(() => document.getElementById('flow').textContent.includes('­')), 'English Kindle text carries soft hyphens');
    }

    // Every table row and figure sits in one column (one page), on a fresh layout.
    const split = await kp.evaluate(() => {
      const flow = document.getElementById('flow').getBoundingClientRect();
      const step = document.getElementById('viewport').offsetWidth + 72;
      const bad = [];
      for (const el of document.querySelectorAll('#flow tr, #flow figure')) {
        const pagesTouched = new Set();
        for (const r of el.getClientRects()) {
          pagesTouched.add(Math.floor((r.left - flow.left + 2) / step));
          pagesTouched.add(Math.floor((r.right - flow.left - 2) / step));
        }
        if (pagesTouched.size > 1) bad.push(`${el.tagName} spans pages ${[...pagesTouched]}`);
      }
      return { bad, count: document.querySelectorAll('#flow tr, #flow figure').length };
    });
    check(split.count > 0 && split.bad.length === 0, `no tr or figure spans two columns (${split.count} checked; ${split.bad.join('; ')})`);
    const img = await kp.evaluate(() => [...document.querySelectorAll('#flow figure img')].map((i) => [i.complete, i.naturalWidth]));
    check(img.length > 0 && img.every(([done, w]) => done && w > 0), `Kindle figure images load (naturalWidth>0: ${JSON.stringify(img)})`);

    const before = [await right(), await flowLeft(), await kp.locator('#menu-pos').innerText()];
    await kp.mouse.click(700, 475);
    await kp.waitForTimeout(150);
    check((await flowLeft()) !== before[1] && (await kp.locator('#menu-pos').innerText()) !== before[2], `tap at x=700 turns the page (${before} -> ${await right()})`);
    await kp.mouse.click(379, 30);
    check(await kp.locator('#font-size-status').evaluate(e => getComputedStyle(e).fontSize) === '50px', 'Kindle size status uses 2.5x UI text');
    check(await kp.locator('#font-hei').evaluate(e => getComputedStyle(e).fontSize) === '45px', 'Kindle font-family buttons use 2.5x UI text');
    check(await kp.locator('#menu').evaluate(e => e.scrollWidth <= e.clientWidth + 1), 'Kindle font menu fits without horizontal overflow');
    await kp.click('#font-hei');
    check(await kp.locator('html.font-hei').count() === 1, 'enlarged font-family control changes the reading font');
    await kp.click('#close');
    await kp.screenshot({ path: `${SHOTS}distill_kindle_reader.png` });
    const table = await kp.evaluate(() => { const t = document.querySelector('#flow table'); return t ? t.getBoundingClientRect().left : null; });
    check(table !== null, 'Kindle reader renders the table');
  }
} catch (e) {
  fail(`unexpected error: ${e.stack || e}`);
} finally {
  await browser.close();
}

for (const p of problems) fail(p);
if (failures) { console.error(`${failures} failure(s)`); process.exit(1); }
console.log('Distill e2e passed');
