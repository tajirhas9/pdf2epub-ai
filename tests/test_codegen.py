import re

import pytest

from pdf2epub.codegen.vue_page import VuePageWriter, esc, is_hand_edited
from pdf2epub.ir import BlockType, Document, FigureLayout, ImageRef, Role, Span
from tests.helpers import block, page


def doc_two_pages():
    p1 = page(
        0,
        [
            block("p1-h", "Location {{ of }} <Arabs>", t=BlockType.TITLE, order=0),
            block("p1-a", "of the Masjid in Makkah, where", order=1, continues=True),
            block("hdr", "Running header", role=Role.HEADER),
        ],
        label="32",
    )
    p1.blocks[1].spans = [Span(text="Text with note"), Span(text="1", note_ref="p1-n", sup=True), Span(text=" and ")]
    p1.blocks[1].spans.append(Span(text="عليه السلام", lang="ar", dir="rtl"))
    p1.blocks[1].spans.append(Span(text=" more text and still going"))
    p1.blocks.append(block("p1-n", "1 See Sahih Al-Bukhari 1/474.", t=BlockType.FOOTNOTE, order=3))
    fig = block("p1-f", t=BlockType.FIGURE, order=2, layout=FigureLayout.FLOAT_RIGHT)
    fig.image = ImageRef(path="img/figs/p1-f.jpg", width=400, height=300)
    p1.blocks.append(fig)
    p1.blocks.append(block("p1-c", "Clay rock near Riyadh", t=BlockType.CAPTION, caption_of="p1-f", order=4))
    p2 = page(
        1,
        [
            block("p2-a", "there were neither people nor water.", order=0, continued=True),
            block("p2-b", "Next para.", order=1),
        ],
        label="33",
    )
    return Document(id="t", source="x.pdf", title="T", pages=[p1, p2])


def test_escape_prevents_vue_interpolation():
    assert esc("{{ x }} <b>&") == "&#123;&#123; x &#125;&#125; &lt;b&gt;&amp;"


def test_render_page_structure(tmp_path):
    doc = doc_two_pages()
    w = VuePageWriter(doc, tmp_path)
    v1 = w.render(doc.pages[0])
    assert '<PageBreak label="32" />' in v1
    assert "Running header" not in v1  # non-content role excluded
    assert "&#123;&#123;" in v1 and "{{" not in v1
    assert '<NoteRef to="p1-n" label="1" />' in v1
    assert '<Lang lang="ar" dir="rtl">عليه السلام</Lang>' in v1
    assert 'layout="float-right"' in v1 and ">Clay rock near Riyadh</BookFigure>" in v1
    assert v1.count("Clay rock") == 1  # caption rendered once, inside the figure
    assert '<Footnote id="p1-n"' in v1 and ">See Sahih Al-Bukhari 1/474.</Footnote>" in v1
    # continuation: next page's first paragraph is pulled in after an inline page break
    assert re.search(r'still going<PageBreak label="33" /> there were neither', v1)
    v2 = w.render(doc.pages[1])
    assert "there were neither" not in v2 and '<PageBreak label="33"' not in v2
    assert "Next para." in v2


def test_hand_edit_locks_page(tmp_path):
    doc = doc_two_pages()
    w = VuePageWriter(doc, tmp_path)
    w.write_all()
    path = tmp_path / "pages" / "p0001.vue"
    assert not is_hand_edited(path)
    path.write_text(path.read_text(encoding="utf-8").replace("Next", "Edited"), encoding="utf-8")
    path.write_text(path.read_text(encoding="utf-8") + "\n<!-- my fix -->\n", encoding="utf-8")
    assert is_hand_edited(path)
    result = w.write_all()
    assert "p0001" in result["locked"]
    assert "my fix" in path.read_text(encoding="utf-8")
    assert (tmp_path / "meta" / "p0001.json").exists()
    assert (tmp_path / "book.json").exists()


def test_page_written_in_the_windows_code_page_is_still_generated(tmp_path, monkeypatch):
    # Before #36 pages were written in the ANSI code page on Windows: they must not read as hand-edited.
    import hashlib
    import locale

    monkeypatch.setattr(locale, "getpreferredencoding", lambda do_setlocale=True: "cp1252")
    doc = doc_two_pages()
    doc.pages[1].blocks[1] = block("p2-b", "Café au lait", order=1)
    w = VuePageWriter(doc, tmp_path)
    w.write_all()
    path = tmp_path / "pages" / "p0002.vue"
    body = path.read_text(encoding="utf-8").split("\n", 1)[1]
    sha = hashlib.sha256(body.encode()).hexdigest()[:16]
    path.write_bytes(f"<!-- pdf2epub:sha={sha} -->\n{body}".replace("\n", "\r\n").encode("cp1252"))
    assert not is_hand_edited(path)
    assert "p0002" in w.write_all()["written"]
    assert "Café au lait" in path.read_text(encoding="utf-8")


def test_footnote_backlink_only_when_marker_exists(tmp_path):
    doc = doc_two_pages()
    doc.pages[1].blocks.append(block("p2-n", "1 Unlinked note.", t=BlockType.FOOTNOTE, order=5))
    w = VuePageWriter(doc, tmp_path)
    assert ' label="1" back>' in w.render(doc.pages[0])  # p1-n is referenced by a NoteRef
    v2 = w.render(doc.pages[1])
    assert '<Footnote id="p2-n"' in v2 and " back>" not in v2


def test_split_output():
    from pathlib import Path

    from pdf2epub.cli import _split_output

    assert _split_output(Path("books/x.epub")) == (Path("books/x.epub"), None)
    assert _split_output(Path("books")) == (None, Path("books"))
    assert _split_output(None) == (None, None)


def test_marker_to_missing_note_is_plain_superscript(tmp_path):
    doc = doc_two_pages()
    doc.pages[0].blocks[1].spans[1].note_ref = "gone"
    v1 = VuePageWriter(doc, tmp_path).render(doc.pages[0])
    assert 'to="gone"' not in v1 and "<sup>1</sup>" in v1


def test_note_label_ignores_continuation_reference(tmp_path):
    doc = doc_two_pages()
    doc.pages[1].blocks.append(block("p2-n", "1/69). We gave preference", t=BlockType.FOOTNOTE, order=5))
    v2 = VuePageWriter(doc, tmp_path).render(doc.pages[1])
    assert 'label=""' in v2 and ">1/69). We gave preference</Footnote>" in v2


def test_book_language_follows_content_not_first_hint():
    doc = doc_two_pages()
    doc.language = "ar"  # first --langs hint
    for p in doc.pages:
        for b in p.blocks:
            for s in b.spans:
                s.lang = s.lang or "en"
    assert doc.content_language() == "en"


def _write_locked(w, doc, idx: int, joined: bool) -> None:
    """Write page `idx` as it renders with the pages joined (or not), then hand-edit it."""
    doc.pages[1].blocks[0].continued = joined
    w.write_all()
    path = tmp_page(w, idx)
    path.write_text(path.read_text(encoding="utf-8") + "\n<!-- my fix -->\n", encoding="utf-8")
    assert is_hand_edited(path)


def tmp_page(w, idx: int):
    return w.pages_dir / f"p{idx + 1:04d}.vue"


def _both(w) -> str:
    return tmp_page(w, 0).read_text(encoding="utf-8") + tmp_page(w, 1).read_text(encoding="utf-8")


# A paragraph split across pages is rendered on the first page; the two pages must agree even
# when one of them is hand-edited and kept, or the text is duplicated (RSC-005 duplicate ID on
# the page break) or silently lost.
@pytest.mark.parametrize("locked", [0, 1])
@pytest.mark.parametrize(("locked_joined", "ir_joined"), [(False, True), (True, False)])
def test_continuation_agrees_with_locked_neighbour(tmp_path, locked, locked_joined, ir_joined):
    doc = doc_two_pages()
    w = VuePageWriter(doc, tmp_path)
    _write_locked(w, doc, locked, locked_joined)
    doc.pages[1].blocks[0].continued = ir_joined
    result = w.write_all()
    assert result["locked"] == [f"p{locked + 1:04d}"]
    both = _both(w)
    assert both.count('<PageBreak label="33"') == 1
    assert both.count("there were neither") == 1
    joined = '<PageBreak label="33" /> there were neither' in tmp_page(w, 0).read_text(encoding="utf-8")
    assert joined is locked_joined


def test_continuation_follows_ir_when_nothing_is_locked(tmp_path):
    doc = doc_two_pages()
    w = VuePageWriter(doc, tmp_path)
    w.write_all()
    doc.pages[1].blocks[0].continued = False
    w.write_all()
    assert '<PageBreak label="33"' not in tmp_page(w, 0).read_text(encoding="utf-8")
    assert tmp_page(w, 1).read_text(encoding="utf-8").count("there were neither") == 1
