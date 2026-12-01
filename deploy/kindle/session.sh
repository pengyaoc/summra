#!/bin/sh
unset LD_LIBRARY_PATH
export DISPLAY=:0
BASE=/mnt/us/distill-fullscreen/native
STATE=/tmp/distill-native-fullscreen
WM=/mnt/us/koreader/wmctrl
CHROMIUM=/usr/bin/chromium/bin/kindle_browser
CHROMIUM_BOOTSTRAP='https://pengyaochen.com/distill/app-icons/icon-32.png?native-startup=1'
wm() {
  if [ "$WM_FALLBACK" -eq 1 ]; then /bin/sh "$BASE/restore.sh" --wmctrl "$@"
  else "$WM" "$@"; fi
}
log() { printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }
# Runs in the privileged stock browser, never in website code. Keep the source
# embedded here so reinstalling the launcher also updates its viewport policy.
viewport_policy_source() {
  cat <<'JAVASCRIPT'
// Distill native viewport policy v1
(function () {
  var key = '__distillReaderViewportPolicy';
  if (window[key]) window[key].dispose();
  var app = window.kindleApp;
  if (!app || !app.contentWindow || !app.applicationManager) return;
  var content = app.contentWindow.get();
  var viewport = content.viewport;
  if (!viewport || !viewport.autoZoom || !viewport.doubleTap || !viewport.zoomFactor ||
      !viewport.horizontalScrollBar || !viewport.verticalScrollBar) return;
  var active = true, managed = false, attached = null, timers = [];
  var logger = app.logging.createEventLogger('distill_viewport');
  function isReader(url) {
    return /^https:\/\/pengyaochen\.com\/(distill|plainly)\/books\/[^\/?#]+\/read([?#]|$)/.test(url)
      && !/[?&]kindle=0([&#]|$)/.test(url);
  }
  function currentURL() { return String(content.window.location.href); }
  function clearTimers() {
    for (var i = 0; i < timers.length; i++) clearTimeout(timers[i]);
    timers = [];
  }
  function detach() {
    if (attached) attached.removeEventListener('click', onClick, true);
    attached = null;
  }
  function release() {
    clearTimers(); detach();
    if (managed) {
      viewport.autoZoom.enable();
      viewport.doubleTap.enable();
      viewport.horizontalScrollBar.set('auto');
      viewport.verticalScrollBar.set('auto');
    }
    managed = false;
  }
  function lock() {
    if (!active || !isReader(currentURL())) { release(); return; }
    var doc = content.window.document;
    if (!doc || !doc.body) return;
    managed = true;
    viewport.autoZoom.disable();
    viewport.doubleTap.disable();
    viewport.horizontalScrollBar.set('hidden');
    viewport.verticalScrollBar.set('hidden');
    var width = doc.body.clientWidth;
    var available = content.window.outerWidth;
    if (width > 0 && available > 0) viewport.zoomFactor.set(Math.min(1, available / width));
    viewport.position.set(0, 0);
    if (attached !== doc) {
      detach(); attached = doc;
      attached.addEventListener('click', onClick, true);
    }
  }
  function schedule() {
    clearTimers();
    if (!active || !isReader(currentURL())) { release(); return; }
    lock();
    timers.push(setTimeout(lock, 0));
    timers.push(setTimeout(lock, 250));
  }
  function onClick() {
    clearTimers();
    timers.push(setTimeout(lock, 0));
    timers.push(setTimeout(lock, 100));
  }
  function onURL(url) {
    if (!active || !isReader(String(url))) { release(); return; }
    schedule();
  }
  function onGo() { active = true; schedule(); }
  function onPause() { active = false; release(); }
  function dispose() {
    active = false; release();
    content.removeEventListener('urlChange', onURL);
    content.removeEventListener('documentLoad', schedule);
    app.applicationManager.removeEventListener('go', onGo);
    app.applicationManager.removeEventListener('pause', onPause);
    app.applicationManager.removeEventListener('unload', dispose);
    delete window[key];
  }
  content.addEventListener('urlChange', onURL);
  content.addEventListener('documentLoad', schedule);
  app.applicationManager.addEventListener('go', onGo);
  app.applicationManager.addEventListener('pause', onPause);
  app.applicationManager.addEventListener('unload', dispose);
  window[key] = {dispose: dispose};
  schedule();
  logger.info('DISTILL_VIEWPORT_READY:__DISTILL_TOKEN__');
})();
JAVASCRIPT
}
install_viewport_policy() {
  POLICY=/var/local/mesquite/browser/distill-viewport-policy.js
  # This is an app-local sidecar in Mesquite's jail, not a stock browser patch.
  [ ! -L "$POLICY" ] || return 1
  if [ -e "$POLICY" ]; then
    [ "$(head -n 1 "$POLICY")" = '// Distill native viewport policy v1' ] || return 1
  fi
  POLICY_TMP="$POLICY.$TOKEN"
  viewport_policy_source | sed "s/__DISTILL_TOKEN__/$TOKEN/g" > "$POLICY_TMP" || return 1
  # Mesquite runs as uid 9000, so the non-secret script must be readable.
  chmod 644 "$POLICY_TMP" && mv -f "$POLICY_TMP" "$POLICY" || { rm -f "$POLICY_TMP"; return 1; }
  lipc-set-prop com.lab126.appmgrd start "app://com.lab126.browser/?test=distill-viewport-policy.js%3F$TOKEN" || return 1
  POLICY_COUNT=0
  while [ "$POLICY_COUNT" -lt 5 ]; do
    grep -F "DISTILL_VIEWPORT_READY:$TOKEN:" /var/log/messages >/dev/null 2>&1 && return 0
    POLICY_COUNT=$((POLICY_COUNT + 1)); sleep 1
  done
  return 1
}
if [ "${1:-}" = '--viewport-policy-source' ]; then
  viewport_policy_source
  exit $?
fi
# Stock Chromium already exposes a loopback-only DevTools endpoint. Its native
# 2x scale needs a matching compositor fit, not CSS zoom (which breaks legacy
# pagination coordinates). Keep the client on-device for this session only.
start_chromium_policy() {
  /mnt/us/koreader/luajit - "$WINDOW" "$STATE" "${CHROMIUM_START_URL:-}" "$CHROMIUM_BOOTSTRAP" <<'LUA'
local window, state, start_url, bootstrap_url = tonumber(arg[1]), arg[2], arg[3], arg[4]
package.path = '/mnt/us/koreader/common/?.lua;/mnt/us/koreader/common/?/init.lua;' .. package.path
package.cpath = '/mnt/us/koreader/common/?.so;' .. package.cpath
local socket, json, bit, ffi = require('socket'), require('dkjson'), require('bit'), require('ffi')
local function exists(path) local f = io.open(path); if f then f:close(); return true end return false end
local function allowed(url)
    return type(url) == 'string' and (url:match('^https://pengyaochen%.com/distill[/#?]') ~= nil
        or url:match('^https://pengyaochen%.com/plainly[/#?]') ~= nil)
        and not url:match('[?&]kindle=0[&#]') and not url:match('[?&]kindle=0$')
end
local http = require('socket.http'); http.TIMEOUT = 1
local target, port
local discovery_deadline = socket.gettime() + 5
repeat
    local portfile = io.open('/mnt/us/system/browser/kindle_browser/DevToolsActivePort')
    if portfile then port = tonumber(portfile:read('*l')); portfile:close() end
    if port and port > 0 and port < 65536 then
        local body, status = http.request('http://127.0.0.1:' .. port .. '/json/list')
        if status == 200 then
            for _, item in ipairs(json.decode(body) or {}) do
                local selected = allowed(start_url) and item.url == bootstrap_url
                    or not allowed(start_url) and allowed(item.url)
                if item.type == 'page' and selected then target = item; break end
            end
        end
    end
    if not target then socket.sleep(0.1) end
until target or socket.gettime() >= discovery_deadline
assert(target, 'No Distill browser page; refusing other targets')
local path = assert(target.webSocketDebuggerUrl:match('^ws://127%.0%.0%.1:%d+(/devtools/page/[%w%-]+)$'))
local tcp = assert(socket.tcp()); tcp:settimeout(3); assert(tcp:connect('127.0.0.1', port))
assert(tcp:send('GET ' .. path .. ' HTTP/1.1\r\nHost: 127.0.0.1:' .. port ..
    '\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n'))
assert(assert(tcp:receive('*l')):match('^HTTP/1%.1 101 '), 'Chromium websocket rejected')
local accepted = false
while true do
    local line = assert(tcp:receive('*l')); if line == '' then break end
    if line:lower() == 'sec-websocket-accept: s3pplmbitxaq9kygzzhzrbk+xoo=' then accepted = true end
end
assert(accepted, 'Invalid Chromium websocket handshake')
local random = assert(io.open('/dev/urandom', 'rb'))
local function send_frame(payload, opcode)
    local size, mask = #payload, assert(random:read(4))
    assert(size < 65536)
    local header = string.char(128 + (opcode or 1))
    if size < 126 then header = header .. string.char(128 + size)
    else header = header .. string.char(254, math.floor(size / 256), size % 256) end
    local bytes = {}
    for i = 1, size do bytes[i] = string.char(bit.bxor(payload:byte(i), mask:byte((i - 1) % 4 + 1))) end
    assert(tcp:send(header .. mask .. table.concat(bytes)))
end
local function read_exact(size, prefix)
    local data, deadline = prefix or '', socket.gettime() + 3
    while #data < size do
        local part, err, partial = tcp:receive(size - #data)
        data = data .. (part or partial or '')
        if err and err ~= 'timeout' then error(err) end
        assert(socket.gettime() < deadline, 'Chromium frame timed out')
    end
    return data
end
local function receive()
    tcp:settimeout(0.25)
    local header, err, partial = tcp:receive(2)
    if not header then
        if err == 'timeout' and (not partial or #partial == 0) then return nil end
        assert(err == 'timeout', err); header = read_exact(2, partial)
    end
    local opcode, size = bit.band(header:byte(1), 15), bit.band(header:byte(2), 127)
    assert(header:byte(2) < 128, 'Unexpected masked server frame')
    if size == 126 then local n = read_exact(2); size = n:byte(1) * 256 + n:byte(2)
    elseif size == 127 then
        local n = read_exact(8); assert(n:sub(1, 4) == string.rep('\0', 4))
        size = ((n:byte(5) * 256 + n:byte(6)) * 256 + n:byte(7)) * 256 + n:byte(8)
    end
    assert(size < 262144, 'Oversized Chromium frame')
    local payload = read_exact(size)
    if opcode == 8 then error('Chromium closed the connection') end
    if opcode == 9 then send_frame(payload, 10); return nil end
    if opcode == 1 then return assert(json.decode(payload)) end
end
local seq, current = 0, target.url
local function call(method, params, seconds)
    seq = seq + 1; local id, deadline = seq, socket.gettime() + (seconds or 4)
    send_frame(json.encode({id = id, method = method, params = params or {}}))
    while socket.gettime() < deadline do
        local message = receive()
        if message and message.method == 'Page.frameNavigated' and not message.params.frame.parentId then
            current = message.params.frame.url
        end
        if message and message.id == id then
            assert(not message.error, json.encode(message.error)); return message.result
        end
    end
    error('Chromium command timed out: ' .. method)
end
ffi.cdef[[
typedef struct _XDisplay Display;
Display *XOpenDisplay(const char *);
int XCloseDisplay(Display *);
int XGetGeometry(Display *, unsigned long, unsigned long *, int *, int *, unsigned int *, unsigned int *, unsigned int *, unsigned int *);
int XDefaultScreen(Display *);
int XDisplayWidth(Display *, int);
int XDisplayHeight(Display *, int);
]]
local x = ffi.load('X11'); local display = assert(x.XOpenDisplay(nil))
local root, px, py = ffi.new('unsigned long[1]'), ffi.new('int[1]'), ffi.new('int[1]')
local width, height, border, depth = ffi.new('unsigned int[1]'), ffi.new('unsigned int[1]'), ffi.new('unsigned int[1]'), ffi.new('unsigned int[1]')
local managed, geometry, sleeping = false, nil, false
local bootstrapping = allowed(start_url)
local native_scale
local function update()
    if not bootstrapping and not allowed(current) then
        if managed then call('Emulation.clearDeviceMetricsOverride'); managed = false; geometry = nil end
        return
    end
    -- Keep the last correct compositor metrics during sleep. Clearing them
    -- lets the browser paint its native 2x page before the wake loop runs.
    if exists(state .. '/suspended') then sleeping = true; return end
    if sleeping then sleeping = false; geometry = nil end
    assert(x.XGetGeometry(display, window, root, px, py, width, height, border, depth) ~= 0)
    local size = tonumber(width[0]) .. 'x' .. tonumber(height[0])
    if size ~= geometry then
        call('Emulation.setDeviceMetricsOverride', {width = tonumber(width[0]), height = tonumber(height[0]),
            screenWidth = tonumber(width[0]), screenHeight = tonumber(height[0]),
            deviceScaleFactor = 1, mobile = false, scale = 1 / native_scale})
        managed, geometry = true, size
    end
    if bootstrapping and tonumber(width[0]) == x.XDisplayWidth(display, x.XDefaultScreen(display))
        and tonumber(height[0]) == x.XDisplayHeight(display, x.XDefaultScreen(display)) then
        -- The native fullscreen resize and compositor calibration must finish
        -- before the first app document exists, not after its first paint.
        current = start_url
        print('Oasis first document: fullscreen viewport ready; opening app'); io.stdout:flush()
        -- Page.navigate answers only when the page commits; a first visit can
        -- take longer than other commands on the device.
        call('Page.navigate', {url = start_url}, 20)
        bootstrapping = false
    end
end
local ok, err = pcall(function()
    local result = call('Runtime.evaluate', {expression = 'window.devicePixelRatio', returnByValue = true})
    native_scale = assert(tonumber(result.result.value))
    assert(native_scale >= 1 and native_scale <= 4, 'Unsupported native display scale')
    call('Page.enable')
    if bootstrapping then
        -- The native browser rejects about: URLs. Hide only the tiny public
        -- bootstrap image while sizing; app content is not opened yet.
        call('Runtime.evaluate', {expression =
            'if (document.documentElement) { document.documentElement.style.visibility = "hidden"; document.documentElement.style.backgroundColor = "#fff"; }'})
    end
    update()
    local ready = assert(io.open(state .. '/chromium-ready', 'w')); ready:write('ready\n'); ready:close()
    print('Oasis Chromium display policy ready'); io.stdout:flush()
    while not exists(state .. '/stop') do
        local message = receive()
        if message and message.method == 'Page.frameNavigated' and not message.params.frame.parentId then
            current = message.params.frame.url
        end
        update()
    end
end)
if managed then pcall(call, 'Emulation.clearDeviceMetricsOverride') end
pcall(call, 'Page.disable')
tcp:close(); random:close(); x.XCloseDisplay(display)
local function browser_closed(e)
    e = tostring(e)
    return e:match(': closed$') ~= nil or e:match('Chromium closed the connection$') ~= nil
end
if not ok and browser_closed(err) then print('Browser closed; display policy stopped'); io.stdout:flush() end
if not ok and not browser_closed(err) then error(err) end
LUA
}
# Input stays entirely in X11: input-only edge/corner windows intercept
# reserved gestures, with a page-area dismissal window only while bars show.
# Closing the X connection automatically removes every input window.
start_gestures() {
  /mnt/us/koreader/luajit - "$WINDOW" "$ORIGINAL" "$FULL" "$STATE" "${1:-run}" <<'LUA'
local window, original, full, state, mode = unpack(arg)
-- Xlib calls the Lua X error handler from inside the X call. From JIT-compiled
-- code that aborts LuaJIT ("bad callback") when the browser window is gone.
jit.off()
local function exists(path)
    local f = io.open(path, 'r'); if f then f:close(); return true end
    return false
end
local function controller(set_title, allow, edge, distance, height, corner)
    local c = { shown = false, drag = nil }
    function c:press(x, y, now)
        if x <= corner and y >= height - corner then
            self.drag = { toggle = true, x = x, y = y, at = now }; allow(false)
        elseif self.shown then
            self.drag = { dismiss = true }; allow(false)
        elseif y <= edge then
            self.drag = { x = x, y = y, at = now }; allow(false)
        else
            allow(true)
        end
    end
    function c:release(x, y, now)
        local d = self.drag; self.drag = nil
        if not d then return end
        if d.toggle and (now - d.at > 700 or math.abs(x - d.x) > 20 or math.abs(y - d.y) > 20) then
            return
        elseif d.toggle then
            self.shown = not self.shown; set_title(self.shown)
        elseif d.dismiss then
            self.shown = false; set_title(false)
        elseif now - d.at <= 1500 and y - d.y >= distance and
               math.abs(x - d.x) <= (y - d.y) / 2 then
            self.shown = true; set_title(true)
        end
    end
    return c
end
if mode == 'self-test' then
    local titles, replay = {}, {}
    local c = controller(function(v) titles[#titles+1] = v end,
        function(v) replay[#replay+1] = v end, 40, 80, 1448, 160)
    c:press(300, 300, 0); assert(replay[1] == true)
    c:release(300, 300, 100); assert(#titles == 0)
    c:press(300, 10, 100); c:release(310, 150, 400)
    assert(c.shown and titles[1] == true and replay[2] == false)
    c:press(500, 500, 500); assert(replay[3] == false)
    c:release(500, 500, 600); assert(not c.shown and titles[2] == false)
    c:press(300, 10, 700); c:release(500, 30, 900)
    assert(not c.shown and #titles == 2) -- horizontal swipe
    c:press(300, 10, 1000); c:release(300, 20, 1100)
    assert(not c.shown) -- edge tap
    c:press(300, 10, 1200); c:release(300, 150, 3000)
    assert(not c.shown) -- long hold
    c:press(300, 100, 3100); c:release(300, 400, 3300)
    assert(not c.shown and replay[#replay] == true) -- not from edge
    c:press(20, 1420, 3400); c:release(20, 1420, 3500)
    assert(c.shown and replay[#replay] == false)
    c:press(20, 1420, 3600); c:release(20, 1420, 3700)
    assert(not c.shown and replay[#replay] == false)
    c:press(20, 1420, 3800); c:release(120, 1320, 3900)
    assert(not c.shown) -- a corner drag is not a toggle
    c:press(20, 1420, 4000); c:release(20, 1420, 5000)
    assert(not c.shown) -- a corner hold is not a toggle
    c:press(107, 1367, 5100); c:release(96, 1378, 5200)
    assert(c.shown) -- physical tap outside the former 101px target
    c:press(140, 1320, 5300); c:release(143, 1322, 5400)
    assert(not c.shown) -- enlarged corner toggles off too
    c:press(180, 1350, 5500); c:release(180, 1350, 5600)
    assert(not c.shown and replay[#replay] == true) -- outside reserved corner
    print('PASS: ordinary taps replay; edge swipe reveals; dismissal consumes; corner toggles both ways; horizontal/short/slow/non-edge gestures rejected')
    return
end
local ffi = require('ffi')
ffi.cdef[[
typedef struct _XDisplay Display;
typedef unsigned long Window;
typedef struct { int type; unsigned long serial; int send_event; Display *display;
  Window window, root, subwindow; unsigned long time;
  int x, y, x_root, y_root; unsigned int state, button; int same_screen; } XButtonEvent;
typedef struct { unsigned long background_pixmap, background_pixel, border_pixmap, border_pixel;
  int bit_gravity, win_gravity, backing_store; unsigned long backing_planes, backing_pixel;
  int save_under; long event_mask, do_not_propagate_mask; int override_redirect;
  unsigned long colormap, cursor; } XSetWindowAttributes;
typedef struct { int x, y, width, height, border_width; Window sibling; int stack_mode; } XWindowChanges;
typedef union { int type; XButtonEvent button; long pad[24]; } XEvent;
Display *XOpenDisplay(const char *);
int XCloseDisplay(Display *);
Window XDefaultRootWindow(Display *);
Window XCreateWindow(Display *, Window, int, int, unsigned int, unsigned int,
  unsigned int, int, unsigned int, void *, unsigned long, XSetWindowAttributes *);
int XSelectInput(Display *, Window, long);
int XMapRaised(Display *, Window);
int XConfigureWindow(Display *, Window, unsigned int, XWindowChanges *);
int XUnmapWindow(Display *, Window);
int XMoveResizeWindow(Display *, Window, int, int, unsigned int, unsigned int);
int XDisplayWidth(Display *, int);
int XTranslateCoordinates(Display *, Window, Window, int, int, int *, int *, Window *);
int XPending(Display *);
int XNextEvent(Display *, XEvent *);
int XStoreName(Display *, Window, const char *);
unsigned long XInternAtom(Display *, const char *, int);
int XChangeProperty(Display *, Window, unsigned long, unsigned long, int, int, const unsigned char *, int);
int XGetWindowProperty(Display *, Window, unsigned long, long, long, int,
  unsigned long, unsigned long *, int *, unsigned long *, unsigned long *, unsigned char **);
int XFree(void *);
int XFlush(Display *);
int XSync(Display *, int);
int XDisplayHeight(Display *, int);
int XDefaultScreen(Display *);
int usleep(unsigned int);
int getpid(void);
typedef struct { int type; Display *display; unsigned long resourceid, serial; unsigned char error_code, request_code, minor_code; } XErrorEvent;
typedef int (*XErrorHandler)(Display *, void *);
XErrorHandler XSetErrorHandler(XErrorHandler);
]]
local x = ffi.load('X11')
local display = assert(x.XOpenDisplay(nil), 'Cannot open X display')
local win = assert(tonumber(window), 'Invalid browser window')
local failed = false
local handler = ffi.cast('XErrorHandler', function(_, error_event)
    local e = ffi.cast('XErrorEvent *', error_event)
    io.stderr:write('Native gesture X error ', tonumber(e.error_code), ' request ', tonumber(e.request_code), '\n')
    failed = true; return 0
end)
x.XSetErrorHandler(handler)
local height = x.XDisplayHeight(display, x.XDefaultScreen(display))
local width = x.XDisplayWidth(display, x.XDefaultScreen(display))
local root = x.XDefaultRootWindow(display)
local edge, corner = math.floor(height * .025), math.floor(height * .11)
local stack = ffi.new('XWindowChanges')
stack.sibling = win; stack.stack_mode = 0 -- Above browser, below native chrome/dialogs.
local function keep_above_browser(id)
    x.XConfigureWindow(display, id, 32 + 64, stack)
end
local attrs = ffi.new('XSetWindowAttributes')
attrs.override_redirect = 1
local function input_window(px, py, w, h)
    local id = x.XCreateWindow(display, root, px, py, w, h, 0, 0, 2, nil, 512, attrs)
    x.XSelectInput(display, id, 4 + 8 + 64)
    return id
end
local top = input_window(0, 0, width, edge)
local bottom = input_window(0, height - corner, corner, corner)
local dismiss = input_window(0, height - 1, width, 1)
local name_atom = x.XInternAtom(display, '_NET_WM_NAME', 0)
local utf8_atom = x.XInternAtom(display, 'UTF8_STRING', 0)
local function title(shown)
    io.stdout:write('Toolbar ', shown and 'shown' or 'hidden', '\n'); io.stdout:flush()
    local value = shown and original or full
    x.XChangeProperty(display, win, name_atom, utf8_atom, 8, 0, value, #value)
    x.XStoreName(display, win, value); x.XFlush(display)
end
local c = controller(title, function() end, edge, math.floor(height * .055), height, corner)
local mapped, sleeping = false, false
local function update_zones(shown)
    if exists(state .. '/suspended') then
        x.XUnmapWindow(display, top); x.XUnmapWindow(display, bottom); x.XUnmapWindow(display, dismiss)
        c.drag = nil; mapped = false; sleeping = true; x.XFlush(display)
        return
    elseif sleeping then
        x.XMapRaised(display, top); x.XMapRaised(display, bottom); sleeping = false
    end
    if shown then
        local px, py, child = ffi.new('int[1]'), ffi.new('int[1]'), ffi.new('Window[1]')
        if x.XTranslateCoordinates(display, win, root, 0, 0, px, py, child) == 0 then return end
        -- Wait until the window manager has actually placed the browser below
        -- the native bars. Never cover the bars, their menus or keyboard.
        if py[0] <= edge then return end
        x.XMoveResizeWindow(display, dismiss, 0, py[0], width, height - py[0])
        if not mapped then
            x.XUnmapWindow(display, top)
            x.XMapRaised(display, dismiss)
            x.XMapRaised(display, bottom)
            mapped = true
        end
    elseif mapped then
        x.XUnmapWindow(display, dismiss)
        x.XMapRaised(display, top)
        x.XMapRaised(display, bottom)
        mapped = false
    end
    keep_above_browser(top); keep_above_browser(dismiss); keep_above_browser(bottom)
    x.XFlush(display)
end
local pidfile = assert(io.open(state .. '/gesture-pid', 'w')); pidfile:write(tonumber(ffi.C.getpid()), '\n'); pidfile:close()
x.XMapRaised(display, top)
x.XMapRaised(display, bottom)
x.XSync(display, 0)
if failed then x.XCloseDisplay(display); error('Native input windows unavailable; leaving toolbar visible') end
local ready = assert(io.open(state .. '/gesture-ready', 'w')); ready:write('ready\n'); ready:close()
local event = ffi.new('XEvent[1]')
local tick = 0
while not failed and not exists(state .. '/stop') do
    while x.XPending(display) > 0 do
        x.XNextEvent(display, event)
        local e = event[0].button
        if event[0].type == 4 then
            if exists(state .. '/suspended') then c.drag = nil
            else
                io.stdout:write('Gesture press ', tonumber(e.x_root), ',', tonumber(e.y_root), ' bars=', tostring(c.shown), '\n'); io.stdout:flush()
                c:press(tonumber(e.x_root), tonumber(e.y_root), tonumber(e.time))
            end
        elseif event[0].type == 5 then
            c:release(tonumber(e.x_root), tonumber(e.y_root), tonumber(e.time))
            io.stdout:write('Gesture release ', tonumber(e.x_root), ',', tonumber(e.y_root), ' bars=', tostring(c.shown), '\n'); io.stdout:flush()
        end
    end
    tick = tick + 1
    if tick % 25 == 0 then
        local name = ffi.new('unsigned char *[1]')
        local actual, count, remaining = ffi.new('unsigned long[1]'), ffi.new('unsigned long[1]'), ffi.new('unsigned long[1]')
        local format = ffi.new('int[1]')
        local result = x.XGetWindowProperty(display, win, name_atom, 0, 1024, 0, utf8_atom,
            actual, format, count, remaining, name)
        if result ~= 0 or name[0] == nil then break end
        local current = ffi.string(name[0], count[0]); x.XFree(name[0])
        if current ~= original and current ~= full then
            io.stderr:write('Browser title ownership changed: ', current, '\n'); break
        end
        c.shown = current == original
        update_zones(c.shown)
    end
    ffi.C.usleep(20000)
end
x.XCloseDisplay(display)
handler:free()
io.stderr:write("Gesture helper stopped\n")
LUA
}
if [ "${1:-}" = '--gesture-self-test' ]; then
  start_gestures self-test
  exit $?
fi

WM_FALLBACK=0
"$WM" -m >/dev/null 2>&1 || WM_FALLBACK=1

case "${1:-launch}" in
  launch) APP_NAME=Distill; START_URL=https://pengyaochen.com/distill/ ;;
  --plainly) APP_NAME=Plainly; START_URL=https://pengyaochen.com/plainly/ ;;
  --current) APP_NAME=Browser; START_URL= ;;
  *) log 'Unknown launch mode; no changes made.'; exit 1 ;;
esac
CHROMIUM_START_URL=
MAX_SECONDS=${DISTILL_FULLSCREEN_SECONDS:-0}
case "$MAX_SECONDS" in ''|*[!0-9]*) exit 1;; esac
[ "$MAX_SECONDS" -eq 0 ] || { [ "$MAX_SECONDS" -ge 10 ] && [ "$MAX_SECONDS" -le 14400 ]; } || exit 1
if ! mkdir "$STATE" 2>/dev/null; then
  log 'Session already starting or active; duplicate request ignored.'
  exit 0
fi
TOKEN="$$-$(cut -d . -f 1 /proc/uptime)"
echo "$TOKEN" > "$STATE/token"
echo $$ > "$STATE/pid"
log "Session starting pid=$$ mode=${1:-launch}"
WATCHER=
GESTURES=
CHROMIUM_POLICY=
cleanup() {
  trap - EXIT HUP INT TERM
  "$BASE/restore.sh" "$TOKEN"
  if [ -n "$CHROMIUM_POLICY" ]; then
    # Let the on-device client undo emulation before closing its connection.
    POLICY_WAIT=0
    while kill -0 "$CHROMIUM_POLICY" 2>/dev/null && [ "$POLICY_WAIT" -lt 3 ]; do
      POLICY_WAIT=$((POLICY_WAIT + 1)); sleep 1
    done
    kill "$CHROMIUM_POLICY" 2>/dev/null; wait "$CHROMIUM_POLICY" 2>/dev/null
  fi
  HELPER_PID=$(cat "$STATE/gesture-pid" 2>/dev/null)
  case "$HELPER_PID" in ''|*[!0-9]*) ;; *) kill "$HELPER_PID" 2>/dev/null ;; esac
  if [ -n "$GESTURES" ]; then kill "$GESTURES" 2>/dev/null; wait "$GESTURES" 2>/dev/null; fi
  if [ -n "$WATCHER" ]; then kill "$WATCHER" 2>/dev/null; wait "$WATCHER" 2>/dev/null; fi
  rm -f "$STATE/token" "$STATE/pid" "$STATE/window" "$STATE/original" "$STATE/full" "$STATE/stop" "$STATE/gesture-ready" "$STATE/gesture-pid" "$STATE/suspended" "$STATE/chromium-ready"
  rmdir "$STATE" 2>/dev/null
}
trap cleanup EXIT HUP INT TERM
if [ "${1:-}" != '--current' ]; then
  # The scriptlet returns to Home after its shell exits. Starting Mesquite
  # before that handoff completes lets Home cancel the browser's LOAD.
  log 'Waiting for scriptlet-to-Home handoff.'
  sleep 2
  HANDOFF_COUNT=0
  HOME_SAMPLES=0
  while [ "$HANDOFF_COUNT" -lt 15 ]; do
    ACTIVE=$(lipc-get-prop com.lab126.appmgrd activeApp 2>/dev/null)
    if [ "$ACTIVE" = com.lab126.KPPMainApp ]; then
      HOME_SAMPLES=$((HOME_SAMPLES + 1))
      [ "$HOME_SAMPLES" -ge 3 ] && break
    else
      HOME_SAMPLES=0
    fi
    HANDOFF_COUNT=$((HANDOFF_COUNT + 1)); sleep 1
  done
  [ "$HOME_SAMPLES" -ge 3 ] || { log 'Home handoff did not settle; no browser launch attempted.'; exit 1; }
  POWER_STATE=$(lipc-get-prop com.lab126.powerd state 2>/dev/null)
  [ "$POWER_STATE" = active ] || { log 'Device is not awake; launch cancelled.'; exit 1; }
  log "Home stable; requesting $APP_NAME in stock browser."
  LAUNCH_URL=$START_URL
  if [ -x "$CHROMIUM" ]; then
    # Show a blank document while the native window and compositor are sized.
    # The on-device policy navigates only after fullscreen metrics are ready.
    LAUNCH_URL=$CHROMIUM_BOOTSTRAP
    CHROMIUM_START_URL=$START_URL
  fi
  lipc-set-prop com.lab126.appmgrd start "app://com.lab126.browser/?view=$LAUNCH_URL" || exit 1
fi
COUNT=0
while [ "$COUNT" -lt 40 ]; do
  ROW=$(wm -l | awk '$NF ~ /^L:A_N:application_/ && $NF ~ /_ID:com.lab126.browser(_WT:true)?$/ { print $1, $NF; exit }')
  ACTIVE=$(lipc-get-prop com.lab126.appmgrd activeApp 2>/dev/null)
  [ -n "$ROW" ] && [ "$ACTIVE" = com.lab126.browser ] && break
  COUNT=$((COUNT + 1)); sleep 1
done
[ "$COUNT" -lt 40 ] || { log 'Browser did not become active within 40 seconds.'; exit 1; }
WINDOW=${ROW%% *}
ORIGINAL=${ROW#* }
case "$ORIGINAL" in *_PC:TS_ID:com.lab126.browser|L:A_N:application_PC:TS_ID:com.lab126.browser_WT:true) ;; *) log 'Unexpected browser title; no change made.'; exit 1;; esac
FULL=$(printf '%s' "$ORIGINAL" | sed 's/_PC:TS_/_PC:N_/')
printf '%s\n' "$WINDOW" > "$STATE/window"
printf '%s\n' "$ORIGINAL" > "$STATE/original"
printf '%s\n' "$FULL" > "$STATE/full"
# Legacy Mesquite needs the native viewport policy; stock Chromium does not
# expose that hook and uses ordinary resize-aware DOM geometry.
case "$ORIGINAL" in
  *_ID:com.lab126.browser_WT:true)
    log 'Stock Chromium browser; starting on-device display policy.'
    start_chromium_policy &
    CHROMIUM_POLICY=$!
    POLICY_COUNT=0
    while [ ! -f "$STATE/chromium-ready" ] && [ "$POLICY_COUNT" -lt 8 ]; do
      kill -0 "$CHROMIUM_POLICY" 2>/dev/null || { log 'Chromium display policy failed; toolbar retained.'; exit 1; }
      POLICY_COUNT=$((POLICY_COUNT + 1)); sleep 1
    done
    [ -f "$STATE/chromium-ready" ] || { log 'Chromium display policy unavailable; toolbar retained.'; exit 1; }
    ;;
  *)
    install_viewport_policy || { log 'Native viewport policy unavailable; toolbar retained.'; exit 1; }
    # Firmware with an unused Chromium binary can still select Mesquite.
    if [ -n "$CHROMIUM_START_URL" ]; then
      lipc-set-prop com.lab126.appmgrd start "app://com.lab126.browser/?view=$START_URL" || exit 1
    fi
    ;;
esac
# Do not hide the escape controls until native input windows are confirmed.
start_gestures &
GESTURES=$!
COUNT=0
while [ ! -f "$STATE/gesture-ready" ] && [ "$COUNT" -lt 5 ]; do
  kill -0 "$GESTURES" 2>/dev/null || exit 1
  COUNT=$((COUNT + 1)); sleep 1
done
[ -f "$STATE/gesture-ready" ] || { log 'Native gesture setup failed; toolbar retained.'; exit 1; }
if [ "$MAX_SECONDS" -gt 0 ]; then
  (
    sleep "$MAX_SECONDS" & TIMER=$!
    trap 'kill "$TIMER" 2>/dev/null; wait "$TIMER" 2>/dev/null; exit 0' HUP INT TERM
    wait "$TIMER"
    "$BASE/restore.sh" "$TOKEN"
  ) &
  WATCHER=$!
fi
wm -i -r "$WINDOW" -T "$FULL" || exit 1
log "Fullscreen active window=$WINDOW; top-edge swipe reveals toolbar; sleep preserves session."
WAS_ASLEEP=0
WAKE_GRACE=0
while [ ! -f "$STATE/stop" ]; do
  kill -0 "$GESTURES" 2>/dev/null || { log 'Gesture handler exited; restoring toolbar.'; break; }
  if [ -n "$CHROMIUM_POLICY" ]; then
    kill -0 "$CHROMIUM_POLICY" 2>/dev/null || { log 'Chromium display policy exited; restoring toolbar.'; break; }
  fi
  POWER_STATE=$(lipc-get-prop com.lab126.powerd state 2>/dev/null)
  if [ "$POWER_STATE" != active ]; then
    : > "$STATE/suspended"
    WAS_ASLEEP=1
    sleep 1
    continue
  fi
  if [ "$WAS_ASLEEP" -eq 1 ]; then
    WAS_ASLEEP=0; WAKE_GRACE=5
    wm -i -r "$WINDOW" -T "$FULL" || break
    rm -f "$STATE/suspended"
    log 'Wake: fullscreen restored without navigation.'
  fi
  ACTIVE=$(lipc-get-prop com.lab126.appmgrd activeApp 2>/dev/null)
  if [ "$ACTIVE" != com.lab126.browser ]; then
    [ "$WAKE_GRACE" -gt 0 ] || break
    WAKE_GRACE=$((WAKE_GRACE - 1))
  else
    WAKE_GRACE=0
  fi
  CURRENT=$(wm -l | awk -v id="$WINDOW" '$1 == id { print $NF; exit }')
  [ "$CURRENT" = "$FULL" ] || [ "$CURRENT" = "$ORIGINAL" ] || break
  sleep 1
done
