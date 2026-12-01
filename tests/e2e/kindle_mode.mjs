// Kindle e-ink mode: a Kindle user agent gets the paginated, tap-to-turn
// reader; a desktop browser keeps the SPA.
//
//   BASE_URL=http://localhost:5001 node kindle_mode.mjs
//
// Screenshots land in ./screenshots/kindle_*.png.

import { chromium, webkit } from "playwright";
import { mkdir, readFile } from "node:fs/promises";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const shots = join(here, "screenshots");
await mkdir(shots, { recursive: true });

const base = (process.env.BASE_URL || "http://localhost:5001").replace(/\/$/, "");
const SLUG = process.env.KINDLE_SLUG || "pride-and-prejudice";
const KINDLE_UA =
  "Mozilla/5.0 (X11; U; Linux armv7l like Android; en-us) AppleWebKit/531.2+ " +
  "(KHTML, like Gecko) Version/5.0 Safari/533.2+ Kindle/3.0+";

const failures = [];
const check = (ok, label) => {
  console.log(`${ok ? "PASS" : "FAIL"} ${label}`);
  if (!ok) failures.push(label);
};

const browser = await chromium.launch({ headless: !process.env.HEADED });

// Offline behavioral contract: both reported browser profiles run identical
// reading scenarios against the actual shared JS/CSS. No account/database or
// Kindle installation is touched. Optional HEAD comparison guards refactors.
async function checkReaderAdapters(engine, engineName) {
  const root = join(here, '../..');
  const current = await readFile(join(root, 'shared/static/js/kindle.js'), 'utf8');
  const css = await readFile(join(root, 'shared/static/css/kindle.css'), 'utf8') +
    await readFile(join(root, 'distill/static/css/distill_kindle.css'), 'utf8');
  const template = await readFile(join(root, 'shared/templates/shared/kindle/reader_base.html'), 'utf8');
  const loading = template.match(/{% block head_start %}([\s\S]*?){% endblock %}/)[1];
  const versions = process.env.KINDLE_ADAPTER_COMPARE_HEAD
    ? [['HEAD', execFileSync('git', ['show', 'HEAD:shared/static/js/kindle.js'], {cwd:root, encoding:'utf8'})], ['working', current]]
    : [['working', current]];
  const profiles = [
    {name:'mesquite', viewport:{width:1072,height:1268}, screen:{width:1072,height:1448}},
    {name:'chromium', viewport:{width:1264,height:1680}, screen:{width:1264,height:1680}},
  ];
  for (const profile of profiles) {
    let reference;
    for (const [version, source] of versions) {
      const label = `${engineName}/${profile.name}/${version}`;
      const context = await engine.newContext({userAgent:KINDLE_UA, viewport:profile.viewport,
        screen:profile.screen, hasTouch:false});
      await context.addInitScript(({height, screen}) => {
        Object.defineProperty(window.screen, 'width', {configurable:true, value:screen.width});
        Object.defineProperty(window.screen, 'height', {configurable:true, value:screen.height});
        Object.defineProperty(window, 'outerHeight', {configurable:true, writable:true, value:height});
        window.__readerReveals = 0;
        new MutationObserver(records => {
          for (const record of records) {
            if (record.target === document.documentElement && /reader-loading/.test(record.oldValue || '')
                && !/reader-loading/.test(document.documentElement.className)) {
              window.__readerReveals++;
              window.__readerRevealFont=getComputedStyle(document.getElementById('flow')).fontSize;
            }
          }
        }).observe(document, {subtree:true, attributes:true, attributeOldValue:true, attributeFilter:['class']});
      }, {height:profile.viewport.height, screen:profile.screen});
      let releaseImage, imageRequested;
      const imageGate = new Promise(resolve => {releaseImage=resolve;});
      const requested = new Promise(resolve => {imageRequested=resolve;});
      await context.route('https://kindle.test/**', async route => {
        const request = route.request(), url = new URL(request.url());
        if (url.pathname.endsWith('/kindle.js')) return route.fulfill({contentType:'text/javascript',body:source});
        if (url.pathname.endsWith('/kindle.css')) return route.fulfill({contentType:'text/css',body:css});
        if (url.pathname.endsWith('/figure.svg')) {
          imageRequested(); await imageGate;
          return route.fulfill({contentType:'image/svg+xml',body:'<svg xmlns="http://www.w3.org/2000/svg" width="640" height="240"><rect width="640" height="240" fill="black"/></svg>'});
        }
        if (url.pathname === '/favicon.ico') return route.fulfill({status:204});
        if (url.pathname === '/library') return route.fulfill({contentType:'text/html; charset=utf-8',body:
          '<html><body style="height:3000px">Library<script src="/kindle.js"></script></body></html>'});
        const cookies = Object.fromEntries((await context.cookies(url.toString())).map(c => [c.name,c.value]));
        const size = Number(cookies.kfs || 6), font = cookies.kff || 'song';
        const start = (cookies.kpos_901 || '1.0').split('.')[1];
        const paragraphs = Array.from({length:44}, (_, i) => `<p data-i="${i+2}">Paragraph ${i+2}. ${'The reader keeps every paragraph and turns pages while keeping a stable place. '.repeat(2)}</p>`).join('');
        return route.fulfill({contentType:'text/html; charset=utf-8',body:`<!doctype html><html class="kindle reading fs-${size} font-${font}"><head>${loading}<link rel="stylesheet" href="/kindle.css"></head>
          <body class="reader" data-font-size-max="10" data-font-size-default="6" data-book="901" data-slug="contract" data-ch="1" data-text="summary" data-start="${start}" data-before="0" data-chars="16000" data-total="16000" data-cookie-path="/">
          <div id="head" class="runhead">Shared reader contract</div><div id="viewport"><div id="flow" class="flow"><h1 class="chapter-title">One reader</h1>
          <p data-i="0">${'Reading should retain the same text and place on both browsers. '.repeat(4)}</p>
          <figure data-i="1"><img src="/figure.svg"><figcaption>Complete illustration and caption.</figcaption></figure>${paragraphs}
          <div id="chapter-end" class="chapter-end"><p class="end-mark">The End</p></div></div></div>
          <div id="foot" class="runfoot"><span id="left"></span><span id="right"></span></div>
          <div id="menu" class="menu hidden"><div class="menu-top"><a class="btn" href="/library">Library</a><span id="close" class="btn">Close</span></div><div class="menu-bottom">
          <div class="row"><span id="smaller" class="btn">A−</span><span id="bigger" class="btn">A+</span><span id="font-size-status"></span></div>
          <div class="row">${['system','song','hei'].map(f => `<span id="font-${f}" data-reading-font="${f}" class="btn${font===f?' on':''}">${f}</span>`).join('')}</div><p id="menu-pos"></p></div></div>
          <script src="/kindle.js"></script></body></html>`});
      });
      const pg = await context.newPage(), errors = [], snapshots = {};
      pg.on('pageerror', e => errors.push(e.message));
      const ready = () => pg.waitForFunction(() => !/reader-loading/.test(document.documentElement.className));
      const inspect = () => pg.evaluate(() => {
        const ids = ['viewport','flow','head','foot'];
        return {classes:document.documentElement.className, body:document.body.style.cssText,
          boxes:ids.map(id => {const e=document.getElementById(id),r=e.getBoundingClientRect();return [id,r.x,r.y,r.width,r.height,e.style.cssText];}),
          position:document.getElementById('menu-pos').textContent,
          font:getComputedStyle(document.getElementById('flow')).fontSize,
          shell:document.getElementById('reader-shell')?.style.cssText || null};
      });
      const at = async () => (await context.cookies()).find(c => c.name==='kpos_901').value.split('.')[1];
      const visible = index => pg.evaluate(index => {
        const e=document.querySelector(`#flow [data-i="${index}"]`),v=document.getElementById('viewport').getBoundingClientRect();
        return [...e.getClientRects()].some(r => r.right>v.left && r.left<v.right && r.bottom>v.top && r.top<v.bottom);
      }, index);
      await pg.goto('https://kindle.test/books/contract/read', {waitUntil:'domcontentloaded'});
      await requested;
      check(await pg.locator('body').evaluate(e => getComputedStyle(e).visibility === 'hidden'), `${label}: content waits for image readiness`);
      releaseImage(); await ready();
      snapshots.initial = await inspect();
      check((await pg.locator('html.native-pw3').count() > 0) === (profile.name==='mesquite'), `${label}: correct adapter selected`);
      check(await pg.evaluate(() => window.__readerReveals) === 1, `${label}: exactly one settled reveal`);
      check(await pg.evaluate(() => window.__readerRevealFont)==='36px', `${label}: first reveal uses the configured font size`);
      check(await pg.locator('#flow img').evaluate(e => e.complete && e.naturalWidth>0 && e.parentElement.offsetHeight<=document.getElementById('viewport').clientHeight), `${label}: complete image/caption fits page`);
      check(await pg.evaluate(() => {
        const source=document.querySelector('#flow img');
        const painted=document.querySelector('#kindle-illustrations img') || source;
        const a=source.getBoundingClientRect(), b=painted.getBoundingClientRect();
        return getComputedStyle(painted).visibility==='visible' && getComputedStyle(painted).display!=='none'
          && Math.abs(a.left-b.left)<1 && Math.abs(a.top-b.top)<1
          && Math.abs(a.width-b.width)<1 && Math.abs(a.height-b.height)<1;
      }), `${label}: illustration paints at its reserved footprint`);
      await pg.screenshot({path:join(shots, `kindle_adapter_${engineName}_${profile.name}_${version}_initial.png`)});
      await pg.keyboard.press('ArrowRight');
      check(await pg.locator('#flow').evaluate(e => parseFloat(e.style.left)<0), `${label}: forward page turn`);
      await pg.keyboard.press('ArrowLeft');
      check(await pg.locator('#flow').evaluate(e => parseFloat(e.style.left)===0), `${label}: backward page turn`);
      await pg.keyboard.press('ArrowRight'); const anchor = await at();
      await pg.mouse.click(profile.viewport.width/2, 30);
      await pg.locator('#bigger').click(); await pg.locator('#font-hei').click(); await pg.locator('#close').click();
      const retained = await visible(anchor);
      check(retained, `${label}: font controls retain the current paragraph`);
      snapshots.settings = await inspect();
      const saved = await at();
      await pg.reload(); await ready();
      check(await pg.locator('html.fs-7.font-hei').count()===1 && await visible(saved), `${label}: font and saved place survive reload`);
      snapshots.reload = await inspect();
      await pg.setViewportSize({width:profile.viewport.width,height:profile.viewport.height-120});
      await pg.waitForTimeout(300);
      check(await visible(saved), `${label}: resize preserves reading position`);
      await pg.setViewportSize(profile.viewport); await pg.waitForTimeout(300);
      snapshots.resize = await inspect();
      // The same native-window transitions exercise both adapters: Mesquite
      // must reclaim its measured chrome height, Chromium leaves DOM sizing alone.
      await pg.evaluate(height => {window.outerHeight=height;}, profile.screen.height);
      await pg.waitForTimeout(1200);
      check(await pg.locator('body').evaluate(e => e.clientHeight) ===
        (profile.name==='mesquite' ? 1476 : profile.viewport.height), `${label}: fullscreen geometry retained`);
      snapshots.fullscreen = await inspect();
      const exit = profile.name==='mesquite' ? pg.waitForEvent('domcontentloaded') : pg.waitForTimeout(1200);
      await pg.evaluate(height => {window.outerHeight=height;}, profile.viewport.height-36);
      await exit; await ready();
      check(await pg.locator('body').evaluate(e => e.clientHeight) ===
        (profile.name==='mesquite' ? 1260 : profile.viewport.height), `${label}: fullscreen exit geometry retained`);
      snapshots.exit = await inspect();
      await pg.goto('https://kindle.test/books/contract/read#end'); await pg.reload(); await ready();
      check(await pg.locator('#left').innerText()==='End of chapter', `${label}: end anchor applies before reveal`);
      snapshots.end = await inspect();
      await pg.screenshot({path:join(shots, `kindle_adapter_${engineName}_${profile.name}_${version}.png`)});
      await pg.goto('https://kindle.test/library');
      check(await pg.locator('html.js').count()===0, `${label}: leaving reader does not lock the library`);
      check(errors.length===0, `${label}: no script errors (${errors.join(' | ')})`);
      if (version==='HEAD') reference=snapshots;
      else if (reference) check(JSON.stringify(snapshots)===JSON.stringify(reference), `${label}: layout/paging snapshots match HEAD exactly`);
      await context.close();
    }
  }
}
if (process.env.KINDLE_ADAPTERS_ONLY) {
  await checkReaderAdapters(browser, 'chromium');
  const wk = await webkit.launch({headless:true});
  await checkReaderAdapters(wk, 'webkit');
  await wk.close(); await browser.close();
  console.log(failures.length ? `${failures.length} FAILED` : 'all adapter contracts passed');
  process.exit(failures.length ? 1 : 0);
}

// Standalone Distill image/startup regression:
// BASE_URL=http://localhost:5003 KINDLE_SLUG=atomic-habits KINDLE_IMAGES_ONLY=1 node kindle_mode.mjs
// Deliberately hold image responses so a cached-image-only test cannot pass.
async function checkIllustrations(engine, name) {
  for (const shape of [{width:640,height:1200}, {width:1200,height:300}]) {
    const context = await engine.newContext({
      userAgent: KINDLE_UA, viewport: {width:1072,height:1268},
      screen: {width:1072,height:1448}, hasTouch:false,
    });
    const pg = await context.newPage();
    const problems = [];
    pg.on('pageerror', error => problems.push(error.message));
    await pg.addInitScript(() => {
      window.__readerReveals = 0;
      new MutationObserver(records => {
        for (const record of records) {
          if (record.target === document.documentElement && record.attributeName === 'class'
              && /reader-loading/.test(record.oldValue || '')
              && !/reader-loading/.test(document.documentElement.className)) window.__readerReveals++;
        }
      }).observe(document, {subtree:true, attributes:true, attributeOldValue:true, attributeFilter:['class']});
    });
    let release;
    const gate = new Promise(resolve => { release = resolve; });
    let requested;
    const imageRequested = new Promise(resolve => { requested = resolve; });
    await pg.route('**/books/*/images/*', async route => {
      requested();
      await gate;
      await route.fulfill({contentType:'image/svg+xml', body:
        `<svg xmlns="http://www.w3.org/2000/svg" width="${shape.width}" height="${shape.height}"><rect width="100%" height="50%" fill="black"/><rect y="50%" width="100%" height="50%" fill="#999"/></svg>`});
    });
    await pg.goto(`${base}/books/${SLUG}/read?ch=2#fwd`, {waitUntil:'domcontentloaded'});
    await imageRequested;
    check(await pg.locator('body').evaluate(el => getComputedStyle(el).visibility === 'hidden'), `${name}: delayed image keeps initial layouts hidden`);
    check(await pg.locator('#left').innerText() === '', `${name}: no text-only page published before image dimensions`);
    release();
    await pg.waitForFunction(() => !/reader-loading/.test(document.documentElement.className));
    const inspect = () => pg.evaluate(() => {
      const flow = document.getElementById('flow');
      const vp = document.getElementById('viewport');
      const image = flow.querySelector('figure img');
      const figure = image.closest('figure');
      const rects = [...image.getClientRects()];
      return {
        complete:image.complete && image.naturalWidth > 0,
        width:image.width, height:image.height, ratio:image.width / image.height,
        naturalRatio:image.naturalWidth / image.naturalHeight,
        figureHeight:figure.offsetHeight, viewportHeight:vp.clientHeight,
        rectCount:rects.length, imageTop:image.getBoundingClientRect().top,
        figureTop:figure.getBoundingClientRect().top,
        display:getComputedStyle(image).display,
        reveals:window.__readerReveals,
        footer:document.getElementById('menu-pos').textContent,
        geometry:flow.style.cssText,
      };
    });
    const first = await inspect();
    check(first.complete && first.width > 0 && first.height > 0, `${name}: image loaded before reveal`);
    check(Math.abs(first.ratio - first.naturalRatio) < 0.02, `${name}: image retains aspect ratio`);
    check(first.figureHeight <= first.viewportHeight && first.rectCount === 1, `${name}: whole image and caption fit one column`);
    check(first.display === 'block' && Math.abs(first.imageTop - first.figureTop) < 1, `${name}: no blank inline image baseline area`);
    await pg.evaluate(() => window.dispatchEvent(new Event('resize')));
    await pg.waitForTimeout(600);
    const settled = await inspect();
    check(settled.reveals === 1 && settled.geometry === first.geometry && settled.footer === first.footer,
      `${name}: one reveal and no redundant resize repagination`);
    if (await pg.locator('html.native-pw3').count()) {
      const index = await pg.locator('#flow figure').first().getAttribute('data-i');
      await pg.goto(`${base}/books/${SLUG}/read?ch=2#p=${index}`);
      await pg.reload();
      await pg.waitForFunction(() => !/reader-loading/.test(document.documentElement.className));
      const projected = await pg.evaluate(() => {
        const source = document.querySelector('#flow figure img');
        const copy = document.querySelector('#kindle-illustrations img');
        const a = source.getBoundingClientRect(), b = copy.getBoundingClientRect();
        return getComputedStyle(source).visibility === 'hidden' && getComputedStyle(copy).display === 'block'
          && !copy.closest('#flow') && !copy.hasAttribute('data-i')
          && Math.abs(a.left-b.left)<1 && Math.abs(a.top-b.top)<1
          && Math.abs(a.width-b.width)<1 && Math.abs(a.height-b.height)<1;
      });
      check(projected, `${name}: native image paints outside columns at the reserved footprint`);
    }
    await pg.screenshot({path:join(shots, `kindle_${name}_image_${shape.width}.png`)});
    await pg.mouse.click(500, 20);
    await pg.locator('#bigger').click();
    const resized = await inspect();
    check(resized.figureHeight <= resized.viewportHeight && Math.abs(resized.ratio - resized.naturalRatio) < 0.02,
      `${name}: font changes preserve complete illustration`);
    await pg.locator('#close').click();
    // Keep the measured native PW3 shell sequence and fullscreen behavior.
    if (await pg.locator('html.native-pw3').count()) {
      await pg.evaluate(() => Object.defineProperty(window, 'outerHeight', {configurable:true, value:1448}));
      await pg.waitForTimeout(1200);
      check(await pg.locator('body').evaluate(el => el.clientHeight) === 1476,
        `${name}: native fullscreen height retained`);
      const reloaded = pg.waitForEvent('domcontentloaded');
      await pg.evaluate(() => Object.defineProperty(window, 'outerHeight', {configurable:true, value:1232}));
      await reloaded;
      await pg.waitForFunction(() => !/reader-loading/.test(document.documentElement.className));
      check(await pg.locator('body').evaluate(el => el.clientHeight) === 1260,
        `${name}: native fullscreen exit reload retained`);
    }
    // Anchor navigation is applied before revealing, including the final page.
    await pg.goto(`${base}/books/${SLUG}/read?ch=2#end`);
    await pg.reload();
    await pg.waitForFunction(() => !/reader-loading/.test(document.documentElement.className));
    check((await pg.locator('#left').innerText()) === 'End of chapter', `${name}: startup end anchor preserved`);
    check(problems.length === 0, `${name}: no image/startup script errors (${problems.join(' | ')})`);
    await context.close();
  }
  for (const failure of ['error', 'stalled']) {
    const context = await engine.newContext({userAgent:KINDLE_UA, viewport:{width:758,height:950}});
    const pg = await context.newPage();
    // Exercise the real timeout branch promptly, while retaining head recovery.
    await pg.addInitScript(() => {
      const timeout = window.setTimeout;
      window.setTimeout = function(callback, ms) { return timeout(callback, ms === 10000 ? 150 : ms); };
    });
    let release;
    const gate = new Promise(resolve => {release=resolve;});
    await pg.route('**/books/*/images/*', async route => {
      if (failure === 'error') return route.abort();
      await gate;
      await route.fulfill({contentType:'image/svg+xml', body:'<svg xmlns="http://www.w3.org/2000/svg" width="600" height="1200"><rect width="600" height="1200"/></svg>'});
    });
    await pg.goto(`${base}/books/${SLUG}/read?ch=2`, {waitUntil:'domcontentloaded'});
    await pg.waitForFunction(() => !/reader-loading/.test(document.documentElement.className));
    const before = await pg.locator('#flow').getAttribute('style');
    release();
    await pg.waitForLoadState('load');
    await pg.waitForTimeout(300);
    check(await pg.locator('#flow figure img').evaluate(el => getComputedStyle(el).display === 'none')
      && await pg.locator('#flow figcaption').count() > 0
      && await pg.locator('#flow').getAttribute('style') === before,
      `${name}: ${failure} image retains caption and cannot reflow after reveal`);
    await context.close();
  }
  const nojs = await engine.newContext({userAgent:KINDLE_UA, javaScriptEnabled:false});
  const pg = await nojs.newPage();
  await pg.goto(`${base}/books/${SLUG}/read?ch=2`);
  check(await pg.locator('body').isVisible(), `${name}: no-JavaScript chapter stays visible`);
  await nojs.close();
}
if (process.env.KINDLE_IMAGES_ONLY) {
  await checkIllustrations(browser, 'chromium');
  const wk = await webkit.launch({headless:true});
  await checkIllustrations(wk, 'webkit');
  await wk.close();
  await browser.close();
  process.exit(failures.length ? 1 : 0);
}
// Paperwhite's browser viewport is roughly 758x1024 CSS px under its toolbar.
const ctx = await browser.newContext({ userAgent: KINDLE_UA, viewport: { width: 758, height: 950 } });
const page = await ctx.newPage();
const errors = [];
page.on("pageerror", (e) => errors.push(e.message));
page.on("console", (m) => m.type() === "error" && errors.push(m.text()));

// Library
await page.goto(`${base}/`);
check(await page.locator("html.kindle").count() === 1, "home is the Kindle library");
check(await page.locator('script[src*="app.min.js"], script[src*="/app.js"]').count() === 0, "SPA bundle not loaded");
check(await page.locator(".list li a").count() > 0, "library lists books");
check(await page.locator("body").evaluate((e) => getComputedStyle(e).fontSize) === "40px", "library text is 2x (40px), as in Distill");
await page.screenshot({ path: join(shots, "kindle_library.png") });

// Book page
await page.goto(`${base}/books/${SLUG}`);
check(await page.locator("h1").count() === 1, "book page has a title");
check(await page.locator(".contents li").count() > 0, "book page lists chapters");
{
  // The contents page follows the library's 2x size, as in Distill.
  const px = (sel, prop) => page.locator(sel).first().evaluate((e, p) => parseFloat(getComputedStyle(e)[p]), prop);
  check(await px("body", "fontSize") === 40, "book page text is 2x (40px)");
  check(await px(".book-meta h1", "fontSize") === 56, "book page title is 2x (56px)");
  check(await px(".contents .title", "fontSize") === 42, "book page chapters are 2x (42px)");
  check(await px(".book-meta .btn", "minHeight") === 88 && await px(".book-meta .btn", "fontSize") === 36, "book page buttons are 2x");
  check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "book page does not overflow sideways");
}
await page.screenshot({ path: join(shots, "kindle_book.png") });

// Reader
await ctx.clearCookies();
await page.goto(`${base}/books/${SLUG}/read?ch=1&text=plain`);
const vp = page.viewportSize();
const noScroll = await page.evaluate(() => document.documentElement.scrollHeight <= window.innerHeight + 1);
check(noScroll, "reader page does not scroll");
// Kindle-book texture (shared with Distill): open line spacing, soft hyphens for justified lines.
const leading = await page.evaluate(() => { const s = getComputedStyle(document.getElementById("flow")); return parseFloat(s.lineHeight) / parseFloat(s.fontSize); });
check(leading >= 1.69, `reader line spacing is open (${leading.toFixed(2)} >= 1.7)`);
check(await page.evaluate(() => document.getElementById("flow").textContent.includes("­")), "reader text carries soft hyphens");
const footer = async () => (await page.locator("#foot").innerText()).trim();
const flowLeft = () => page.evaluate(() => document.getElementById("flow").style.left);
const cancelsDrag = async (selector) => page.locator(selector).evaluate((el) =>
  !el.dispatchEvent(new Event("touchmove", { bubbles: true, cancelable: true })));
check(await cancelsDrag("#viewport"), "touch drag cannot pan the document on initial load");
check(await cancelsDrag("body"), "touch drag in the reader gutter cannot pan the document");
check(/%/.test(await footer()), "footer shows progress");
await page.screenshot({ path: join(shots, "kindle_reader_p1.png") });

const left0 = await flowLeft();
await page.mouse.click(vp.width * 0.8, vp.height / 2);
const left1 = await flowLeft();
check(left0 !== left1, `tap right turns the page (${left0} -> ${left1})`);
await page.screenshot({ path: join(shots, "kindle_reader_p2.png") });
await page.mouse.click(vp.width * 0.1, vp.height / 2);
check((await flowLeft()) === left0, "tap left goes back");

// No line is cut at the page's bottom edge: every visible line box is inside the viewport.
const cut = await page.evaluate(() => {
  const v = document.getElementById("viewport").getBoundingClientRect();
  let bad = 0;
  for (const p of document.querySelectorAll("#flow p")) {
    for (const r of p.getClientRects()) {
      if (r.right <= v.left || r.left >= v.right) continue; // other pages
      if (r.bottom > v.bottom + 1 || r.top < v.top - 1) bad++;
    }
  }
  return bad;
});
check(cut === 0, `no text cut at page edges (${cut})`);

// Menu
await page.mouse.click(vp.width / 2, 20);
check(await page.locator("#menu:not(.hidden)").count() === 1, "top tap opens the menu");
check(await cancelsDrag(".menu-bottom"), "font banner cancels document panning while open");
await page.screenshot({ path: join(shots, "kindle_menu.png") });
const pagesBefore = await page.locator("#menu-pos").innerText();
await page.click("#bigger");
const pagesAfter = await page.locator("#menu-pos").innerText();
check(pagesBefore !== pagesAfter, `A+ re-paginates (${pagesBefore} -> ${pagesAfter})`);
check(await cancelsDrag(".menu-bottom"), "font adjustment keeps touch-drag protection");
check((await ctx.cookies()).some((c) => c.name === "kfs" && c.value === "7"), "font size remembered");
await page.click("#close");
check(await page.locator("#menu.hidden").count() === 1, "close hides the menu");
check(await cancelsDrag("#viewport"), "closing the font banners keeps touch-drag protection");

// Some legacy Kindle WebKit builds report window dimensions that include
// chrome/content overflow. The reading rectangle must still fit the CSS viewport.
await page.evaluate(() => {
  window.__kindleWindowDimensions = {
    innerWidth: Object.getOwnPropertyDescriptor(window, "innerWidth"),
    innerHeight: Object.getOwnPropertyDescriptor(window, "innerHeight"),
  };
  Object.defineProperty(window, "innerWidth", { configurable: true, value: 9000 });
  Object.defineProperty(window, "innerHeight", { configurable: true, value: 4000 });
  window.dispatchEvent(new Event("resize"));
});
await page.waitForTimeout(300);
const fitsViewport = await page.evaluate(({ width, height }) => {
  const reading = document.getElementById("viewport").getBoundingClientRect();
  const footer = document.getElementById("foot").getBoundingClientRect();
  return reading.width > 0 && reading.height > 0 && reading.left >= 0 && reading.right <= width
    && reading.top >= 0 && reading.bottom <= footer.top + 1 && footer.bottom <= height + 1;
}, vp);
check(fitsViewport, "reader and footer fit even when window dimensions are misleading");
await page.evaluate(() => {
  Object.defineProperties(window, window.__kindleWindowDimensions);
  delete window.__kindleWindowDimensions;
  window.dispatchEvent(new Event("resize"));
});
await page.waitForTimeout(300);

// Paging past the last page opens the next chapter.
for (let i = 0; i < 200 && page.url().includes("ch=1&"); i++) {
  await page.mouse.click(vp.width * 0.8, vp.height / 2);
  await page.waitForTimeout(20);
}
await page.waitForLoadState("load");
check(/ch=2/.test(page.url()), `last page turns to chapter 2 (${page.url()})`);
check((await ctx.cookies()).some((c) => c.name === "kpos_" + "" || c.name.startsWith("kpos_")), "position saved");

// Back from chapter 2's first page lands on chapter 1's last page.
await page.mouse.click(vp.width * 0.1, vp.height / 2);
await page.waitForLoadState("load");
await page.waitForTimeout(100);
const atEnd = await page.locator("#left").innerText();
check(/ch=1/.test(page.url()) && /End of chapter/.test(atEnd), `back from chapter 2 opens end of chapter 1 (${atEnd})`);
await page.screenshot({ path: join(shots, "kindle_reader_end.png") });

// Switching to the original keeps the paragraph.
await page.mouse.click(vp.width / 2, 20);
const posCookie = async () => (await ctx.cookies()).find((c) => c.name.startsWith("kpos_"))?.value;
const plainPara = Number((await posCookie()).split(".")[1]);
await Promise.all([page.waitForNavigation(), page.click("a.keep:not(.on)")]);
await page.waitForTimeout(100);
check(/text=original/.test(page.url()), "switched to original");
const shown = await page.evaluate((i) => {
  const v = document.getElementById("viewport").getBoundingClientRect();
  const p = document.querySelector(`#flow p[data-i="${i}"]`);
  return !!p && [...p.getClientRects()].some((r) => r.left >= v.left - 1 && r.left < v.right);
}, plainPara);
check(shown, `original opens on the same paragraph (${plainPara})`);
await page.screenshot({ path: join(shots, "kindle_reader_original.png") });

// Signed in (local dev runs auth "off", which counts as signed in): a page
// turn is saved to the account, the web reader's API sees it, and reopening
// the book resumes there.
await page.goto(`${base}/books/${SLUG}/read?ch=3&text=plain`);
if (await page.locator("body[data-sync]").count()) {
  const bookId = await page.locator("body").getAttribute("data-book");
  const saved = page.waitForResponse((r) => r.url().includes("/api/kindle/progress") && r.request().method() === "POST");
  await page.mouse.click(vp.width * 0.8, vp.height / 2);
  const resp = await saved;
  check(resp.status() === 200, `page turn saved to account (HTTP ${resp.status()})`);
  const para = Number((await posCookie()).split(".")[1]);
  const projection = await page.evaluate(async (id) => (await (await fetch(`${location.pathname.split("/books/")[0]}/api/progress/v2/books/${id}`)).json()).projection, bookId);
  const plain = projection.modes.find((m) => m.mode === "plain");
  check(projection.book.last_mode === "plain" && plain.current_marker.paragraph_id.endsWith(`.${para}`),
    `web reader API has the Kindle position (${plain && plain.current_marker.paragraph_id}, paragraph ${para})`);
  await page.goto(`${base}/books/${SLUG}/read`);
  check((await page.locator("body").getAttribute("data-ch")) === "3", "reopening the book resumes at the synced chapter");
} else {
  console.log("SKIP sync checks (signed out)");
}

check(errors.length === 0, `no page errors (${errors.join(" | ")})`);

// Emulate the PW3's *reported* metrics (its visible area is smaller). Real
// native drag behavior needs the physical device; this guards profile selection.
const nativeContext = await browser.newContext({
  userAgent: KINDLE_UA, viewport: { width: 1072, height: 1268 },
  screen: { width: 1072, height: 1448 }, hasTouch: false,
});
const nativePage = await nativeContext.newPage();
await nativePage.goto(`${base}/books/${SLUG}/read?ch=1&text=plain`);
check(await nativePage.locator("html.native-pw3").count() === 1, "legacy PW3 selects native viewport workaround");
const nativeGeometry = await nativePage.evaluate(() => ({
  width: document.body.clientWidth, height: document.body.clientHeight,
  shell: document.getElementById("reader-shell").offsetHeight,
  overflow: getComputedStyle(document.getElementById("reader-shell")).overflow,
}));
check(nativeGeometry.width > 1072 && nativeGeometry.height === 1260
  && nativeGeometry.shell === 1279 && nativeGeometry.overflow === "scroll", "PW3 uses its measured nested viewport");
// Native auto-fit can widen the CSS document during a font relayout.
await nativePage.evaluate(() => {
  Object.defineProperty(document.documentElement, "clientWidth", { configurable: true, get: () => 1114 });
  window.dispatchEvent(new Event("resize"));
});
await nativePage.waitForTimeout(300);
check(await nativePage.locator("html.native-pw3").count() === 1, "native auto-fit width retains PW3 profile after relayout");
await nativePage.evaluate(() => { Object.defineProperty(window, "outerHeight", { configurable: true, value: 1448 }); });
await nativePage.waitForTimeout(1200);
check(await nativePage.locator("body").evaluate((el) => el.clientHeight) === 1476, "native fullscreen uses reclaimed chrome height");
const nativeExitLoad = nativePage.waitForEvent("domcontentloaded");
await nativePage.evaluate(() => { Object.defineProperty(window, "outerHeight", { configurable: true, value: 1232 }); window.dispatchEvent(new Event("resize")); });
await nativePage.waitForTimeout(300);
await nativeExitLoad;
await nativePage.waitForTimeout(300);
check(await nativePage.locator("body").evaluate((el) => el.clientHeight) === 1260, "native fullscreen exit restores normal height");
await nativeContext.close();

// Larger chrome must remain usable when settings exceed a short viewport.
const enlargedContext = await browser.newContext({ userAgent: KINDLE_UA, viewport: {width:640,height:400} });
const enlargedPage = await enlargedContext.newPage();
await enlargedPage.goto(`${base}/books/${SLUG}/read?ch=1&text=plain`);
await enlargedPage.mouse.click(320, 30);
check(await enlargedPage.locator('#head').evaluate(e => getComputedStyle(e).fontSize) === '35px', 'reader title uses 2.5x UI text');
check(await enlargedPage.locator('#close').evaluate(e => getComputedStyle(e).fontSize) === '45px', 'reader navigation uses 2.5x UI text');
check(await enlargedPage.locator('#menu').evaluate(e => e.scrollWidth <= e.clientWidth + 1), 'enlarged settings wrap without horizontal clipping');
await enlargedPage.locator('#menu').hover({position:{x:600,y:250}});
await enlargedPage.mouse.wheel(0, 500);
await enlargedPage.waitForTimeout(200);
check(await enlargedPage.locator('#menu').evaluate(e => e.scrollTop > 0), 'overflowing settings scroll within their own panel');
check(await enlargedPage.evaluate(() => window.pageYOffset === 0), 'settings scrolling does not pan the document');
await enlargedPage.click('#bigger');
check(await enlargedPage.locator('html.fs-7').count() === 1, 'font control remains reachable in short settings panel');
await enlargedPage.click('#close');
check(await enlargedPage.locator('#menu.hidden').count() === 1, 'close remains reachable after scrolling settings');
await enlargedContext.close();

// Desktop is unaffected.
const desk = await browser.newPage();
await desk.goto(`${base}/`);
check(await desk.locator("html.kindle").count() === 0, "desktop browser keeps the normal site");

// Text size is shared with Distill: saved at path / (both apps on one host), and an
// older per-app cookie is moved there. Served under /plainly/ as on the live site.
{
  const host = new URL(base).hostname;
  const sharedContext = await browser.newContext({ userAgent: KINDLE_UA, viewport: { width: 758, height: 950 },
    extraHTTPHeaders: { 'X-Forwarded-Prefix': '/plainly' } });
  // Strip the prefix as the proxy does, keeping the cookies the browser chose for /plainly/.
  await sharedContext.route(/\/plainly\//, async (route) => {
    const request = route.request();
    route.fulfill({ response: await route.fetch({ url: request.url().replace('/plainly/', '/'), headers: await request.allHeaders() }) });
  });
  await sharedContext.addCookies([{ name: 'kfs', value: '3', domain: host, path: '/plainly/' }]);
  const sp = await sharedContext.newPage();
  const sizeCookies = async () => (await sharedContext.cookies()).filter((c) => c.name === 'kfs').map((c) => `${c.path}=${c.value}`).sort().join(' ');
  await sp.goto(`${base}/plainly/books/${SLUG}/read?ch=1&text=plain`);
  check(await sp.locator('html.fs-3').count() === 1, 'saved per-app size still applies');
  check(await sizeCookies() === '/=3', `per-app size moves to the shared path (${await sizeCookies()})`);
  await sp.mouse.click(379, 20);
  await sp.click('#bigger');
  check(await sizeCookies() === '/=4', `A+ saves the size at the shared path (${await sizeCookies()})`);
  await sharedContext.close();
}

await browser.close();
console.log(failures.length ? `\n${failures.length} FAILED` : "\nall checks passed");
process.exit(failures.length ? 1 : 0);
