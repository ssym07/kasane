import sys
from pathlib import Path

import pytest
from pptx import Presentation
from pptx.util import Inches

sys.path.insert(0, str(Path(__file__).parent))
ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "pbranch-spike" / "sample.pptx"


@pytest.fixture
def deck(tmp_path) -> Path:
    """5枚の小さな資料。3枚目に1枚目へのハイパーリンク、全スライドにノート。"""
    prs = Presentation()
    for i in range(1, 6):
        s = prs.slides.add_slide(prs.slide_layouts[1])
        s.shapes.title.text = "Slide %d" % i
        s.placeholders[1].text_frame.text = "body %d" % i
        tb = s.shapes.add_textbox(Inches(1), Inches(5), Inches(3), Inches(1))
        tb.text_frame.text = "box %d" % i
        s.notes_slide.notes_text_frame.text = "note %d" % i
    link = prs.slides[2].shapes.add_textbox(Inches(5), Inches(5), Inches(3), Inches(1))
    link.click_action.target_slide = prs.slides[0]
    path = tmp_path / "deck.pptx"
    prs.save(path)
    return path
