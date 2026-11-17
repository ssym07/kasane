"""原稿のPDF。Branch(とレイヤー)の経路順に、スライドごとに1ページで原稿を並べる。

日本語は macOS の Arial Unicode(TrueType)を埋め込む。無ければ reportlab 内蔵の日本語CIDフォント(埋め込みなし)を使う。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

from .project import Project

FONT_PATHS = ["/System/Library/Fonts/Supplemental/Arial Unicode.ttf", "/Library/Fonts/Arial Unicode.ttf"]
_font: str | None = None


def _font_name() -> str:
    global _font
    if _font:
        return _font
    from reportlab.pdfbase.ttfonts import TTFont

    for p in FONT_PATHS:
        if Path(p).exists():
            pdfmetrics.registerFont(TTFont("PBJP", p))
            _font = "PBJP"
            return _font
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont

    pdfmetrics.registerFont(UnicodeCIDFont("HeiseiKakuGo-W5"))
    _font = "HeiseiKakuGo-W5"
    return _font


def _source_label(project: Project, row: dict) -> str:
    src = row["source"]
    if not src:
        return ""
    names = {l["id"]: l["name"] for l in project.layers()}
    parts = []
    for p in src.split("|"):
        if p.startswith("B:"):
            parts.append("Branch「%s」専用" % p[2:])
        elif p.startswith("L:"):
            parts.append(names.get(p[2:], "レイヤー"))
    label = "・".join(parts) or "共通"
    return label + ("（未翻訳: 共通の原稿を表示）" if row["fallback"] else "")


def script_pdf(project: Project, branch: str | None, layer: str | None, out: str | Path) -> Path:
    font = _font_name()
    rows = project.script_rows(branch, layer)
    layer_name = project.layer(layer)["name"] if layer else None
    title = "%s ― %s%s 原稿" % (project.manifest["name"], branch or "Base全体", " × " + layer_name if layer_name else "")

    h = ParagraphStyle("h", fontName=font, fontSize=15, leading=20, textColor=HexColor("#111827"))
    meta = ParagraphStyle("m", fontName=font, fontSize=9, leading=13, textColor=HexColor("#6b7280"))
    body = ParagraphStyle("b", fontName=font, fontSize=12, leading=21, wordWrap="CJK", textColor=HexColor("#111827"))
    empty = ParagraphStyle("e", parent=body, textColor=HexColor("#9ca3af"))

    story = []
    for i, r in enumerate(rows, 1):
        story.append(Paragraph("%d / %d　#%d %s" % (i, len(rows), r["order"], escape(r["title"] or "（無題）")), h))
        src = _source_label(project, r)
        if src:
            story.append(Paragraph(escape(src), meta))
        story.append(Spacer(1, 6 * mm))
        if r["text"].strip():
            for para in r["text"].split("\n"):
                story.append(Paragraph(escape(para) if para.strip() else "&nbsp;", body))
        else:
            story.append(Paragraph("（原稿なし）", empty))
        if i < len(rows):
            story.append(PageBreak())

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont(font, 8)
        canvas.setFillColor(HexColor("#9ca3af"))
        canvas.drawString(18 * mm, 10 * mm, title)
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, "%d" % doc.page)
        canvas.restoreState()

    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(str(out), pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=20 * mm,
                            bottomMargin=18 * mm, title=title, author="pbranch",
                            creator="pbranch %s" % datetime.now().strftime("%Y-%m-%d"))
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return out
