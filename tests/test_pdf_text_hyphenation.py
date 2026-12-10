from pdf2epub.config import Settings
from pdf2epub.ir import BBox, Block, BlockType, Page, Word
from pdf2epub.pipeline import Context
from pdf2epub.stages.text import Text
from pdf2epub.textutil import join_lines


def test_digital_text_rejoins_discretionary_hyphen(tmp_path):
    rows = (
        "The guide has always had great examples of illu\u00ad",
        "minating ideas that had great value and are fundament\u00ad",
        "ally important to well-known researchers in this field.",
    )
    words = []
    for row, text in enumerate(rows):
        y = 0.1 + row * 0.06
        for column, token in enumerate(text.split()):
            x = 0.1 + column * 0.08
            words.append(Word(text=token, bbox=BBox(x0=x, y0=y, x1=x + 0.06, y1=y + 0.03), line=row))
    block = Block(id="paragraph", type=BlockType.PARAGRAPH, bbox=BBox(x0=0, y0=0, x1=1, y1=1))
    page = Page(index=0, width_pt=600, height_pt=800, words=words, blocks=[block])
    ctx = Context(Settings(langs=["en"]), book_dir=tmp_path, source=tmp_path / "sample.pdf")

    Text(ocr=None, scripts=[]).process(page, ctx, "en")

    assert page.blocks[0].text == (
        "The guide has always had great examples of illuminating ideas that had great value "
        "and are fundamentally important to well-known researchers in this field."
    )


def test_line_join_preserves_in_word_hyphens():
    assert join_lines(["A well-known example"]) == "A well-known example"
    assert join_lines(["An exam-", "ple"]) == "An example"


def test_line_join_removes_soft_hyphen_before_number():
    assert join_lines(["illu\u00ad", "2nd"]) == "illu 2nd"
