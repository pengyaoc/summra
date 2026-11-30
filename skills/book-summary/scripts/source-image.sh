#!/bin/bash
# Image-sourcing helper, owned by the book-summary skill (any skill that needs to source images may use it).
# Two free/openly-licensed sources:
#   - Wikimedia Commons  (search / info)          -> best for historical, biographical, maps, artworks, PD scans
#   - Openverse          (openverse-search / openverse-info) -> ~800M+ CC/PD images aggregated across Flickr,
#                                                              museums, Commons, etc.; better for modern real-world photos
#
# Rate-limit safe: every call sleeps first and sends an explicit User-Agent. Commons throttles much more
# aggressively on requests without a UA; Openverse allows anonymous use at 20/min (200/day).
#
# IMPORTANT: do not fan this script out across multiple parallel/background agents — both APIs rate-limit
# by source IP/UA in aggregate, so N agents each pacing their own calls still collectively blow through the
# limit the moment they run concurrently. Call this sequentially, one search+info pair at a time, even
# across a large image-sourcing job.
#
# Usage:
#   source-image.sh search "Great Pyramid of Giza"
#       -> lists candidate Commons "File:..." titles
#   source-image.sh info "Great_Pyramid_of_Giza.jpg"
#       -> prints direct image URL, license, artist for one Commons file title
#   source-image.sh openverse-search "1960s San Francisco street"
#       -> lists candidate Openverse results (id, title, license, source)
#   source-image.sh openverse-info "<openverse-id>"
#       -> prints direct image URL, license, creator, attribution, landing page for one Openverse id
#   source-image.sh download "<thumb_1200 url>" out/img.jpg
#       -> paced download of ONE image to a file. ALWAYS pass the thumb_1200 / thumbnail URL
#          from `info` (~1000-1200px), NEVER the multi-MB full_url. Detects HTTP 429 / HTML
#          error bodies and reports them instead of silently writing a 2 KB error page.
#
# Always run an `info` / `openverse-info` on your chosen candidate before embedding it — a search result
# alone does not confirm the file still exists or is safely licensed.
#
# RATE LIMITING — read before a large image job:
#   * upload.wikimedia.org returns HTTP 429 on rapid-fire downloads and its 429 is IP-WIDE and
#     STICKY (persists ~30-60 min). If you see it, STOP all upload.wikimedia.org requests
#     immediately — continuing to hammer only sustains the block. Downloading multi-MB originals
#     is the fastest way to trip it; always download thumbnails.
#   * If Commons blocks you mid-job, switch hosts (both are separate, un-throttled, public-domain):
#       - Library of Congress:  https://www.loc.gov/pictures/search/?q=<terms>&fo=json
#           -> results[].image.full is a direct https://tile.loc.gov/.../<id>r.jpg URL.
#           (or https://www.loc.gov/item/<lccn>/?fo=json -> item.image_url, take the ...r.jpg entry)
#       - The Met (open access): https://collectionapi.metmuseum.org/public/collection/v1/search?q=<terms>&hasImages=true
#           -> objectIDs -> .../objects/<id> -> primaryImage (only if isPublicDomain is true).
#     Credit the image to LOC / The Met accordingly (not Commons).

set -euo pipefail
CMD="${1:-}"
QUERY="${2:-}"
OUT="${3:-}"

if [ -z "$CMD" ] || [ -z "$QUERY" ]; then
  echo "Usage: $0 search \"<query>\"  |  $0 info \"<File title, with or without 'File:'>\"" >&2
  echo "       $0 openverse-search \"<query>\"  |  $0 openverse-info \"<openverse-id>\"" >&2
  echo "       $0 download \"<thumb_1200 url>\" <out_path>" >&2
  exit 1
fi
if [ "$CMD" = "download" ] && [ -z "$OUT" ]; then
  echo "Usage: $0 download \"<thumb_1200 url>\" <out_path>  (pass the thumb URL, not full_url)" >&2
  exit 1
fi

sleep 4  # pace requests; Commons returns HTTP 429 on rapid-fire calls, Openverse caps anon at 20/min
UA="book-summary-skill/1.0 (personal/research use; contact: none)"

# Openverse search is restricted to curated, high-quality providers (museums, institutions, agencies),
# skipping the mixed-quality Flickr / iNaturalist firehoses. Edit this list to widen/narrow the pool;
# see `source-image.sh` stats or https://api.openverse.org/v1/images/stats/?format=json for source names.
OV_SOURCES="wikimedia,met,smithsonian_national_museum_of_natural_history,nasa,europeana,rawpixel"

case "$CMD" in
  search)
    curl -s -H "User-Agent: $UA" -G "https://commons.wikimedia.org/w/api.php" \
      --data-urlencode "action=query" \
      --data-urlencode "list=search" \
      --data-urlencode "srsearch=$QUERY" \
      --data-urlencode "srnamespace=6" \
      --data-urlencode "format=json" \
      --data-urlencode "srlimit=8" \
    | python3 -c "
import json, sys
d = json.load(sys.stdin)
results = d.get('query', {}).get('search', [])
if not results:
    print('(no results)')
for r in results:
    print(r['title'])
"
    ;;
  info)
    TITLE="${QUERY#File:}"
    # IMPORTANT: pass TITLE to Python via the environment, never spliced into the
    # `python3 -c` source. A title containing an apostrophe ("Poor Richard's...",
    # "Franklin's...") or a double-quote would otherwise break the Python string
    # literal with a SyntaxError and the command would print NOTHING (not even
    # MISSING) — a silent failure that looks like "file not found".
    IMG_TITLE="$TITLE" curl -s -H "User-Agent: $UA" -G "https://commons.wikimedia.org/w/api.php" \
      --data-urlencode "action=query" \
      --data-urlencode "titles=File:${TITLE}" \
      --data-urlencode "prop=imageinfo" \
      --data-urlencode "iiprop=url|extmetadata" \
      --data-urlencode "iiurlwidth=1200" \
      --data-urlencode "format=json" \
    | IMG_TITLE="$TITLE" python3 -c "
import json, os, re, sys
title = os.environ.get('IMG_TITLE', '')
d = json.load(sys.stdin)
pages = d.get('query', {}).get('pages', {})
if not pages:
    print('MISSING — no page returned (check the exact title from search output)')
for _, v in pages.items():
    if 'missing' in v:
        print('MISSING — file does not exist, try a different title')
        continue
    ii = (v.get('imageinfo') or [{}])[0]
    meta = ii.get('extmetadata', {})
    print('full_url:', (ii.get('url') or '').split('?')[0])
    print('thumb_1200:', (ii.get('thumburl') or '').split('?')[0])
    print('license:', meta.get('LicenseShortName', {}).get('value'))
    artist_text = re.sub('<[^<]+?>', '', meta.get('Artist', {}).get('value', '')).strip()
    print('artist:', artist_text[:150])
    print('credit:', re.sub('<[^<]+?>', '', meta.get('Credit', {}).get('value', ''))[:150])
    print('description_url: https://commons.wikimedia.org/wiki/File:' + title.replace(' ', '_'))
"
    ;;
  openverse-search)
    curl -s -H "User-Agent: $UA" -G "https://api.openverse.org/v1/images/" \
      --data-urlencode "q=$QUERY" \
      --data-urlencode "source=$OV_SOURCES" \
      --data-urlencode "page_size=8" \
    | python3 -c "
import json, sys
d = json.load(sys.stdin)
results = d.get('results', [])
if not results:
    print('(no results)')
for r in results:
    print('id:', r.get('id'), '|', (r.get('title') or '(untitled)')[:70],
          '|', r.get('license'), (r.get('license_version') or ''),
          '| source:', r.get('source'))
"
    ;;
  openverse-info)
    ID="$QUERY"
    curl -s -H "User-Agent: $UA" "https://api.openverse.org/v1/images/${ID}/" \
    | python3 -c "
import json, sys
d = json.load(sys.stdin)
if 'url' not in d:
    print('MISSING — no image for that id, try a different candidate')
    sys.exit(0)
print('full_url:', (d.get('url') or '').split('?')[0])
print('thumbnail:', (d.get('thumbnail') or '').split('?')[0])
lic = (d.get('license') or '') + ' ' + (d.get('license_version') or '')
print('license:', lic.strip())
print('license_url:', d.get('license_url'))
print('creator:', (d.get('creator') or '')[:150])
print('attribution:', (d.get('attribution') or '')[:300])
print('description_url:', d.get('foreign_landing_url'))
"
    ;;
  download)
    # QUERY holds the image URL (pass the thumb_1200 / thumbnail from `info`), OUT the target path.
    if echo "$QUERY" | grep -qi 'upload\.wikimedia\.org' && ! echo "$QUERY" | grep -qi '/thumb/'; then
      echo "WARNING: this looks like a full-res Wikimedia original, not a thumbnail." >&2
      echo "         Downloading originals is the fastest way to trip a sticky IP-wide 429." >&2
      echo "         Prefer the thumb_1200 URL from 'info' (it contains '/thumb/…/1200px-…')." >&2
    fi
    code=$(curl -s -L -H "User-Agent: $UA" -o "$OUT" -w '%{http_code}' "$QUERY" || true)
    size=$(wc -c < "$OUT" 2>/dev/null | tr -d ' ' || echo 0)
    mime=$(file -b --mime-type "$OUT" 2>/dev/null || echo unknown)
    if [ "$code" = "429" ]; then
      echo "ERROR 429 Too Many Requests — the host is rate-limiting this IP." >&2
      echo "       STOP downloading from this host now; the block is sticky (~30-60 min on Wikimedia)." >&2
      echo "       Switch to a fallback host (LOC / The Met — see header) or wait it out with NO requests." >&2
      rm -f "$OUT"
      exit 2
    fi
    if [ "$code" != "200" ] || [ "$size" -lt 5000 ] || ! echo "$mime" | grep -qi '^image/'; then
      echo "ERROR: download did not yield a real image (http=$code, ${size} bytes, mime=$mime)." >&2
      echo "       Likely an error/HTML page — not written as a valid image. Check the URL." >&2
      rm -f "$OUT"
      exit 2
    fi
    echo "OK: $OUT (${size} bytes, $mime)"
    ;;
  *)
    echo "Unknown command: $CMD (expected 'search', 'info', 'download', 'openverse-search', or 'openverse-info')" >&2
    exit 1
    ;;
esac
