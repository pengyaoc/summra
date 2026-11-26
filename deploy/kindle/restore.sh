#!/bin/sh
unset LD_LIBRARY_PATH
export DISPLAY=:0
# Newer Kindle firmware uses armhf; KOReader can still bundle a soft-float
# wmctrl whose ELF loader no longer exists. Keep this narrow fallback local to
# Distill rather than replacing KOReader binaries or system libraries.
if [ "${1:-}" = '--wmctrl' ]; then
  shift
  if [ "$#" -eq 1 ] && [ "$1" = '-l' ]; then :
  elif [ "$#" -eq 5 ] && [ "$1" = '-i' ] && [ "$2" = '-r' ] && [ "$4" = '-T' ]; then :
  else exit 1; fi
  exec /mnt/us/koreader/luajit - "$@" <<'LUA'
local ffi = require('ffi')
ffi.cdef[[
typedef struct _XDisplay Display;
Display *XOpenDisplay(const char *);
int XCloseDisplay(Display *);
unsigned long XInternAtom(Display *, const char *, int);
int XChangeProperty(Display *, unsigned long, unsigned long, unsigned long, int, int, const unsigned char *, int);
int XStoreName(Display *, unsigned long, const char *);
int XSync(Display *, int);
unsigned long XDefaultRootWindow(Display *);
int XQueryTree(Display *, unsigned long, unsigned long *, unsigned long *, unsigned long **, unsigned int *);
int XGetWindowProperty(Display *, unsigned long, unsigned long, long, long, int, unsigned long,
  unsigned long *, int *, unsigned long *, unsigned long *, unsigned char **);
int XFree(void *);
typedef int (*XErrorHandler)(Display *, void *);
XErrorHandler XSetErrorHandler(XErrorHandler);
]]
local x = ffi.load('X11')
local display = assert(x.XOpenDisplay(nil), 'Cannot open X display')
local name = x.XInternAtom(display, '_NET_WM_NAME', 0)
local utf8 = x.XInternAtom(display, 'UTF8_STRING', 0)
if arg[1] == '-l' then
    -- Chromium sets only _NET_WM_NAME, so xwininfo/WM_NAME miss its title.
    local handler = ffi.cast('XErrorHandler', function() return 0 end)
    x.XSetErrorHandler(handler)
    local root, parent = ffi.new('unsigned long[1]'), ffi.new('unsigned long[1]')
    local children, count = ffi.new('unsigned long *[1]'), ffi.new('unsigned int[1]')
    assert(x.XQueryTree(display, x.XDefaultRootWindow(display), root, parent, children, count) ~= 0)
    for i = 0, tonumber(count[0]) - 1 do
        local actual, format = ffi.new('unsigned long[1]'), ffi.new('int[1]')
        local length, rest, value = ffi.new('unsigned long[1]'), ffi.new('unsigned long[1]'), ffi.new('unsigned char *[1]')
        local window = children[0][i]
        local result = x.XGetWindowProperty(display, window, name, 0, 4096, 0, utf8,
            actual, format, length, rest, value)
        if result == 0 and value[0] ~= nil and format[0] == 8 then
            local title = ffi.string(value[0], length[0])
            if title:match('^L:') then io.write(string.format('0x%x 0 kindle %s\n', tonumber(window), title)) end
        end
        if value[0] ~= nil then x.XFree(value[0]) end
    end
    if children[0] ~= nil then x.XFree(children[0]) end
else
    local window, title = tonumber(arg[3]), arg[5]
    assert(window and window > 0 and title, 'Invalid window/title')
    x.XChangeProperty(display, window, name, utf8, 8, 0, title, #title)
    x.XStoreName(display, window, title)
end
x.XSync(display, 0)
x.XCloseDisplay(display)
LUA
fi
STATE=/tmp/distill-native-fullscreen
WM=/mnt/us/koreader/wmctrl
wm() {
  if [ "$WM_FALLBACK" -eq 1 ]; then /bin/sh "$0" --wmctrl "$@"
  else "$WM" "$@"; fi
}
[ -d "$STATE" ] || exit 0
WM_FALLBACK=0
"$WM" -m >/dev/null 2>&1 || WM_FALLBACK=1
TOKEN=$(cat "$STATE/token" 2>/dev/null) || exit 1
[ -z "${1:-}" ] || [ "$1" = "$TOKEN" ] || exit 0
WINDOW=$(cat "$STATE/window" 2>/dev/null) || exit 1
ORIGINAL=$(cat "$STATE/original" 2>/dev/null) || exit 1
FULL=$(cat "$STATE/full" 2>/dev/null) || exit 1
case "$WINDOW" in 0x*[!0-9a-fA-Fx]*) exit 1;; 0x*) ;; *) exit 1;; esac
case "$ORIGINAL" in L:A_N:application_PC:TS_ID:com.lab126.browser|L:A_N:application_*_PC:TS_ID:com.lab126.browser|L:A_N:application_PC:TS_ID:com.lab126.browser_WT:true) ;; *) exit 1;; esac
CURRENT=$(wm -l | awk -v id="$WINDOW" '$1 == id { print $NF; exit }')
if [ "$CURRENT" = "$FULL" ]; then
  wm -i -r "$WINDOW" -T "$ORIGINAL" || exit 1
fi
: > "$STATE/stop"
