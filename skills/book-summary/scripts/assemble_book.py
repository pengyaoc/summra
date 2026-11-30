#!/usr/bin/env python3
"""
assemble_book.py — turn the Phase 3 chunk markdown into a Distill book folder.

Writes <out>/book.json (Distill format 1) next to the images already saved in
<out>/images/, then validates it with Distill's own validator
(distill.book_format.validate_book) so the format has one source of truth.
Run it with the Distill repo's venv python so that import works:

    cd /Users/pengyao/Documents/dev/summra && venv/bin/python \
      skills/book-summary/scripts/assemble_book.py \
      --out <scratchpad>/<slug> --slug <slug> --title "<bare cover title>" \
      --author "<author>" --lang en --cover images/cover.jpg \
      --category "History & biography" [--category "..."] \
      --overview overview.md --sources sources.md [--images images.json] \
      chunk_A.md chunk_B.md ...

Chunk contract (SKILL.md Phase 3), parsed in file order:

    ## Part Title            opens a part; omit everywhere if the book has no parts
    Intro prose              text between '## ' and the first '### ' becomes a
                             chapter titled "<Part Title> — Introduction"
    ### Chapter heading      chapter title, used verbatim (must match chapter-map.json)
    prose ...                blank-line paragraphs -> p
    #### Sub-heading         -> h
    - item                   run of '- ' lines -> ul (anywhere, incl. mid-prose)
    1. item                  run of >=2 'N. ' lines -> ol (a lone 'N. ' line stays a p,
                             since "1789. The Revolution began..." is prose)
    | a | b |                pipe table (header, |---| separator, rows) -> table
    > quoted text            -> quote
    ![caption](images/x.jpg) a line on its own -> image
    **Key points:**          (or **要点：**) then '- ' lines -> keypoints

A chunk file without a '## ' heading continues the previous part (or a
null-titled part when the book has no parts). overview.md and sources.md use
the same block syntax with no '##'/'###' headings ('#### ' for sub-headings).

--images is optional: {"<chapter title>": [{"src": "images/x.jpg", "caption": "..."}]}.
Each listed image goes after that chapter's first paragraph, for chapters whose
image was not placed inline with ![...](...).

Inline markup allowed by Distill: **bold** and *italic* only. Markdown links
are reduced to their text here; raw HTML and ```mermaid blocks are errors.
"""
import argparse
import json
import re
import sys
from pathlib import Path

DEFAULT_REPO = "/Users/pengyao/Documents/dev/summra"
# Distill's library filter categories (as of 2026-10-25). Pick 1-2 per book.
KNOWN_CATEGORIES = ["Personal growth", "Business & leadership", "Money & investing",
                    "History & biography", "Science & technology", "Society & economics",
                    "Psychology & philosophy", "Nature & climate"]

NUM_ITEM_RE = re.compile(r"^\d+(?:[–-]\d+)?\.\s+(.*)$")
TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}.*\|")
IMAGE_RE = re.compile(r"^!\[(.*)\]\((images/[^)\s]+)\)$")
LINK_RE = re.compile(r"(?<!!)\[([^\]]+)\]\([^)]*\)")
KP_LABEL_RE = re.compile(r"^\*\*\s*(?:Key [Pp]oints|要点)\s*[:：]\s*\*\*$")
CJK_RE = re.compile(r"[一-鿿]")


class ChunkError(ValueError):
    pass


def inline(text):
    return LINK_RE.sub(r"\1", text.strip())


def join_lines(lines):
    """Join wrapped lines; no space between two CJK characters."""
    out = ""
    for line in (l.strip() for l in lines if l.strip()):
        if out and not (CJK_RE.match(out[-1]) and CJK_RE.match(line[0])):
            out += " "
        out += line
    return inline(out)


def table_cells(line):
    return [inline(c) for c in line.strip().strip("|").split("|")]


def parse_blocks(text, where="text"):
    """Markdown body -> list of Distill blocks."""
    blocks = []
    para, items, raw_items = [], [], []
    list_type = None
    kp_pending = False

    def flush_para():
        if para:
            blocks.append({"type": "p", "text": join_lines(para)})
            para.clear()

    def flush_list():
        nonlocal list_type, kp_pending
        if items:
            if kp_pending and list_type == "ul":
                blocks.append({"type": "keypoints", "items": list(items)})
                kp_pending = False
            elif list_type == "ol" and len(items) < 2:
                blocks.append({"type": "p", "text": inline(raw_items[0])})
            else:
                blocks.append({"type": list_type, "items": list(items)})
        items.clear()
        raw_items.clear()
        list_type = None

    def flush():
        flush_para()
        flush_list()

    lines = text.strip("\n").split("\n")
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("```"):
            raise ChunkError(f"{where}: fenced block ({line}) has no Distill equivalent; use a list or table")
        if not line:
            flush()
        elif KP_LABEL_RE.match(line):
            flush()
            kp_pending = True
        elif line.startswith("- ") or line.startswith("* "):
            flush_para()
            if list_type == "ol":
                flush_list()
            list_type = "ul"
            items.append(inline(line[2:]))
            raw_items.append(line)
        elif NUM_ITEM_RE.match(line):
            flush_para()
            if list_type == "ul":
                flush_list()
            list_type = "ol"
            items.append(inline(NUM_ITEM_RE.match(line).group(1)))
            raw_items.append(line)
        elif "|" in line and i + 1 < len(lines) and TABLE_SEP_RE.match(lines[i + 1].strip()):
            flush()
            header = table_cells(line)
            rows = []
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(table_cells(lines[i]))
                i += 1
            blocks.append({"type": "table", "header": header, "rows": rows})
            continue
        elif IMAGE_RE.match(line):
            flush()
            caption, src = IMAGE_RE.match(line).groups()
            blocks.append({"type": "image", "src": src, "caption": inline(caption) or None})
        elif line.startswith("#### "):
            flush()
            blocks.append({"type": "h", "text": inline(line[5:])})
        elif line.startswith(">"):
            flush()
            quote = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quote.append(lines[i].strip()[1:])
                i += 1
            blocks.append({"type": "quote", "text": join_lines(quote)})
            continue
        elif line.startswith("#"):
            raise ChunkError(f"{where}: unexpected heading {line[:60]!r} (use ## part, ### chapter, #### sub-heading)")
        else:
            flush_list()
            para.append(line)
        i += 1
    flush()
    if kp_pending:
        raise ChunkError(f"{where}: key-points label with no '- ' list after it")
    return blocks


def parse_chunks(paths):
    """Chunk files -> Distill parts list."""
    parts = []
    for path in paths:
        text = Path(path).read_text(encoding="utf-8")
        for section in re.split(r"\n(?=##\s)", "\n" + text):
            if not section.strip():
                continue
            if section.lstrip("\n").startswith("## "):
                section = section.lstrip("\n")
                nl = section.find("\n")
                title = (section[3:nl] if nl != -1 else section[3:]).strip()
                parts.append({"title": title, "chapters": []})
                section = section[nl + 1:] if nl != -1 else ""
            elif not parts:
                parts.append({"title": None, "chapters": []})
            part = parts[-1]
            pieces = re.split(r"\n(?=###\s)", "\n" + section)
            intro = pieces[0]
            if intro.strip():
                if part["title"] is None:
                    raise ChunkError(f"{path}: prose before the first ### chapter, outside any ## part")
                part["chapters"].append({"title": f"{part['title']} — Introduction",
                                         "blocks": parse_blocks(intro, f"{path} intro")})
            for piece in pieces[1:]:
                piece = piece.lstrip("\n")
                nl = piece.find("\n")
                heading = (piece[4:nl] if nl != -1 else piece[4:]).strip()
                body = piece[nl + 1:] if nl != -1 else ""
                part["chapters"].append({"title": inline(heading),
                                         "blocks": parse_blocks(body, f"{path} / {heading}")})
    return parts


def place_images(parts, mapping):
    """Insert mapped images after each chapter's first paragraph. Returns unmatched titles."""
    chapters = {c["title"]: c for p in parts for c in p["chapters"]}
    unmatched = []
    for title, images in mapping.items():
        chapter = chapters.get(title)
        if chapter is None:
            unmatched.append(title)
            continue
        blocks = chapter["blocks"]
        at = next((i + 1 for i, b in enumerate(blocks) if b["type"] == "p"), 0)
        new = [{"type": "image", "src": im["src"], "caption": im.get("caption") or None} for im in images]
        blocks[at:at] = new
    return unmatched


def load_validator(repo):
    sys.path.insert(0, str(repo))
    try:
        from distill.book_format import validate_book
    except ImportError as exc:
        sys.exit(f"Cannot import distill.book_format from {repo} ({exc}).\n"
                 f"Run this script with that repo's venv python, or pass --distill-repo.")
    return validate_book


def main():
    ap = argparse.ArgumentParser(description="Assemble book-summary chunk markdown into a Distill book.json.")
    ap.add_argument("chunks", nargs="+", help="chunk markdown files, in book order")
    ap.add_argument("--out", required=True, type=Path, help="book folder (images/ already inside it)")
    ap.add_argument("--slug", required=True)
    ap.add_argument("--title", required=True, help="bare cover title, nothing appended")
    ap.add_argument("--author", required=True)
    ap.add_argument("--lang", required=True, help="two-letter code: en, zh, ...")
    ap.add_argument("--cover", help="images/cover.jpg (or .png)")
    ap.add_argument("--category", action="append", default=[], dest="categories",
                    help="library category, 1-2 of KNOWN_CATEGORIES (repeat the flag)")
    ap.add_argument("--overview", required=True, type=Path, help="overview markdown")
    ap.add_argument("--sources", required=True, type=Path, help="sources markdown")
    ap.add_argument("--images", type=Path, help="optional {chapter title: [{src, caption}]} JSON")
    ap.add_argument("--distill-repo", default=DEFAULT_REPO, type=Path)
    args = ap.parse_args()

    if not 1 <= len(args.categories) <= 2:
        sys.exit(f"Give 1-2 --category values from: {KNOWN_CATEGORIES}")
    new = [c for c in args.categories if c not in KNOWN_CATEGORIES]
    if new:
        print(f"Note: new category {new}; existing ones are {KNOWN_CATEGORIES}")
    validate_book = load_validator(args.distill_repo)
    try:
        parts = parse_chunks(args.chunks)
        overview = parse_blocks(args.overview.read_text(encoding="utf-8"), "overview")
        sources = parse_blocks(args.sources.read_text(encoding="utf-8"), "sources")
    except ChunkError as exc:
        sys.exit(f"Parse error: {exc}")
    if not sources:
        sys.exit("sources.md is empty; it must at least state edition, method and part-grouping provenance")

    if args.images:
        unmatched = place_images(parts, json.loads(args.images.read_text(encoding="utf-8")))
        if unmatched:
            sys.exit(f"--images titles not found among chapters: {unmatched}")

    titles = [c["title"] for p in parts for c in p["chapters"]]
    dupes = sorted({t for t in titles if titles.count(t) > 1})
    if dupes:
        sys.exit(f"Duplicate chapter titles: {dupes}")

    book = {"format": 1, "slug": args.slug, "title": args.title, "author": args.author,
            "lang": args.lang, "cover": args.cover, "categories": args.categories, "overview": overview,
            "parts": parts, "sources": sources}
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "book.json").write_text(json.dumps(book, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    errors = validate_book(book, args.out)
    n_kp = sum(1 for p in parts for c in p["chapters"] if any(b["type"] == "keypoints" for b in c["blocks"]))
    print(f"Wrote {args.out / 'book.json'}: {len(parts)} part(s), {len(titles)} chapter(s), "
          f"{n_kp} with key points")
    if errors:
        print("Invalid book:")
        for e in errors:
            print(f"  {e}")
        sys.exit(1)
    print("Valid Distill book.")


if __name__ == "__main__":
    main()
