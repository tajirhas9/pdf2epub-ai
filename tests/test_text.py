from pdf2epub.ir import BBox, BlockType, Word
from pdf2epub.stages.text import Line, _split_footnote, _too_few_letters, lines_from_words, split_glued_words
from pdf2epub.textutil import is_known, join_lines, text_layer_quality
from tests.helpers import block, page


def test_split_glued_words():
    assert is_known("the", "en") is True
    assert (
        split_glued_words("the peninsula has always hadgreat strategic", "en")
        == "the peninsula has always had great strategic"
    )
    assert split_glued_words("east bythe Red Sea", "en") == "east by the Red Sea"
    assert split_glued_words("the people ofQahtan lived", "en") == "the people of Qahtan lived"
    # real words and names untouched
    assert split_glued_words("Khuzaimah strategically", "en") == "Khuzaimah strategically"


def test_split_glued_words_leaves_compounding_languages_alone():
    for text in ("en runologisk analys av Ingvarsstenarna", "Ingvar den vittfarne"):
        assert split_glued_words(text, "sv") == text
    assert split_glued_words("das Wörterbuchregal", "de-DE") == "das Wörterbuchregal"


def test_join_lines_dehyphenates():
    assert join_lines(["the penin-", "sula is large", "Well-", "Known"]) == "the peninsula is large Well- Known"


def test_text_layer_quality_detects_split_words():
    good = [
        Word(text=w, bbox=BBox(x0=0, y0=0, x1=0.1, y1=0.1))
        for w in "the biography of the prophet represents a complete picture of the message".split()
    ]
    bad = [
        Word(text=w, bbox=BBox(x0=0, y0=0, x1=0.1, y1=0.1))
        for w in "M uham m ad represents a com plete picture of the m agnificent D ivine".split()
    ]
    assert text_layer_quality(good) > 0.85
    assert text_layer_quality(bad) < 0.6


def test_footnote_region_split_into_notes():
    p = page(0, [block("n", t=BlockType.FOOTNOTE, bbox=(0.1, 0.8, 0.9, 0.95))])
    mk = lambda t, y: Line(text=t, score=0.99, bbox=BBox(x0=0.1, y0=y, x1=0.9, y1=y + 0.02), script="latin")  # noqa: E731
    lines = [
        mk("1 Tarikh Ibn Khaldun.", 0.80),
        mk("2 It is popularly believed that Hagar", 0.83),
        mk("was a slave girl.", 0.86),
    ]
    _split_footnote(p, p.blocks[0], lines, ["en"])
    notes = [b for b in p.blocks if b.type == BlockType.FOOTNOTE]
    assert [b.text for b in notes] == [
        "1 Tarikh Ibn Khaldun.",
        "2 It is popularly believed that Hagar was a slave girl.",
    ]


def test_too_few_letters():
    assert _too_few_letters("#", (0, 0, 600, 30))
    assert not _too_few_letters("of Allah, and he had laid him prostrate on his forehead", (0, 0, 600, 30))


def test_fix_punct_spacing():
    from pdf2epub.textutil import fix_punct_spacing

    assert fix_punct_spacing("dawn of history,this term") == "dawn of history, this term"
    assert fix_punct_spacing("without water.Ever since") == "without water. Ever since"
    assert fix_punct_spacing("1,000 men and 3.5 km, e.g. here") == "1,000 men and 3.5 km, e.g. here"


def test_glyph_hits_and_apply():
    from pdf2epub.ir import Document, Glyph
    from pdf2epub.stages.glyphs import apply_glyphs
    from pdf2epub.stages.text import glyph_hits_for

    lines = [
        Line(
            text="Sarah forced Ibrahim&to send Hagar",
            score=0.99,
            bbox=BBox(x0=0.1, y0=0.5, x1=0.9, y1=0.52),
            script="latin",
        ),
        Line(
            text="away, and Ismael & , grew up", score=0.99, bbox=BBox(x0=0.1, y0=0.53, x1=0.9, y1=0.55), script="latin"
        ),
    ]
    hits = glyph_hits_for("b", lines)
    assert [(h.symbol, h.ordinal) for h in hits] == [("&", 0), ("&", 1)]
    p = page(0, [block("b", "Sarah forced Ibrahim&to send Hagar away, and Ismael & , grew up")])
    for h in hits:
        h.key = "g000"
    p.glyph_hits = hits
    verified = Glyph(key="g000", text="عليه السلام", lang="ar", resolved=True, render="text")
    doc = Document(id="t", source="x", pages=[p], glyphs={"g000": verified})
    assert apply_glyphs(doc) == 2
    text = p.block("b").text
    assert "&" not in text and text.count("عليه السلام") == 2
    assert "Ibrahim عليه السلام to send" in text
    rtl = [s for s in p.block("b").spans if s.glyph]
    assert all(s.dir == "rtl" and s.lang == "ar" for s in rtl)


def test_unverified_glyph_stays_printed_image():
    from pdf2epub.ir import Document, Glyph, GlyphHit, ImageRef
    from pdf2epub.stages.glyphs import apply_glyphs, refresh_glyph_spans

    p = page(0, [block("b", "the Prophet Muhammad & said:")])
    p.glyph_hits = [GlyphHit(block_id="b", symbol="&", ordinal=0, bbox=BBox(x0=0, y0=0, x1=0.1, y1=0.1), key="g1")]
    g = Glyph(key="g1", image=ImageRef(path="img/glyphs/g1.png", width=40, height=30))  # not verified
    doc = Document(id="t", source="x", pages=[p], glyphs={"g1": g})
    apply_glyphs(doc)
    spans = p.block("b").spans
    assert [s.glyph for s in spans] == [None, "g1", None] and spans[1].text == ""  # image, no guessed text
    assert p.block("b").text == "the Prophet Muhammad  said:"
    # verified later -> every occurrence becomes text
    g.render, g.text, g.lang, g.resolved = "text", "ﷺ", "ar", True
    assert refresh_glyph_spans(doc) == 1
    assert p.block("b").text == "the Prophet Muhammad ﷺ said:"


def test_row_fragments_are_merged():
    from pdf2epub.stages.text import merge_row_fragments

    mk = lambda t, x0, x1, y: Line(text=t, score=0.95, bbox=BBox(x0=x0, y0=y, x1=x1, y1=y + 0.02), script="latin")  # noqa: E731
    lines = [
        mk("See Sahih Al-Bukhari 1/475.", 0.15, 0.6, 0.90),
        mk("2", 0.10, 0.12, 0.901),
        mk("Next line", 0.1, 0.5, 0.93),
    ]
    merged = merge_row_fragments(lines)
    assert [ln.text for ln in merged] == ["2 See Sahih Al-Bukhari 1/475.", "Next line"]


def test_row_merge_keeps_columns_apart():
    from pdf2epub.stages.text import merge_row_fragments

    mk = lambda t, x0, x1: Line(text=t, score=0.95, bbox=BBox(x0=x0, y0=0.5, x1=x1, y1=0.52), script="latin")  # noqa: E731
    merged = merge_row_fragments([mk("left column text", 0.05, 0.45), mk("right column text", 0.55, 0.95)])
    assert len(merged) == 2


def _ln(text, x0, y0, x1, y1, vertical=False):
    return Line(text=text, score=0.95, bbox=BBox(x0=x0, y0=y0, x1=x1, y1=y1), script="latin", vertical=vertical)


def test_vertical_side_label_is_not_merged_into_rows():
    """A rotated margin label overlaps every row beside it; it must not glue onto any of them."""
    from pdf2epub.stages.text import merge_row_fragments

    label = _ln("The Seald Nectar", 0.94, 0.43, 0.97, 0.58, vertical=True)
    rows = [
        _ln("Having fully perceived that Muhammad could never be prevented", 0.09, 0.432, 0.84, 0.448),
        _ln("from his Call, the Quraish, in a desperate attempt", 0.08, 0.454, 0.84, 0.470),
        _ln("wave of the Call, turned to other dishonorable means", 0.08, 0.476, 0.84, 0.492),
    ]
    merged = merge_row_fragments([label, *rows])
    assert sorted(ln.text for ln in merged) == sorted(ln.text for ln in [label, *rows])


def test_heading_row_keeps_side_label_out():
    from pdf2epub.stages.text import merge_row_fragments

    label = _ln("The Seald Nectar", 0.044, 0.12, 0.075, 0.266, vertical=True)
    heading = _ln("The Farewell", 0.178, 0.116, 0.445, 0.153)
    assert sorted(ln.text for ln in merge_row_fragments([heading, label])) == ["The Farewell", "The Seald Nectar"]


def test_drop_cap_joins_only_its_first_line():
    """A tall box (drop cap) spanning three rows must not chain them into one line."""
    from pdf2epub.stages.text import merge_row_fragments

    cap = _ln("A", 0.17, 0.30, 0.22, 0.36)
    rows = [
        _ln("fter the accomplishment of the call", 0.23, 0.30, 0.85, 0.316),
        _ln("proclamation of the Message, and the", 0.23, 0.321, 0.85, 0.337),
        _ln("establishment of a new society", 0.23, 0.342, 0.85, 0.358),
    ]
    merged = sorted(merge_row_fragments([cap, *rows]), key=lambda ln: ln.bbox.cy)
    assert [ln.text for ln in merged] == [
        "After the accomplishment of the call",
        "proclamation of the Message, and the",
        "establishment of a new society",
    ]


def test_ocr_vertical_box_detection():
    from pdf2epub.stages.text import _is_vertical_box

    assert _is_vertical_box(w=20, h=150, line_h=22)  # rotated side label
    assert not _is_vertical_box(w=40, h=70, line_h=22)  # drop cap
    assert not _is_vertical_box(w=5, h=22, line_h=22)  # a lone "1" or "l"


def test_text_layer_marks_rotated_words():
    sample_pdf_page = 607
    import pytest

    from pdf2epub.paths import REPO_ROOT

    pdf = REPO_ROOT / "sample" / "bug" / "The Sealed Nectar.pdf"
    if not pdf.exists():
        pytest.skip("sample PDF not present")
    import pymupdf

    from pdf2epub.stages.rasterize import _words
    from pdf2epub.stages.text import lines_from_words, merge_row_fragments

    with pymupdf.open(pdf) as doc:
        words = _words(doc[sample_pdf_page - 1])
    assert {w.text for w in words if w.vertical} == {"The", "Seald", "Nectar"}
    texts = [ln.text for ln in merge_row_fragments(lines_from_words(words))]
    assert "The Farewel" in texts and "The Seald Nectar" in texts


def test_raised_drop_cap_starts_first_line():
    """Initial rising above line 1 and hanging over line 2 (p607 'After')."""
    from pdf2epub.stages.text import merge_row_fragments

    cap = _ln("After", 0.165, 0.282, 0.437, 0.437)
    rows = [
        _ln("the accomplishment of the call, the", 0.396, 0.335, 0.857, 0.358),
        _ln("proclamation of the Message, and the", 0.402, 0.358, 0.858, 0.379),
        _ln("establishment of a new society on the basis of There", 0.296, 0.382, 0.854, 0.4),
        _ln("is no God but Allah, and on Muhammad's mission,", 0.296, 0.404, 0.854, 0.42),
    ]
    merged = sorted(merge_row_fragments([cap, *rows]), key=lambda ln: ln.bbox.cy)
    assert [ln.text for ln in merged][:2] == [
        "After the accomplishment of the call, the",
        "proclamation of the Message, and the",
    ]


def _printed(*items: tuple[str, float]) -> list[Word]:
    """Words of one text-layer line from (text, x0) pairs; each is 0.02 of the page wide."""
    return [Word(text=t, bbox=BBox(x0=x, y0=0.1, x1=x + 0.02, y1=0.12), line=0) for t, x in items]


def test_text_layer_line_of_rtl_words_is_read_right_to_left():
    """Chrome-printed Arabic line: the words sit right to left on the page, so sorting them by x0
    alone reversed the sentence (verse 37:103-105 came out starting with its last word)."""
    words = _printed(("فلما", 0.9), ("أسلما", 0.8), ("وتله", 0.7), ("للجبين", 0.6), ("وناديناه", 0.5))
    assert [ln.text for ln in lines_from_words(words)] == ["فلما أسلما وتله للجبين وناديناه"]


def test_text_layer_rtl_line_keeps_latin_and_numbers_left_to_right():
    """'قال النبي Muhammad Ali عليه السلام في عام 1999' as printed: the Latin name and the year
    read left to right inside the right-to-left line."""
    words = _printed(
        ("قال", 0.9),
        ("النبي", 0.85),
        ("Ali", 0.8),
        ("Muhammad", 0.7),
        ("عليه", 0.6),
        ("السلام", 0.5),
        ("في", 0.4),
        ("عام", 0.3),
        ("1999", 0.2),
    )
    assert [ln.text for ln in lines_from_words(words)] == ["قال النبي Muhammad Ali عليه السلام في عام 1999"]


def test_text_layer_arabic_phrase_inside_english_line_is_read_right_to_left():
    """'Ibrahim عليه السلام was sent' (the honorific in a Latin book, as in The Sealed Nectar)."""
    words = _printed(("Ibrahim", 0.1), ("السلام", 0.2), ("عليه", 0.3), ("was", 0.4), ("sent", 0.5))
    assert [ln.text for ln in lines_from_words(words)] == ["Ibrahim عليه السلام was sent"]


def test_text_layer_short_rtl_heading_with_number_is_read_right_to_left():
    """'الفصل 3' (Chapter 3), a heading printed as '3 الفصل': one RTL word of two used to make the
    line left to right."""
    words = _printed(("3", 0.1), ("الفصل", 0.2))
    assert [ln.text for ln in lines_from_words(words)] == ["الفصل 3"]


def test_text_layer_standalone_ampersand_does_not_split_latin_phrase_in_rtl_line():
    """'قال الطفل مسلسل Tom & Jerry' as printed: '&' ended the run and gave 'Jerry & Tom'."""
    words = _printed(("Tom", 0.1), ("&", 0.2), ("Jerry", 0.3), ("مسلسل", 0.4), ("قال", 0.5), ("الطفل", 0.6))
    assert [ln.text for ln in lines_from_words(words)] == ["الطفل قال مسلسل Tom & Jerry"]


def test_text_layer_cyrillic_and_greek_names_in_rtl_line_stay_left_to_right():
    """'قال كاتب Лев Толстой' and 'قال فيلسوف Σωκράτης Πλάτων': non-RTL, non-Latin scripts returned None."""
    cyr = _printed(("Лев", 0.1), ("Толстой", 0.2), ("كاتب", 0.3), ("قال", 0.4), ("الأديب", 0.5))
    assert [ln.text for ln in lines_from_words(cyr)] == ["الأديب قال كاتب Лев Толстой"]
    grk = _printed(("Σωκράτης", 0.1), ("Πλάτων", 0.2), ("فيلسوف", 0.3), ("قال", 0.4), ("الأديب", 0.5))
    assert [ln.text for ln in lines_from_words(grk)] == ["الأديب قال فيلسوف Σωκράτης Πλάτων"]


def test_text_layer_adjacent_numbers_in_rtl_line_follow_line_direction():
    """'صفحة 12 15' is printed '15 12 صفحة' (12 right of 15); numbers beside no Latin word stay
    in the line's direction, while 'Windows 10' keeps its own order."""
    words = _printed(("15", 0.1), ("12", 0.2), ("صفحة", 0.3))
    assert [ln.text for ln in lines_from_words(words)] == ["صفحة 12 15"]
    win = _printed(("Windows", 0.1), ("10", 0.2), ("الجديد", 0.3), ("نظام", 0.4))
    assert [ln.text for ln in lines_from_words(win)] == ["نظام الجديد Windows 10"]


def test_text_layer_words_between_two_arabic_words_in_english_line_keep_their_order():
    """'The word كتاب means book and قلم means pen': the English words between the two Arabic
    words were pulled into the run and came out reversed."""
    words = _printed(
        ("The", 0.1),
        ("word", 0.2),
        ("كتاب", 0.3),
        ("means", 0.4),
        ("book", 0.5),
        ("and", 0.6),
        ("قلم", 0.7),
        ("means", 0.8),
        ("pen", 0.9),
    )
    assert [ln.text for ln in lines_from_words(words)] == ["The word كتاب means book and قلم means pen"]


def test_text_layer_words_between_two_latin_names_in_arabic_line_keep_their_order():
    """'قال Ali ثم Omar كتب' as printed: the Arabic word between the two Latin names was pulled
    into the run and came out reversed."""
    words = _printed(("كتب", 0.5), ("Omar", 0.6), ("ثم", 0.7), ("Ali", 0.8), ("قال", 0.9))
    assert [ln.text for ln in lines_from_words(words)] == ["قال Ali ثم Omar كتب"]


def _merged_row(*pieces: list[tuple[str, float]]) -> list[str]:
    """Text of one printed row that the text layer split into several lines."""
    from pdf2epub.stages.text import merge_row_fragments

    words = [w.model_copy(update={"line": i}) for i, piece in enumerate(pieces) for w in _printed(*piece)]
    return [ln.text for ln in merge_row_fragments(lines_from_words(words))]


def test_split_rtl_row_with_number_range_is_joined_right_to_left():
    """'عاش الكاتب من عام 1999 - 2005 في المدينة': the pieces '-' and '2005' have no letters and
    counted as left to right, so the row was joined in reverse."""
    assert _merged_row(
        [("1999", 0.66), ("عام", 0.7), ("من", 0.74), ("الكاتب", 0.78), ("عاش", 0.82)],
        [("-", 0.62)],
        [("2005", 0.58)],
        [("المدينة", 0.5), ("في", 0.54)],
    ) == ["عاش الكاتب من عام 1999 - 2005 في المدينة"]


def test_rtl_row_split_next_to_latin_phrase_is_read_right_to_left():
    """The first piece has as many Latin as Arabic words: alone it looks left to right."""
    assert _merged_row(
        [("Tom", 0.62), ("&", 0.66), ("Jerry", 0.7), ("كتاب", 0.74), ("قرأت", 0.78)],
        [("الكبيرة", 0.46), ("المكتبة", 0.5), ("في", 0.54), ("مشهور", 0.58)],
    ) == ["قرأت كتاب Tom & Jerry مشهور في المكتبة الكبيرة"]


def test_rtl_row_split_inside_latin_phrase_keeps_the_phrase():
    assert _merged_row(
        [("Tom", 0.62), ("كتاب", 0.74), ("قرأت", 0.78)],
        [("مشهور", 0.58), ("&", 0.66), ("Jerry", 0.7)],
    ) == ["قرأت كتاب Tom & Jerry مشهور"]


def test_split_english_row_with_arabic_phrase_stays_left_to_right():
    assert _merged_row(
        [("Ibrahim", 0.5), ("السلام", 0.54), ("عليه", 0.58)],
        [("was", 0.62), ("sent", 0.66)],
    ) == ["Ibrahim عليه السلام was sent"]


def test_ocr_rtl_row_with_number_pieces_is_joined_right_to_left():
    """OCR lines carry no words; the pieces themselves are ordered."""
    from pdf2epub.stages.text import merge_row_fragments

    row = [
        Line("في المدينة", 0.9, BBox(x0=0.50, y0=0.1, x1=0.57, y1=0.12), "arabic"),
        Line("2005", 0.9, BBox(x0=0.58, y0=0.1, x1=0.61, y1=0.12), "latin"),
        Line("-", 0.9, BBox(x0=0.62, y0=0.1, x1=0.63, y1=0.12), "latin"),
        Line("عاش من 1999", 0.9, BBox(x0=0.64, y0=0.1, x1=0.8, y1=0.12), "arabic"),
    ]
    assert [ln.text for ln in merge_row_fragments(row)] == ["عاش من 1999 - 2005 في المدينة"]


def test_block_lines_without_letters_do_not_turn_rtl_reading_order():
    """Far-apart pieces of one row stay separate lines; numbers must not tip their order."""
    from pdf2epub.stages.text import _reading_sorted

    row = [
        Line("7", 1.0, BBox(x0=0.1, y0=0.1, x1=0.12, y1=0.12), "latin"),
        Line("الفصل", 1.0, BBox(x0=0.8, y0=0.1, x1=0.9, y1=0.12), "arabic"),
    ]
    assert [ln.text for ln in _reading_sorted(row)] == ["الفصل", "7"]


def test_drop_cap_stays_glued_in_a_row_with_an_arabic_phrase():
    from pdf2epub.stages.text import merge_row_fragments

    cap = Word(text="T", bbox=BBox(x0=0.46, y0=0.1, x1=0.49, y1=0.16), line=0)
    rest = _printed(("he", 0.5), ("Prophet", 0.54), ("السلام", 0.58), ("عليه", 0.62), ("said", 0.66))
    lines = lines_from_words([cap, *(w.model_copy(update={"line": 1}) for w in rest)])
    assert [ln.text for ln in merge_row_fragments(lines)] == ["The Prophet عليه السلام said"]
