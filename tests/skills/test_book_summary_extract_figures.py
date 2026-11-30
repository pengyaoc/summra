"""skills/book-summary/scripts/extract_figures.py: a book's own figures, mapped to chapters."""
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from PIL import Image

SCRIPT = Path(__file__).resolve().parents[2] / "skills" / "book-summary" / "scripts" / "extract_figures.py"


def _photo(path, size=(1600, 1000)):
    """Noisy RGB image: many colours and well over the 10 KB size floor."""
    Image.frombytes("RGB", size, os.urandom(size[0] * size[1] * 3)).save(path, "JPEG", quality=90)


def _line_art(path):
    """Two-colour chart with an alpha channel, large enough to keep."""
    ink = Image.frombytes("1", (896, 600), os.urandom(896 * 600 // 8))
    img = Image.new("RGBA", (896, 600), (255, 255, 255, 0))
    img.paste((0, 0, 0, 255), mask=ink)
    img.save(path, "PNG")


def _icon(path):
    Image.new("RGB", (40, 40), (200, 0, 0)).save(path, "PNG")


def _xhtml(body):
    return f'<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><body>{body}</body></html>'


def _epub(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    _photo(raw / "cover.jpg")
    _photo(raw / "harbor.jpg")
    _photo(raw / "early.jpg")
    _line_art(raw / "chart.png")
    _icon(raw / "logo.png")
    _icon(raw / "ornament.png")
    orn = '<img src="../images/ornament.png" alt=""/>'
    docs = {
        "OEBPS/text/front.xhtml": _xhtml('<p>Front matter.</p><img src="../images/early.jpg"/>'),
        "OEBPS/text/part1.xhtml": _xhtml(
            '<h2 id="filepos100">One</h2><p>The harbor grew busy after 1850.</p>'
            '<img src="../images/harbor.jpg" alt="Harbor"/><p class="caption">Figure 1. The harbor.</p>'
            f'{orn}<img src="../images/logo.png"/>'
            f'<h2 id="filepos200">Two</h2><p>Prices rose.</p>{orn}'
            '<div><svg xmlns:xlink="http://www.w3.org/1999/xlink"><image xlink:href="../images/chart.png"/></svg></div>'),
        "OEBPS/text/ch3.xhtml": _xhtml(f'<h2>Three</h2><p>No figures here.</p>{orn}'),
    }
    manifest = "".join(f'<item id="d{i}" href="{p[len("OEBPS/"):]}" media-type="application/xhtml+xml"/>'
                       for i, p in enumerate(docs))
    manifest += '<item id="cover-image" href="images/cover.jpg" media-type="image/jpeg"/>'
    spine = "".join(f'<itemref idref="d{i}"/>' for i in range(len(docs)))
    opf = ('<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="2.0">'
           '<metadata><meta name="cover" content="cover-image"/></metadata>'
           f'<manifest>{manifest}</manifest><spine>{spine}</spine></package>')
    container = ('<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">'
                 '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
                 '</rootfiles></container>')
    epub = tmp_path / "book.epub"
    with zipfile.ZipFile(epub, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml", container)
        z.writestr("OEBPS/content.opf", opf)
        for p, html in docs.items():
            z.writestr(p, html)
        for f in raw.iterdir():
            z.write(f, f"OEBPS/images/{f.name}")
    return epub


def _write_map(tmp_path, chapters):
    path = tmp_path / "chapter-map.json"
    path.write_text(json.dumps({"lang": "en", "chapters": chapters}))
    return path


def _run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True)


EPUB_CHAPTERS = [
    {"title": "One", "source_len": 4000, "start": "OEBPS/text/part1.xhtml#filepos100"},
    {"title": "Two", "source_len": 4000, "start": "OEBPS/text/part1.xhtml#filepos200"},
    {"title": "Three", "source_len": 4000, "start": "OEBPS/text/ch3.xhtml"},
]


def test_epub_figures_are_mapped_to_their_chapters(tmp_path):
    epub = _epub(tmp_path)
    cmap = _write_map(tmp_path, EPUB_CHAPTERS)
    out = tmp_path / "slug"
    res = _run(epub, "--map", cmap, "--out", out)
    assert res.returncode == 0, res.stderr

    assert [c["figures"] for c in json.loads(cmap.read_text())["chapters"]] == [1, 1, 0]
    assert json.loads(cmap.read_text())["chapters"][0]["source_len"] == 4000

    figs = json.loads((out / "figures.json").read_text())
    assert figs["need_online"] == ["Three"]
    one, two, three = figs["chapters"]
    assert three["figures"] == []

    harbor = one["figures"][0]
    assert harbor["from"] == "OEBPS/images/harbor.jpg"
    assert harbor["alt"] == "Harbor"
    assert "after 1850" in harbor["before"]
    assert harbor["after"].startswith("Figure 1. The harbor.")
    assert harbor["src"].startswith("images/") and harbor["src"].endswith(".jpg")
    with Image.open(out / harbor["src"]) as im:
        assert max(im.size) == 1200
        assert im.format == "JPEG"

    chart = two["figures"][0]
    assert chart["from"] == "OEBPS/images/chart.png"
    assert chart["src"].endswith(".png")
    with Image.open(out / chart["src"]) as im:
        assert im.format == "PNG" and im.mode != "RGBA"

    assert "Need an online image (1): Three" in res.stdout


def test_epub_skips_cover_icons_ornaments_and_front_matter(tmp_path):
    epub = _epub(tmp_path)
    out = tmp_path / "slug"
    res = _run(epub, "--map", _write_map(tmp_path, EPUB_CHAPTERS), "--out", out)
    assert res.returncode == 0, res.stderr
    figs = json.loads((out / "figures.json").read_text())
    kept = {f["from"] for c in figs["chapters"] for f in c["figures"]}
    assert kept == {"OEBPS/images/harbor.jpg", "OEBPS/images/chart.png"}
    reasons = {s["from"]: s["reason"] for s in figs["skipped"]}
    assert reasons["OEBPS/images/cover.jpg"] == "cover"
    assert reasons["OEBPS/images/early.jpg"] == "before first chapter"
    assert reasons["OEBPS/images/logo.png"] == "too small"
    assert reasons["OEBPS/images/ornament.png"] == "repeated 3 times"
    assert sorted(p.name for p in (out / "images").iterdir()) == sorted(
        Path(f["src"]).name for c in figs["chapters"] for f in c["figures"])


def test_epub_chapter_without_start_is_an_error(tmp_path):
    epub = _epub(tmp_path)
    chapters = [dict(c) for c in EPUB_CHAPTERS]
    del chapters[1]["start"]
    res = _run(epub, "--map", _write_map(tmp_path, chapters), "--out", tmp_path / "slug")
    assert res.returncode != 0
    assert "Two" in res.stderr and "start" in res.stderr


def test_epub_start_anchor_missing_from_file_is_an_error(tmp_path):
    epub = _epub(tmp_path)
    chapters = [dict(c) for c in EPUB_CHAPTERS]
    chapters[1]["start"] = "OEBPS/text/part1.xhtml#nope"
    res = _run(epub, "--map", _write_map(tmp_path, chapters), "--out", tmp_path / "slug")
    assert res.returncode != 0
    assert "#nope" in res.stderr


@pytest.mark.skipif(shutil.which("pdfimages") is None, reason="needs poppler's pdfimages")
def test_pdf_figures_are_mapped_by_page_range(tmp_path):
    pages = []
    for name in ("p1", "p2", "p3"):
        _photo(tmp_path / f"{name}.jpg", size=(900, 700))
        pages.append(Image.open(tmp_path / f"{name}.jpg"))
    pdf = tmp_path / "book.pdf"
    pages[0].save(pdf, "PDF", save_all=True, append_images=pages[1:])
    cmap = _write_map(tmp_path, [
        {"title": "One", "source_len": 4000, "pages": [1, 1]},
        {"title": "Two", "source_len": 4000, "pages": [2, 2]},
        {"title": "Three", "source_len": 4000, "pages": [4, 5]},
    ])
    out = tmp_path / "slug"
    res = _run(pdf, "--map", cmap, "--out", out)
    assert res.returncode == 0, res.stderr
    assert [c["figures"] for c in json.loads(cmap.read_text())["chapters"]] == [1, 1, 0]
    figs = json.loads((out / "figures.json").read_text())
    assert figs["need_online"] == ["Three"]
    assert figs["chapters"][0]["figures"][0]["from"] == "page 1"
    assert {s["from"]: s["reason"] for s in figs["skipped"]} == {"page 3": "outside every chapter"}
