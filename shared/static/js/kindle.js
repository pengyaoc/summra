/* Kindle e-ink reader (shared/kindle/reader_base.html).
 *
 * Turns the server-rendered chapter into pages with CSS columns: the flow is
 * one viewport tall, each column one page wide, and turning a page moves the
 * flow left by a page. Tap the left third to go back, the rest to go forward,
 * the top band for the menu, as on a Kindle. No animation: every repaint
 * ghosts on e-ink.
 *
 * ES5 only (the older Kindle browser is WebKit 531 / Safari 4): no let/const,
 * arrow functions, the class-list API or Function.prototype.bind.
 */
(function KindleReaderController() {
  var doc = document.documentElement;
  var body = document.body;
  var viewport = document.getElementById('viewport');
  var flow = document.getElementById('flow');
  var head = document.getElementById('head');
  var foot = document.getElementById('foot');
  var menu = document.getElementById('menu');
  var end = document.getElementById('chapter-end');
  if (!viewport || !flow) return;

  var GAP = 72;       // space between columns: the side margins of a page
  var WPM = 230;      // reading speed for "min left in chapter"
  var CHARS_PER_WORD = 6;

  function data(name) { return body.getAttribute('data-' + name); }
  function num(name) { return parseInt(data(name), 10) || 0; }
  function byId(id) { return document.getElementById(id); }
  function hasClass(el, c) { return (' ' + el.className + ' ').indexOf(' ' + c + ' ') >= 0; }
  function addClass(el, c) { if (!hasClass(el, c)) el.className = (el.className + ' ' + c).replace(/^\s+/, ''); }
  function removeClass(el, c) {
    el.className = (' ' + el.className + ' ').replace(' ' + c + ' ', ' ').replace(/^\s+|\s+$/g, '');
  }
  function setCookie(name, value, path) {
    var expires = new Date(new Date().getTime() + 365 * 24 * 3600 * 1000).toUTCString();
    document.cookie = name + '=' + value + '; expires=' + expires + '; path=' + (path || data('cookie-path') || '/');
  }
  // The text size is shared by the apps on one host (path /). Drop the older
  // per-app copy first: it would be sent ahead of the shared one.
  function setSharedSize(size) {
    document.cookie = 'kfs=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=' + (data('cookie-path') || '/');
    setCookie('kfs', size, '/');
  }

  var bookId = data('book');
  var chapter = data('ch');
  var units = [];     // the #flow descendants carrying data-i, in document order
  var all = flow.getElementsByTagName('*');
  for (var u = 0; u < all.length; u++) {
    if (all[u].getAttribute('data-i') !== null) units.push(all[u]);
  }
  var rows = false;   // fallback when columns aren't supported: pages stacked vertically
  var step = 1;       // width (or height) of one page
  var pages = 1;
  var page = 0;
  var starts = [];    // page each paragraph starts on
  var ends = [];      // page each paragraph ends on
  var ready = false;
  var geometry = '';
  // Both browsers use the controller below for pagination, fonts, input,
  // saved positions and reveal timing. Adapters own browser-specific DOM work.
  function createChromiumAdapter() {
    function unchanged() {}
    return {
      prepare: function (done) { done(false); },
      resize: unchanged,
      paint: unchanged,
      observe: unchanged
    };
  }

  function createMesquiteAdapter() {
    var shell = null;
    var illustrations = [];
    function prepareIllustrations() {
      var images = flow.getElementsByTagName('img');
      if (!images.length) return;
      var layer = document.createElement('div');
      layer.id = 'kindle-illustrations';
      layer.style.cssText = 'position:absolute;top:0;left:0;width:100%;height:100%;overflow:hidden;pointer-events:none';
      for (var i = 0; i < images.length; i++) {
        if (!images[i].complete || !images[i].naturalWidth) continue;
        // PW3 WebKit clips replaced-image painting inside multicolumn flow
        // after relayout. Keep the original footprint, but paint a cached copy
        // in an unfragmented layer belonging to the same clipped viewport.
        var copy = images[i].cloneNode(false);
        copy.removeAttribute('id');
        copy.removeAttribute('data-i');
        copy.setAttribute('aria-hidden', 'true');
        copy.style.cssText = 'position:absolute;display:none;margin:0;max-width:none;max-height:none';
        images[i].style.visibility = 'hidden';
        layer.appendChild(copy);
        illustrations.push({source: images[i], copy: copy});
      }
      viewport.appendChild(layer);
    }

    function positionIllustrations() {
      if (!illustrations.length) return;
      var view = viewport.getBoundingClientRect();
      for (var i = 0; i < illustrations.length; i++) {
        var image = illustrations[i].source;
        var copy = illustrations[i].copy;
        var rect = image.getBoundingClientRect();
        if (rect.right <= view.left || rect.left >= view.right || rect.bottom <= view.top || rect.top >= view.bottom) {
          copy.style.display = 'none';
          continue;
        }
        copy.style.left = (rect.left - view.left) + 'px';
        copy.style.top = (rect.top - view.top) + 'px';
        copy.style.width = image.style.width;
        copy.style.height = image.style.height;
        copy.style.display = 'block';
      }
    }

    return {
      prepare: function (done) {
        // Keep the physically verified initialization order and inline styles.
        shell = document.createElement('div');
        shell.id = 'reader-shell';
        shell.style.cssText = 'position:relative;width:100%;height:1279px;overflow:scroll';
        var parts = [head, viewport, foot, menu];
        for (var n = 0; n < parts.length; n++) shell.appendChild(parts[n]);
        body.appendChild(shell);
        body.style.cssText = 'position:relative;top:0;left:0;right:auto;bottom:auto;width:104%;height:1260px;overflow:hidden';
        addClass(doc, 'native-pw3');
        prepareIllustrations();
        setTimeout(function () { done(true); }, 200);
      },
      resize: function () {
        if (!shell) return;
        // Only outerHeight reports the reclaimed native chrome on this build.
        var extraHeight = window.outerHeight === screen.height ? 216 : 0;
        body.style.height = (1260 + extraHeight) + 'px';
        shell.style.height = (1279 + extraHeight) + 'px';
      },
      paint: positionIllustrations,
      observe: function (changed) {
        // This browser can omit DOM resize events when native bars change.
        var outerHeight = window.outerHeight;
        setInterval(function () {
          if (window.outerHeight === outerHeight) return;
          var leavingFullscreen = outerHeight === screen.height && window.outerHeight !== screen.height;
          outerHeight = window.outerHeight;
          changed(leavingFullscreen);
        }, 1000);
      }
    };
  }

  function selectBrowserAdapter() {
    // Preserve the existing narrow, physically tested WebKit compatibility
    // profile. Modern DOM browsers, including the Oasis, use the default path.
    var mesquite = !('ontouchstart' in window) && /AppleWebKit\/53[1-4]\./.test(navigator.userAgent) &&
      window.screen && screen.width === 1072 && screen.height === 1448 && doc.clientWidth < doc.clientHeight;
    return mesquite ? createMesquiteAdapter() : createChromiumAdapter();
  }

  var adapter = createChromiumAdapter();

  addClass(doc, 'js');

  // Older Kindle WebKit can pan into blank document space even when CSS
  // overflow is hidden. Cancel drags (not taps) across the whole reader,
  // including the gutters and the settings banners. Old engines interpret
  // the options object as capture=true; newer ones also honor passive=false.
  function preventDocumentScroll(e) {
    e = e || window.event;
    // Enlarged settings can exceed a short viewport. Let that inner panel
    // scroll while retaining the reader's protection against document panning.
    var target = e.target || e.srcElement;
    if (menuOpen() && inside(target, menu) && menu.scrollHeight > menu.clientHeight) return;
    if (e.preventDefault) e.preventDefault();
    e.returnValue = false;
  }
  var scrollOptions = { capture: true, passive: false };
  body.addEventListener('touchmove', preventDocumentScroll, scrollOptions);
  body.addEventListener('wheel', preventDocumentScroll, scrollOptions);
  body.addEventListener('mousewheel', preventDocumentScroll, true);

  function resetDocumentScroll() {
    if (window.pageXOffset || window.pageYOffset || doc.scrollTop || doc.scrollLeft || body.scrollTop || body.scrollLeft) {
      window.scrollTo(0, 0);
      doc.scrollTop = doc.scrollLeft = body.scrollTop = body.scrollLeft = 0;
    }
  }
  window.addEventListener('scroll', resetDocumentScroll, false);

  function setStyle(prop, value) {
    var prefixes = ['webkit', 'Moz', ''];
    for (var i = 0; i < prefixes.length; i++) {
      var p = prefixes[i] ? prefixes[i] + prop.charAt(0).toUpperCase() + prop.slice(1) : prop;
      flow.style[p] = value;
    }
  }

  function offsetOf(el) {
    var a = el.getBoundingClientRect();
    var b = flow.getBoundingClientRect();
    return rows ? a.top - b.top : a.left - b.left;
  }

  function pageOf(el) {
    return Math.max(0, Math.floor((offsetOf(el) + 2) / step));
  }

  function windowGeometry() {
    return doc.clientWidth + ',' + doc.clientHeight + ',' + window.outerHeight;
  }

  function fitImages(width, height) {
    var images = flow.getElementsByTagName('img');
    for (var i = 0; i < images.length; i++) {
      var image = images[i];
      if (!image.complete || !image.naturalWidth || !image.naturalHeight) continue;
      var figure = image.parentNode;
      var captions = figure.getElementsByTagName('figcaption');
      var captionHeight = captions.length ? captions[0].offsetHeight : 0;
      var style = window.getComputedStyle(figure, null);
      var margins = (parseFloat(style.marginTop) || 0) + (parseFloat(style.marginBottom) || 0);
      // Size the replaced element before columns fragment it. The complete
      // illustration and its caption must fit within a single e-ink page.
      var available = Math.max(1, Math.min(540, height - captionHeight - margins - 8));
      var scale = Math.min(1, width / image.naturalWidth, available / image.naturalHeight);
      image.style.width = Math.max(1, Math.floor(image.naturalWidth * scale)) + 'px';
      image.style.height = Math.max(1, Math.floor(image.naturalHeight * scale)) + 'px';
    }
  }

  function layout() {
    adapter.resize();
    viewport.style.top = head.offsetHeight + 'px';
    viewport.style.bottom = foot.offsetHeight + 'px';
    viewport.style.height = '';
    var width = Math.max(1, viewport.clientWidth);
    var height = Math.max(1, viewport.clientHeight);
    // Discard a scroll offset retained by the browser across chapter loads.
    window.scrollTo(0, 0);
    flow.style.left = '0px';
    flow.style.top = '0px';
    rows = false;
    flow.style.width = width + 'px';
    flow.style.height = height + 'px';
    // Measure captions in the unfragmented flow, including after a font change.
    setStyle('columnWidth', 'auto');
    flow.style.height = 'auto';
    fitImages(width, height);
    flow.style.height = height + 'px';
    setStyle('columnWidth', width + 'px');
    setStyle('columnGap', GAP + 'px');
    setStyle('columnFill', 'auto');
    step = width + GAP;
    if (flow.scrollHeight > height + 4 && pageOf(end) === 0) {
      // No column support: show the chapter in viewport-tall slices.
      rows = true;
      setStyle('columnWidth', 'auto');
      flow.style.height = 'auto';
      step = height;
      var h = Math.floor(height / lineHeight()) * lineHeight();
      if (h > 0) { step = h; viewport.style.height = h + 'px'; }
    }
    pages = pageOf(end) + 1;
    starts = [];
    ends = [];
    for (var i = 0; i < units.length; i++) {
      starts.push(pageOf(units[i]));
      ends.push(lastPageOf(units[i], starts[i]));
    }
  }

  // Last page a paragraph runs onto: its rightmost (or lowest) line box.
  function lastPageOf(el, first) {
    var rects = el.getClientRects();
    var b = flow.getBoundingClientRect();
    var last = first;
    for (var i = 0; i < rects.length; i++) {
      var off = rows ? rects[i].bottom - b.top - 2 : rects[i].left - b.left + 2;
      last = Math.max(last, Math.floor(off / step));
    }
    return last;
  }

  function lineHeight() {
    var p = flow.getElementsByTagName('p')[0] || flow;
    var lh = parseFloat(window.getComputedStyle(p, null).lineHeight);
    return lh > 0 ? lh : 30;
  }

  // Index (data-i) of the paragraph at the top of the current page.
  function currentParagraph() {
    var last = 0;
    for (var i = 0; i < units.length; i++) {
      var idx = units[i].getAttribute('data-i');
      if (idx === null) continue;
      last = parseInt(idx, 10);
      if (ends[i] >= page) return last;
    }
    return last;
  }

  function pageOfParagraph(index) {
    for (var i = 0; i < units.length; i++) {
      var idx = units[i].getAttribute('data-i');
      if (idx !== null && parseInt(idx, 10) >= index) return starts[i];
    }
    return 0;
  }

  function show(n) {
    page = Math.max(0, Math.min(pages - 1, n));
    if (rows) flow.style.top = (-page * step) + 'px';
    else flow.style.left = (-page * step) + 'px';
    adapter.paint();
    var done = pages > 1 ? page / (pages - 1) : 1;
    var chars = num('chars');
    var pct = Math.floor(100 * (num('before') + chars * done) / Math.max(1, num('total')));
    var minutes = Math.ceil(chars * (1 - done) / CHARS_PER_WORD / WPM);
    byId('left').innerHTML = page === pages - 1 ? 'End of chapter'
      : minutes <= 1 ? '1 min left in chapter' : minutes + ' mins left in chapter';
    byId('right').innerHTML = pct + '%';
    byId('menu-pos').innerHTML = 'Page ' + (page + 1) + ' of ' + pages + ' in this chapter · ' + pct + '% of the book';
    setCookie('kpos_' + bookId, chapter + '.' + currentParagraph());
    setCookie('klast', data('slug'));
    setCookie('ktext', data('text'));
    scheduleSync();
  }

  // Signed in: save each page you settle on to your account, like the web
  // reader, so the website and other devices open at the same place.
  var syncTimer = null;
  var finishTimer = null;
  var forwardTurn = false;
  var pageShownAt = new Date().getTime();

  function sync(paragraph, forward, seconds, finished) {
    var url = data('sync');
    if (!url || !window.XMLHttpRequest || !window.JSON) return;
    try {
      var xhr = new XMLHttpRequest();
      xhr.open('POST', url, true);
      xhr.setRequestHeader('Content-Type', 'application/json');
      xhr.send(JSON.stringify({
        book_id: parseInt(bookId, 10), ch: parseInt(chapter, 10), p: paragraph,
        text: data('text'), forward: forward, seconds: seconds, finished: finished
      }));
    } catch (e) { /* best effort: the cookie still has your place */ }
  }

  function lastParagraph() {
    for (var i = units.length - 1; i >= 0; i--) {
      var idx = units[i].getAttribute('data-i');
      if (idx !== null) return parseInt(idx, 10);
    }
    return 0;
  }

  function scheduleSync() {
    if (!data('sync')) return;
    var forward = forwardTurn;
    forwardTurn = false;
    var now = new Date().getTime();
    var seconds = Math.min(60, Math.floor((now - pageShownAt) / 1000));
    pageShownAt = now;
    var paragraph = currentParagraph();
    clearTimeout(syncTimer);
    clearTimeout(finishTimer);
    syncTimer = setTimeout(function () { sync(paragraph, forward, seconds, false); }, 600);
    // Staying on the book's last page after paging to it finishes the book.
    if (forward && page === pages - 1 && !data('next')) {
      finishTimer = setTimeout(function () { sync(lastParagraph(), true, 2, true); }, 2000);
    }
  }

  function next() {
    if (page < pages - 1) { forwardTurn = true; show(page + 1); }
    else if (data('next')) window.location.href = data('next') + '#fwd';
  }

  function prev() {
    if (page > 0) show(page - 1);
    else if (data('prev')) window.location.href = data('prev') + '#end';
  }

  function menuOpen() { return !hasClass(menu, 'hidden'); }
  function openMenu() { removeClass(menu, 'hidden'); resetDocumentScroll(); }
  function closeMenu() { addClass(menu, 'hidden'); resetDocumentScroll(); }

  function currentSize() {
    var m = /\bfs-(\d+)\b/.exec(doc.className);
    return m ? parseInt(m[1], 10) : (num('font-size-default') || 3);
  }

  function updateSizeControls() {
    var size = currentSize();
    var max = num('font-size-max') || 5;
    var status = byId('font-size-status');
    if (status) status.innerHTML = size + ' / ' + max;
    var ids = ['smaller', 'bigger'];
    for (var i = 0; i < ids.length; i++) {
      var button = byId(ids[i]);
      if (!button) continue;
      var disabled = i === 0 ? size === 1 : size === max;
      button.setAttribute('aria-disabled', disabled ? 'true' : 'false');
      if (disabled) addClass(button, 'off');
      else removeClass(button, 'off');
    }
  }

  function resize(delta) {
    var size = currentSize();
    var nextSize = Math.max(1, Math.min(num('font-size-max') || 5, size + delta));
    if (nextSize === size) return;
    var at = currentParagraph();
    doc.className = doc.className.replace(/\bfs-\d+\b/, 'fs-' + nextSize);
    setSharedSize(nextSize);
    updateSizeControls();
    layout();
    show(pageOfParagraph(at));
  }

  function changeFont(choice) {
    if (!/^(system|song|hei)$/.test(choice)) return;
    var selected = byId('font-' + choice);
    if (!selected || hasClass(selected, 'on')) return;
    var at = currentParagraph();
    doc.className = doc.className.replace(/\bfont-(system|song|hei)\b/, 'font-' + choice);
    setCookie('kff', choice);
    var choices = ['system', 'song', 'hei'];
    for (var i = 0; i < choices.length; i++) {
      var button = byId('font-' + choices[i]);
      if (button) removeClass(button, 'on');
    }
    addClass(selected, 'on');
    layout();
    show(pageOfParagraph(at));
  }

  function inside(el, container) {
    while (el) { if (el === container) return true; el = el.parentNode; }
    return false;
  }

  function linkOf(el) {
    while (el && el !== body) { if (el.tagName === 'A') return el; el = el.parentNode; }
    return null;
  }

  document.onclick = function (e) {
    if (!ready) return true;
    e = e || window.event;
    var target = e.target || e.srcElement;
    var link = linkOf(target);
    if (menuOpen()) {
      if (target.id === 'smaller') return resize(-1);
      if (target.id === 'bigger') return resize(1);
      if (target.getAttribute('data-reading-font')) return changeFont(target.getAttribute('data-reading-font'));
      if (link && hasClass(link, 'keep')) {
        // Switching Plain English / Original keeps your paragraph.
        link.href = link.href.split('#')[0] + '#p=' + currentParagraph();
        return true;
      }
      if (link) return true;
      if (target.id === 'close' || target === menu || !inside(target, menu)) closeMenu();
      return false;
    }
    if (link) return true;
    var x = e.clientX;
    var y = e.clientY;
    var w = body.clientWidth || doc.clientWidth;
    var h = body.clientHeight || doc.clientHeight;
    if (y < h * 0.12) openMenu();
    else if (x < w / 3) prev();
    else next();
    return false;
  };

  document.onkeydown = function (e) {
    if (!ready) return true;
    e = e || window.event;
    var k = e.keyCode;
    if (k === 37 || k === 33) { prev(); return false; }
    if (k === 39 || k === 34 || k === 32) { next(); return false; }
    if (k === 27) { closeMenu(); return false; }
    return true;
  };

  function refreshLayout(reload) {
    var at = currentParagraph();
    if (reload) {
      // A legacy native pan offset needs a fresh document; keep the paragraph.
      window.location.replace('#p=' + at);
      window.location.reload();
      return;
    }
    layout();
    show(pageOfParagraph(at));
    geometry = windowGeometry();
  }

  var resizeTimer = null;
  window.onresize = function () {
    if (!ready) return;
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(function () {
      if (geometry === windowGeometry()) return;
      refreshLayout(false);
    }, 200);
  };

  function startReader() {
    updateSizeControls();
    layout();
    var hash = window.location.hash;
    var m = /^#p=(\d+)$/.exec(hash);
    function reveal() {
      if (hash === '#fwd') { forwardTurn = true; show(0); }
      else if (hash === '#end') show(pages - 1);
      else if (m) show(pageOfParagraph(parseInt(m[1], 10)));
      else show(pageOfParagraph(num('start')));
      geometry = windowGeometry();
      ready = true;
      clearTimeout(window.kindleLoadingTimeout);
      removeClass(doc, 'reader-loading');
    }

    adapter = selectBrowserAdapter();
    adapter.prepare(function (needsLayout) {
      if (needsLayout) layout();
      reveal();
    });
    adapter.observe(refreshLayout);
  }

  // Images have no final intrinsic size until their request finishes. Never
  // publish a text-only pagination followed by late image decoding that shifts its pages.
  // Broken or stalled images keep their caption and cannot move text later.
  var images = flow.getElementsByTagName('img');
  var remaining = images.length;
  var started = false;
  var imageTimer = null;
  function imagesReady() {
    if (started) return;
    started = true;
    clearTimeout(imageTimer);
    for (var i = 0; i < images.length; i++) {
      images[i].onload = images[i].onerror = null;
      if (!images[i].complete || !images[i].naturalWidth) images[i].style.display = 'none';
    }
    startReader();
  }
  function imageDone() {
    remaining--;
    if (remaining === 0) imagesReady();
  }
  if (!remaining) imagesReady();
  else {
    imageTimer = setTimeout(imagesReady, 10000);
    for (var i = 0; i < images.length; i++) {
      if (images[i].complete) imageDone();
      else images[i].onload = images[i].onerror = imageDone;
    }
  }

})();
