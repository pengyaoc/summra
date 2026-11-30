#!/usr/bin/env python3
"""
extract_figures.py — pull a book's own figures out of its EPUB or PDF and map
each one to its chapter (SKILL.md Phase 5, step one).

    cd /Users/pengyao/Documents/dev/summra && venv/bin/python \
      skills/book-summary/scripts/extract_figures.py book.epub \
      --map <scratchpad>/chapter-map.json --out <scratchpad>/<slug>

MOBI/AZW3: convert to EPUB first (ebook-convert). Needs Pillow (the summra
venv has it) and, for PDFs, poppler's pdfimages.

Each chapter-map chapter says where it starts in the source:

    EPUB  "start": "OEBPS/text/part1.xhtml#filepos12345"   zip path of the spine
          file, plus the chapter heading's id/name anchor when the file holds
          more than one chapter
    PDF   "pages": [first, last]                             PDF page numbers, 1-based

Writes:
  <out>/images/fig-<NN>-<k>.jpg|png  converted candidates: JPEG (max 1200 px) for
                                     photos, PNG (max 1400 px) for line art
  <out>/figures.json                 per chapter: src, source path, alt, and the
                                     text just before/after the figure (for
                                     placement and grounding the caption);
                                     skipped images with the reason; and
                                     need_online, the chapters with no figure
  chapter-map.json                   each chapter gains "figures": <count>

Skips the cover, images under --min-bytes or 100 px on a side, images used 3+
times (ornaments), SVGs (rasterize by hand) and images outside every chapter.
It does not choose or caption: pick 1-2 per chapter from figures.json, write
the captions, and source an online image for every chapter in need_online.
"""
import argparse
import html
import io
import json
import posixpath
import re
import subprocess
import sys
import tempfile
import zipfile
from collections import Counter
from pathlib import Path
from urllib.parse import unquote

from PIL import Image

MIN_SIDE = 100
REPEAT_LIMIT = 3
CONTEXT_CHARS = 200
RASTER_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff", ".webp"}

IMG_RE = re.compile(r"<img\b[^>]*?\bsrc\s*=\s*[\"']([^\"']+)[\"'][^>]*>"
                    r"|<image\b[^>]*?\b(?:xlink:)?href\s*=\s*[\"']([^\"']+)[\"'][^>]*>", re.I | re.S)
ALT_RE = re.compile(r"\balt\s*=\s*[\"']([^\"']*)[\"']", re.I)
TAG_RE = re.compile(r"<[^>]+>")


def fail(msg):
    sys.exit(f"extract_figures: {msg}")


def plain(fragment):
    return re.sub(r"\s+", " ", html.unescape(TAG_RE.sub(" ", fragment))).strip()


def save_web_image(data, dest_stem):
    """Write `data` as JPEG (photos) or PNG (≤256 colours); returns the file name."""
    with Image.open(io.BytesIO(data)) as im:
        im.load()
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            rgba = im.convert("RGBA")
            im = Image.new("RGB", rgba.size, (255, 255, 255))
            im.paste(rgba, mask=rgba.getchannel("A"))
        else:
            im = im.convert("RGB")
        if im.getcolors(256) is None:
            im.thumbnail((1200, 1200))
            name = dest_stem.name + ".jpg"
            im.save(dest_stem.with_name(name), "JPEG", quality=75, optimize=True)
        else:
            im.thumbnail((1400, 1400))
            name = dest_stem.name + ".png"
            im.save(dest_stem.with_name(name), "PNG", optimize=True)
    return name


def too_small(data, min_bytes):
    if len(data) < min_bytes:
        return True
    with Image.open(io.BytesIO(data)) as im:
        return min(im.size) < MIN_SIDE


# --- EPUB ---------------------------------------------------------------------

def epub_occurrences(zf):
    """(spine docs in order, cover zip path or None, image occurrences in reading order)."""
    container = zf.read("META-INF/container.xml").decode("utf-8", "replace")
    opf_path = re.search(r"full-path\s*=\s*[\"']([^\"']+)", container).group(1)
    opf = zf.read(opf_path).decode("utf-8", "replace")
    base = posixpath.dirname(opf_path)

    manifest = {}
    cover = None
    for item in re.finditer(r"<item\b[^>]*>", opf, re.I):
        tag = item.group(0)
        iid = re.search(r"\bid\s*=\s*[\"']([^\"']+)", tag)
        href = re.search(r"\bhref\s*=\s*[\"']([^\"']+)", tag)
        if not (iid and href):
            continue
        path = posixpath.normpath(posixpath.join(base, unquote(href.group(1))))
        manifest[iid.group(1)] = path
        if re.search(r"properties\s*=\s*[\"'][^\"']*cover-image", tag):
            cover = path
    meta = re.search(r"<meta\b[^>]*name\s*=\s*[\"']cover[\"'][^>]*>", opf, re.I)
    if cover is None and meta:
        content = re.search(r"content\s*=\s*[\"']([^\"']+)", meta.group(0))
        cover = manifest.get(content.group(1)) if content else None

    spine = [manifest[i] for i in re.findall(r"<itemref\b[^>]*idref\s*=\s*[\"']([^\"']+)", opf) if i in manifest]
    texts = {doc: zf.read(doc).decode("utf-8", "replace") for doc in spine}

    occurrences = []
    for si, doc in enumerate(spine):
        raw = texts[doc]
        for m in IMG_RE.finditer(raw):
            src = posixpath.normpath(posixpath.join(posixpath.dirname(doc), unquote(m.group(1) or m.group(2))))
            alt = ALT_RE.search(m.group(0))
            occurrences.append({
                "pos": (si, m.start()), "from": src, "alt": html.unescape(alt.group(1)) if alt else "",
                "before": plain(raw[max(0, m.start() - 3000):m.start()])[-CONTEXT_CHARS:],
                "after": plain(raw[m.end():m.end() + 3000])[:CONTEXT_CHARS],
            })
    return spine, texts, cover, occurrences


def epub_starts(chapters, spine, texts):
    starts, errors = [], []
    for ch in chapters:
        start = ch.get("start")
        if not start:
            errors.append(f'"{ch["title"]}": no "start" (spine file, plus #anchor if the file holds several chapters)')
            continue
        doc, _, frag = start.partition("#")
        if doc not in texts:
            errors.append(f'"{ch["title"]}": start file {doc} is not in the spine')
            continue
        offset = 0
        if frag:
            m = re.search(r"\b(?:id|name)\s*=\s*[\"']" + re.escape(frag) + r"[\"']", texts[doc])
            if not m:
                errors.append(f'"{ch["title"]}": anchor #{frag} not found in {doc}')
                continue
            offset = m.start()
        starts.append(((spine.index(doc), offset), ch["title"]))
    if errors:
        fail("chapter map problems:\n  " + "\n  ".join(errors))
    return sorted(starts)


def extract_epub(book, chapters, min_bytes):
    """Yields (chapter title or None, occurrence, image bytes or None, skip reason or None)."""
    with zipfile.ZipFile(book) as zf:
        spine, texts, cover, occurrences = epub_occurrences(zf)
        starts = epub_starts(chapters, spine, texts)
        uses = Counter(o["from"] for o in occurrences)
        names = set(zf.namelist())
        if cover:
            yield None, {"from": cover}, None, "cover"
        for occ in occurrences:
            title = next((t for pos, t in reversed(starts) if pos <= occ["pos"]), None)
            src = occ.pop("from")
            occ.pop("pos")
            occ = {"from": src, **occ}
            if src == cover:
                continue
            if src not in names:
                yield None, occ, None, "missing from the EPUB"
            elif posixpath.splitext(src)[1].lower() not in RASTER_EXTS:
                yield None, occ, None, "not a raster image (rasterize by hand)"
            elif uses[src] >= REPEAT_LIMIT:
                yield None, occ, None, f"repeated {uses[src]} times"
            elif title is None:
                yield None, occ, None, "before first chapter"
            else:
                data = zf.read(src)
                yield (None, occ, None, "too small") if too_small(data, min_bytes) else (title, occ, data, None)


# --- PDF ----------------------------------------------------------------------

def extract_pdf(book, chapters, min_bytes):
    missing = [c["title"] for c in chapters if not (isinstance(c.get("pages"), list) and len(c["pages"]) == 2)]
    if missing:
        fail('chapters without "pages": [first, last]: ' + "; ".join(missing))
    listing = subprocess.run(["pdfimages", "-list", str(book)], capture_output=True, text=True, check=True).stdout
    rows = []
    for line in listing.splitlines()[2:]:
        f = line.split()
        if len(f) >= 12 and f[2] == "image":
            rows.append({"page": int(f[0]), "num": int(f[1]), "object": f[10]})
    uses = Counter(r["object"] for r in rows)
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["pdfimages", "-j", "-png", "-p", str(book), f"{tmp}/img"], check=True)
        files = {int(p.stem.split("-")[2]): p for p in Path(tmp).iterdir()}
        for r in rows:
            occ = {"from": f"page {r['page']}", "image": r["num"]}
            title = next((c["title"] for c in chapters if c["pages"][0] <= r["page"] <= c["pages"][1]), None)
            if uses[r["object"]] >= REPEAT_LIMIT:
                yield None, occ, None, f"repeated {uses[r['object']]} times"
            elif title is None:
                yield None, occ, None, "outside every chapter"
            else:
                data = files[r["num"]].read_bytes()
                yield (None, occ, None, "too small") if too_small(data, min_bytes) else (title, occ, data, None)


def main():
    ap = argparse.ArgumentParser(description="Extract a book's own figures (EPUB or PDF), mapped to chapters.")
    ap.add_argument("book", help="the book's EPUB or PDF")
    ap.add_argument("--map", required=True, help="chapter-map.json with each chapter's start (EPUB) or pages (PDF)")
    ap.add_argument("--out", required=True, help="the Distill book folder; images go in <out>/images")
    ap.add_argument("--min-bytes", type=int, default=10000, help="skip images smaller than this (icons, rules)")
    args = ap.parse_args()

    book, map_path, out = Path(args.book), Path(args.map), Path(args.out)
    cmap = json.loads(map_path.read_text(encoding="utf-8"))
    chapters = cmap["chapters"]
    kind = book.suffix.lower()
    if kind == ".epub":
        found = extract_epub(book, chapters, args.min_bytes)
    elif kind == ".pdf":
        found = extract_pdf(book, chapters, args.min_bytes)
    else:
        fail(f"{book.name}: give an EPUB or PDF (convert MOBI/AZW3 with ebook-convert first)")

    (out / "images").mkdir(parents=True, exist_ok=True)
    index = {c["title"]: i for i, c in enumerate(chapters, 1)}
    figures = {c["title"]: [] for c in chapters}
    skipped, seen = [], set()
    for title, occ, data, reason in found:
        if reason:
            key = (occ["from"], occ.get("image"))
            if key not in seen:
                seen.add(key)
                skipped.append({"from": occ["from"], "reason": reason})
            continue
        if any(f["from"] == occ["from"] and f.get("image") == occ.get("image") for f in figures[title]):
            continue
        stem = out / "images" / f"fig-{index[title]:02d}-{len(figures[title]) + 1}"
        figures[title].append({"src": "images/" + save_web_image(data, stem), **occ})

    need_online = [t for t, figs in figures.items() if not figs]
    report = {"chapters": [{"title": t, "figures": figs} for t, figs in figures.items()],
              "need_online": need_online, "skipped": skipped}
    (out / "figures.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for ch in chapters:
        ch["figures"] = len(figures[ch["title"]])
    map_path.write_text(json.dumps(cmap, ensure_ascii=False, indent=2), encoding="utf-8")

    for t, figs in figures.items():
        print(f"  {len(figs):>3}  {t}")
    print(f"\nSkipped {len(skipped)} image(s); reasons in {out / 'figures.json'}")
    if need_online:
        print(f"Need an online image ({len(need_online)}): " + "; ".join(need_online))
    else:
        print("Every chapter has a figure from the book.")


if __name__ == "__main__":
    main()
