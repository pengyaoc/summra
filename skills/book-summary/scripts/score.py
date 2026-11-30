#!/usr/bin/env python3
"""
score.py — deterministic (script-tier) scorer for a book-summary Distill book.

Computes the countable RUBRIC.md dimensions from book.json so the LLM-as-judge
review agent never has to do arithmetic:

  Gate  chapter addressability  — every chapter-map chapter is its own book.json chapter
  D1    depth proportional to source (per-chapter word/CJK count vs. clamped target band)
  D2    no stub sections        (min chapter length in words-eq)
  D3    key-points blocks       (a `keypoints` block in every chapter)
  D6    image coverage          (an `image` block in every chapter)

It does NOT touch D4 (specificity), D5 (provenance honesty), or D7 (readability
judgment) — those are irreducibly semantic and stay with the judge. This script
checks FORM, not TRUTH. Green here is necessary, not sufficient.

Usage:
    score.py <folder>/book.json --map chapter-map.json          # human-readable scorecard
    score.py <folder>/book.json --map chapter-map.json --json   # machine-readable, for the review brief
    score.py <folder>/book.json                                 # no map: gate skipped, D1 uses floor/cap only

chapter-map.json — the real TOC + each chapter's source length (SKILL.md Phase 2).
Each title must equal the book.json chapter title (the chunk's '### ' heading);
matching ignores case, spacing and curly-vs-straight quotes:

    {"lang": "en", "chapters": [{"title": "1. …", "source_len": 4200, "lang": "zh"?}]}

source_len is in the chapter's native unit: words for English, CJK characters for Chinese.

Chapters not in the map (e.g. "<Part> — Introduction" chapters made from part intros)
are listed as unexpected and not scored.
"""
import argparse
import json
import re
import sys

# --- RUBRIC.md D1 bands (native unit per language) --------------------------
BANDS = {
    "en": {"ratio": 0.15, "floor": 600,  "cap": 1200},   # words
    "zh": {"ratio": 0.15, "floor": 950,  "cap": 1900},   # CJK characters
}
CJK_PER_WORD = 1.6           # RUBRIC equivalence: 1.6 CJK chars ≈ 1 word
# Soft over-cap tolerance: chasing small overages with micro-trims costs a
# rebuild+rescore per cycle for no reader-visible benefit (RUBRIC.md D1).
OVER_CAP_TOLERANCE = {"en": 100, "zh": 160}
STUB_WORDS_EQ = 100          # D2: any chapter below this scores 1
STUB_MID_WORDS_EQ = 150      # D2: min chapter at/above this scores 3
STUB_OK_WORDS_EQ = 250       # D2: every chapter at/above this scores 5

CJK_RE = re.compile(r"[㐀-䶿一-鿿豈-﫿]")
WORD_RE = re.compile(r"[A-Za-z0-9]+(?:'[A-Za-z]+)?")
KP_LABEL_RE = re.compile(r"^\*\*\s*(?:Key\s*points|要点)\s*[:：]\s*\*\*$", re.I)


def norm_title(t):
    t = t.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", t).strip().casefold()


def chapter_text(blocks):
    """Reader text of a chapter, excluding image captions (RUBRIC.md D1)."""
    out = []
    for b in blocks:
        t = b.get("type")
        if t in ("p", "h", "quote"):
            out.append(b.get("text", ""))
        elif t in ("ul", "ol", "keypoints"):
            out += b.get("items", [])
        elif t == "table":
            out += b.get("header", [])
            out += [c for row in b.get("rows", []) for c in row]
    return " ".join(out)


def keypoints_state(blocks):
    """'canonical' (keypoints block), 'legacy' (a **Key points:** p followed by a list), or None."""
    if any(b.get("type") == "keypoints" for b in blocks):
        return "canonical"
    for a, b in zip(blocks, blocks[1:]):
        if a.get("type") == "p" and KP_LABEL_RE.match(a.get("text", "").strip()) and b.get("type") in ("ul", "ol"):
            return "legacy"
    return None


def measure(text, lang):
    """Return (resolved_lang, native_count, words_eq)."""
    cjk = len(CJK_RE.findall(text))
    words = len(WORD_RE.findall(text))
    if lang not in BANDS:
        lang = "zh" if cjk > words else "en"
    if lang == "zh":
        return "zh", cjk, cjk / CJK_PER_WORD
    return "en", words, float(words)


def band_for(source_len, lang):
    b = BANDS[lang]
    if source_len is None:
        return b["floor"], b["cap"], None
    return b["floor"], b["cap"], max(b["floor"], min(b["cap"], b["ratio"] * source_len))


def d_band_share(share, table):
    for thresh, score in table:
        if share >= thresh:
            return score
    return 1


def analyze(book, cmap=None):
    book_chapters = [c for p in book.get("parts", []) for c in p.get("chapters", [])]
    by_title = {norm_title(c["title"]): c for c in book_chapters}

    if cmap is not None:
        default_lang = cmap.get("lang", book.get("lang"))
        wanted = [(ch["title"], ch.get("source_len"), ch.get("lang", default_lang)) for ch in cmap["chapters"]]
    else:
        wanted = [(c["title"], None, book.get("lang")) for c in book_chapters]

    rows, missing_gate = [], []
    for title, source_len, lang in wanted:
        ch = by_title.get(norm_title(title))
        if ch is None:
            missing_gate.append(title)
            rows.append({"title": title, "present": False})
            continue
        blocks = ch.get("blocks", [])
        rlang, native, words_eq = measure(chapter_text(blocks), lang)
        floor, cap, target = band_for(source_len, rlang)
        soft_cap = cap + OVER_CAP_TOLERANCE[rlang]
        kp = keypoints_state(blocks)
        rows.append({
            "title": ch["title"], "present": True, "lang": rlang,
            "native": native, "words_eq": round(words_eq),
            "floor": floor, "cap": cap, "target": round(target) if target is not None else None,
            "in_band": floor <= native <= soft_cap,
            "over_cap": native > soft_cap,
            "under_floor": native < floor,
            "stub": words_eq < STUB_WORDS_EQ,
            "kp": kp,
            "has_img": any(b.get("type") == "image" for b in blocks),
        })

    mapped = {norm_title(t) for t, _, _ in wanted}
    extra = [c["title"] for c in book_chapters if norm_title(c["title"]) not in mapped]
    scored = [r for r in rows if r["present"]]
    n = len(scored)

    def share(pred):
        return (sum(1 for r in scored if pred(r)) / n) if n else 0.0

    d1 = d_band_share(share(lambda r: r["in_band"]), [(0.90, 5), (0.75, 4), (0.60, 3), (0.40, 2)])

    # D2 by the weakest chapter: 5 if all >=250 words-eq, 3 if min >=150, 1 if any <100,
    # 2 for the unnamed [100, 150) gap.
    stubs = [r["title"] for r in scored if r["stub"]]
    min_eq = min((r["words_eq"] for r in scored), default=0)
    d2 = 1 if (stubs or not n) else 5 if min_eq >= STUB_OK_WORDS_EQ else 3 if min_eq >= STUB_MID_WORDS_EQ else 2

    # D3: 5 every chapter has a keypoints block; 3 present but some missing or in
    # non-canonical form (a "**Key points:**" paragraph + list); 1 absent everywhere.
    no_kp = [r["title"] for r in scored if r["kp"] is None]
    legacy_kp = [r["title"] for r in scored if r["kp"] == "legacy"]
    if n and not no_kp and not legacy_kp:
        d3 = 5
    elif n and len(no_kp) < n:
        d3 = 3
    else:
        d3 = 1

    no_img = [r["title"] for r in scored if not r["has_img"]]
    d6_share = share(lambda r: r["has_img"])
    d6 = d_band_share(d6_share, [(1.00, 5), (0.90, 4), (0.75, 3), (0.50, 2)])

    return {
        "chapters_expected": len(wanted),
        "chapters_present": n,
        "gate": {"pass": not missing_gate if cmap is not None else None,
                 "missing": missing_gate, "unexpected": extra},
        "D1": {"score": d1, "in_band_share": round(share(lambda r: r["in_band"]), 3),
               "over_cap": [r["title"] for r in scored if r["over_cap"]],
               "under_floor": [r["title"] for r in scored if r["under_floor"]]},
        "D2": {"score": d2, "min_words_eq": min_eq, "stub_chapters": stubs},
        "D3": {"score": d3, "missing_key_points": no_kp, "non_canonical_key_points": legacy_kp},
        "D6": {"score": d6, "coverage_share": round(d6_share, 3), "missing_image": no_img},
        "rows": rows,
    }


def fmt_list(items, limit=8):
    if not items:
        return "—"
    shown = "; ".join(items[:limit])
    return shown + (f" … (+{len(items) - limit} more)" if len(items) > limit else "")


def print_report(res):
    g = res["gate"]
    print(f"\nBook-summary scorecard  ({res['chapters_present']}/{res['chapters_expected']} chapters present)\n")
    gate = "n/a (no chapter map)" if g["pass"] is None else ("PASS" if g["pass"] else "FAIL")
    print(f"  GATE  addressability   {gate}")
    if g["missing"]:
        print(f"        missing from book.json: {fmt_list(g['missing'])}")
    if g["unexpected"] and g["pass"] is not None:
        print(f"        unexpected (in book, not in map): {fmt_list(g['unexpected'])}")

    d1, d2, d3, d6 = res["D1"], res["D2"], res["D3"], res["D6"]
    print(f"\n  D1    depth             {d1['score']}/5   ({d1['in_band_share']*100:.0f}% in band)")
    print(f"        over cap (padded):  {fmt_list(d1['over_cap'])}")
    print(f"        under floor (thin): {fmt_list(d1['under_floor'])}")
    print(f"  D2    no stubs          {d2['score']}/5   (shortest chapter {d2['min_words_eq']} words-eq)")
    print(f"        stubs (<{STUB_WORDS_EQ} words-eq): {fmt_list(d2['stub_chapters'])}")
    print(f"  D3    key-points blocks {d3['score']}/5")
    print(f"        missing:            {fmt_list(d3['missing_key_points'])}")
    if d3["non_canonical_key_points"]:
        print(f"        non-canonical (p label + list, not a keypoints block): "
              f"{len(d3['non_canonical_key_points'])} chapter(s)")
    print(f"  D6    image coverage    {d6['score']}/5   ({d6['coverage_share']*100:.0f}% of chapters)")
    print(f"        missing image:      {fmt_list(d6['missing_image'])}")
    print("\n  Not scored here (judge-only): D4 specificity, D5 provenance, D7 readability.\n")

    worst = [r for r in res["rows"] if r["present"] and (r["over_cap"] or r["under_floor"] or r["stub"])]
    if worst:
        print("  Out-of-band chapters:")
        for r in worst:
            flag = "OVER" if r["over_cap"] else ("STUB" if r["stub"] else "under")
            tgt = r["target"] if r["target"] is not None else "-"
            print(f"    {r['native']:>6} {r['lang']}  target {tgt:>5}  band {r['floor']}-{r['cap']}  {flag:<5}  {r['title'][:60]}")
        print()


def main():
    ap = argparse.ArgumentParser(description="Deterministic scorer for a book-summary book.json (RUBRIC.md gate/D1/D2/D3/D6).")
    ap.add_argument("book", help="Distill book.json")
    ap.add_argument("--map", help="chapter-map JSON (TOC + per-chapter source_len)")
    ap.add_argument("--json", action="store_true", help="emit machine-readable JSON (for the review-agent brief)")
    args = ap.parse_args()

    with open(args.book, encoding="utf-8") as f:
        book = json.load(f)
    cmap = None
    if args.map:
        with open(args.map, encoding="utf-8") as f:
            cmap = json.load(f)

    res = analyze(book, cmap)
    if args.json:
        res.pop("rows", None)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print_report(res)

    hard_fail = res["gate"]["pass"] is False or res["D3"]["score"] == 1 or res["D2"]["score"] == 1
    sys.exit(1 if hard_fail else 0)


if __name__ == "__main__":
    main()
