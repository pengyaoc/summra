# Book Summary Quality Rubric

Self-contained standard for `book-summary` books (a Distill `book.json`, assembled from the per-chunk markdown). Paste this file's contents (or its path, if the agent can read files) into every summarization subagent's brief and into the Rubric & Coherence Review agent's brief — both run without access to this conversation, so this document must stand alone.

## Gate — Chapter addressability (pass/fail)

Every source chapter (per the book's real table of contents) is its own chapter in `book.json` (its own `### ` heading in the chunk markdown), with a title matching `chapter-map.json`. A summary that only sections at the part level fails this gate regardless of how good the prose is.

This is checked against the book's TOC, not against the book's own chapter count — grouping several chapters under one part is fine as long as each chapter is still its own entry inside that part.

## D1 — Depth proportional to source (1-5)

Flat word targets are wrong: a 60-page chapter and an 8-page chapter do not deserve the same summary length. Target scales with the source chapter's own length, floored and capped:

```
target = clamp(0.15 × source_chapter_length, floor, cap)

English:  floor 600 words,      cap 1200 words
Chinese:  floor 950 CJK chars,  cap 1900 CJK chars
```

CJK-to-word equivalence: **1.6 characters ≈ 1 word.** (A Chinese chapter written to an English-shaped "400-800 words" instruction is a language bug, not a legitimate stylistic difference — Chinese summaries should carry equivalent substance to English ones.)

**`target` is a writing goal; the pass/fail bound is the band `[floor, cap]`.** Scoring (below) passes any chapter whose length is within `[floor, cap]` — for English that is the full `[600, 1200]`, *regardless of* the per-chapter `target` point. So a chapter whose `target` computes to 738 does **not** fail at 810 words; it only fails below 600 or above 1200. The `target` exists to guide the writer toward source-proportional depth, not to create a narrower pass window.

**A soft over-cap tolerance absorbs small overages: `[floor, cap + 100 words]` (`cap + 160 CJK chars` for Chinese) still counts in-band.** `scripts/score.py` applies this automatically — a chapter at cap 1200 reads as in-band up to 1300. This exists because a chapter landing 10-80 words over cap is not a real depth problem worth a rebuild-and-rescore cycle to shave off; chasing it with successive micro-trims (cutting a clause, rebuilding, rescoring, cutting another clause) costs more effort than it's worth and risks damaging the prose for no reader-visible benefit. Don't hand-count words to stay just under the raw cap while writing — write to the `target`, and only intervene post-hoc if `score.py` still reports a chapter as `over_cap` after the tolerance (i.e., more than ~100 words/160 CJK chars over), which signals a genuine padding problem rather than a rounding artifact.

**Aim above the floor, not at it.** The floor is a hard minimum a chapter *fails* below — writing to land exactly on it routinely undershoots once markup and trimming are accounted for, forcing a wasteful second expansion pass over the same source. Brief summarization agents to target `max(target, floor × 1.15)` (≈690 words / ≈1090 CJK chars for a floor-bound chapter) and to self-check before finishing: any chapter within ~15% of the floor should be deepened with more verbatim detail in that same pass.

**Worked examples:**
- English chapter, 4,000 words of source text → 0.15 × 4000 = 600 → floor applies → target 600 words.
- English chapter, 9,000 words of source text → 0.15 × 9000 = 1350 → cap applies → target 1200 words.
- Chinese chapter, source ~8,000 CJK chars → 0.15 × 8000 = 1200 → within band → target 1200 chars (≈750 word-eq).
- Chinese chapter, source ~15,000 CJK chars → 0.15 × 15000 = 2250 → cap applies → target 1900 chars.

Source chapter length is measured from the extracted chunk file for that chapter's page range (`wc -w` for Latin text, CJK character count for Chinese) — computed once in Phase 2 and carried into every downstream brief and check.

**The D1 word count excludes image captions and credits.** An `image` block's caption describes the image, not the chapter's substance, so `scripts/score.py` counts only the text blocks (`p`, `h`, lists, `quote`, `keypoints`, `table`). If you ever hand-roll this measurement, exclude captions the same way — otherwise adding required images can push an in-band chapter over its cap for reasons unrelated to its depth.

**Score** = share of chapters landing within their target band (floor ≤ length ≤ cap):

| score | chapters in band |
|---|---|
| 5 | ≥ 90% |
| 4 | 75-89% |
| 3 | 60-74% |
| 2 | 40-59% |
| 1 | < 40% |

Track over-cap and under-floor separately when reporting — they're different failure modes (padding vs. thinness) and want different fixes.

## D2 — No stub sections (1-5)

Catches a chapter that has an anchor and heading but essentially no content — worse than being merely thin, since it looks addressed but isn't.

| score | minimum section length (words-eq) |
|---|---|
| 5 | ≥ 250 |
| 3 | ≥ 150 |
| 1 | any section < 100 |

## D3 — Key-points blocks (1-5)

Every chapter must end with a key-points block — this is not optional. Use the canonical form below on every chapter, no exceptions.

| score | condition |
|---|---|
| 5 | every chapter has a `keypoints` block, no exceptions |
| 3 | present but non-canonical (a `**Key points:**` paragraph plus an ordinary list), or missing on some chapters |
| 1 | absent |

## D4 — Specificity (1-5)

Named people, dates, figures, and actual arguments and evidence — not topic-gesturing ("this chapter discusses X and its implications"). Judged qualitatively by reading ~3 sample chapters; not scriptable. A summary should teach the chapter's substance, not just name its topic.

This dimension also covers correctness of any arithmetic a chapter states as fact: an elapsed-time gap ("N years after X") or an age computed from two dates is a specific, checkable claim exactly like a name or a dollar figure — verify it against the two source dates involved rather than accepting a plausible-sounding number. A confidently wrong "five years" reads no differently from a correct one, so this needs an active check, not a read-through.

## D5 — Provenance (1-5)

Edition/translation actually used is stated, extraction method is noted, caveats about what wasn't independently verified are listed, and image and cover sources are named in `sources`.

## D6 — Image coverage (1-5)

Every chapter gets an image, no exceptions. "Prefer images that ship inside the book" (Phase 5) is a sourcing preference, not a coverage ceiling — a chapter the book doesn't illustrate still gets one, sourced from Commons/Openverse instead. Skipping a chapter because the book itself has nothing for it is exactly the gap this dimension catches.

Score = share of chapters with an image, counted against the book's real TOC (not the page's own figure count):

| score | chapters with an image |
|---|---|
| 5 | 100% |
| 4 | 90-99% |
| 3 | 75-89% |
| 2 | 50-74% |
| 1 | < 50% |

Exempt a chapter only if a genuine Commons-then-Openverse search came back empty — not because sourcing stopped once the book's own assets ran out. Report the specific chapters missing an image, not just a percentage.

## D7 — Readability & formatting (1-5)

A chapter hitting its D1 length target as one unbroken paragraph fails here even if every sentence is accurate (D4) — density without structure just trades "too short" for "too hard to scan." No fixed rule on paragraph count or length; score whether each chapter reaches for the structure its content calls for, without forcing structure onto genuinely narrative content:

- **Paragraph breaks** at real topic shifts.
- **Bullet or numbered lists** for anything enumerable in the source (named items, a sequence, a framework with named parts) — flattening an enumerable list into run-on prose is the single most common instance of this failure.
- **Markdown tables** for comparisons across several things on the same 2-4 attributes.
- **Short bolded lead-in labels** (`**Term:**`) before a sub-point, when a chapter covers several distinct sub-ideas back to back.

| score | condition |
|---|---|
| 5 | every chapter uses the structure its content calls for; no wall-of-text chapters, no structure forced onto narrative content |
| 3 | mixed — some chapters well-broken, others dense despite enumerable/comparable content that would read better structured |
| 1 | most/all chapters are one undifferentiated paragraph regardless of length or content shape |

Report the specific chapters that read as a wall of text and what structure they're missing — not just a score.

## Canonical form (use exactly this, every time)

- **Key-points block:** in the chunk markdown, a `**Key points:**` line (`**要点：**` in Chinese) followed by `- ` bullets, at the end of the chapter. `scripts/assemble_book.py` turns it into a `{"type": "keypoints"}` block, which is what `score.py` counts.
- **Provenance:** the book's `sources` blocks (shown on the Distill book page): edition, extraction method, caveats, cover and image sources, and the part-grouping disclosure.

## Calibration reference — 11 existing pages (read-only baseline, not a target to match)

Measured 2026-08-08 across the HTML book-summary pages that existed then (since converted into Distill). This is historical calibration data only — it shows what a 2 and a 5 look like on D1, it is not itself the standard, and none of these files were edited to meet the rubric above.

| file | lang | median words-eq/section | min section | D1 (old flat-target scoring) |
|---|---|---|---|---|
| abundance-book-summary | EN | 842 | 396 | 5 |
| guns-germs-and-steel | ZH | 831 | 224 | 5 |
| business-adventures | EN | 750 | 631 | 4 |
| quanqiutongshi-zhangjie-zongjie | ZH | 709 | 357 | 4 |
| energy-and-civilization | EN | 626 | 22 | 4 |
| blue-ocean-strategy | EN | 568 | 298 | 3 |
| numbers-dont-lie | EN | 518 | 344 | 3 |
| the-glory-and-the-dream | EN | 480 | 32 | 3 |
| cell-song-summary | ZH | 460 | 330 | 3 |
| why-nations-fail | ZH | 416 | 28 | 2 |
| how-the-world-really-works-smil | EN | 360 | 131 | 2 |

Note: these D1 scores used a flat median-vs-band test, not the proportional-to-source-length formula above (source chapter lengths weren't recorded for these pages at generation time). Treat the table only as a relative depth reference, not a literal application of the current formula.

Notable stub sections in this baseline: `energy-and-civilization` (22 words), `why-nations-fail` (28), `the-glory-and-the-dream` (32) — all fail D2 at the 1-point band.

Key-points block absent entirely in: `abundance-book-summary`, `blue-ocean-strategy`, `business-adventures`, `energy-and-civilization`, `how-the-world-really-works-smil` — all score 1 on D3.

The language-depth hypothesis (Chinese summaries systematically thinner than English) is **not supported** by this baseline: the two deepest pages are one English (`abundance`) and one Chinese (`guns-germs-and-steel`); the thinnest is English (`how-the-world-really-works-smil`).
