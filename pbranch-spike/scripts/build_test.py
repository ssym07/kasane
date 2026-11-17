"""検証1: ID生存テスト用PPTXの生成。

PowerPoint製の空PPTXを土台に5枚のスライドを作り、以下のIDを埋め込む。
  A. スライドタグ   p:cSld/p:custDataLst/p:tags -> ppt/tags/tagN.xml (PB_SLIDE_ID)
  B. 図形タグ       p:nvPr/p:custDataLst/p:tags                      (PB_SHAPE_ID)
  C. 図形名         p:cNvPr@name = "pb:<id>"
  D. 代替テキスト   p:cNvPr@descr = "pb:<id>"
  E. (--ext 時のみ) スライド extLst に独自名前空間の要素

usage: python build_test.py <base.pptx> <out.pptx> [--ext]
"""
import sys
from lxml import etree
from pptx import Presentation
from pptx.opc.package import Part
from pptx.opc.packuri import PackURI
from pptx.util import Inches, Pt

P = "http://schemas.openxmlformats.org/presentationml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
RT_TAGS = R + "/tags"
CT_TAGS = "application/vnd.openxmlformats-officedocument.presentationml.tags+xml"
PB_NS = "https://example.invalid/pbranch/2026"
PB_EXT_URI = "{6F1C2B5A-9D3E-4E7A-8B21-5C0A7D4E9F10}"

_tag_n = 0


def add_tags(owner_part, parent_el, insert_after, tags, package):
    """tagsパートを作り、parent_el に custDataLst を挿入する。"""
    global _tag_n
    _tag_n += 1
    xml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<p:tagLst xmlns:p="%s">%s</p:tagLst>' % (
        P, "".join('<p:tag name="%s" val="%s"/>' % kv for kv in tags.items()))
    part = Part(PackURI("/ppt/tags/tag%d.xml" % _tag_n), CT_TAGS, package, xml.encode("utf-8"))
    rid = owner_part.relate_to(part, RT_TAGS)
    cdl = etree.SubElement(parent_el, "{%s}custDataLst" % P)
    t = etree.SubElement(cdl, "{%s}tags" % P)
    t.set("{%s}id" % R, rid)
    if insert_after is not None:
        insert_after.addnext(cdl)
    else:
        parent_el.insert(0, cdl)


def mark_shape(slide, shape, sid):
    c = shape._element.xpath(".//p:cNvPr")[0]
    c.set("name", "pb:" + sid)
    c.set("descr", "pb:" + sid)
    nvpr = shape._element.xpath(".//p:nvPr")[0]
    ph = nvpr.find("{%s}ph" % P)
    add_tags(slide.part, nvpr, ph, {"PB_SHAPE_ID": sid}, slide.part.package)


def main():
    base, out = sys.argv[1], sys.argv[2]
    with_ext = "--ext" in sys.argv
    prs = Presentation(base)
    # 土台の既存スライドを除去
    lst = prs.slides._sldIdLst
    for sldId in list(lst):
        prs.part.drop_rel(sldId.rId)
        lst.remove(sldId)

    layout = prs.slide_layouts[1]  # タイトルとコンテンツ
    bodies = {
        1: ["これは日本語の段落です。", "This is an English paragraph.", "日本語とEnglishが混ざった段落、数値は123.45。"],
        2: ["【編集用】この文の途中を書き換える。", "【編集用】この段落の末尾に追記する", "この段落は触らない。"],
        3: ["【複製用】このスライドを複製する。", "図形のコピー元もこのスライド。"],
        4: ["【移動用】このスライドを2枚目へ移動する。"],
        5: ["【削除用】このスライドを削除する。"],
    }
    for n in range(1, 6):
        s = prs.slides.add_slide(layout)
        sid = "S%d" % n
        s.shapes.title.text = "スライド %s" % sid
        tf = s.placeholders[1].text_frame
        tf.text = bodies[n][0]
        for line in bodies[n][1:]:
            tf.add_paragraph().text = line
        tb = s.shapes.add_textbox(Inches(0.8), Inches(5.6), Inches(5), Inches(0.6))
        tb.text_frame.text = "テキストボックス %s-box" % sid
        tb.text_frame.paragraphs[0].runs[0].font.size = Pt(16)
        rect = s.shapes.add_shape(1, Inches(8.5), Inches(5.3), Inches(2.6), Inches(1.0))
        rect.text_frame.text = "%s-rect" % sid

        mark_shape(s, s.shapes.title, sid + "-title")
        mark_shape(s, s.placeholders[1], sid + "-body")
        mark_shape(s, tb, sid + "-box")
        mark_shape(s, rect, sid + "-rect")

        csld = s._element.find("{%s}cSld" % P)
        sptree = csld.find("{%s}spTree" % P)
        add_tags(s.part, csld, sptree, {"PB_SLIDE_ID": sid}, s.part.package)
        if with_ext:
            extlst = etree.SubElement(csld, "{%s}extLst" % P)
            ext = etree.SubElement(extlst, "{%s}ext" % P)
            ext.set("uri", PB_EXT_URI)
            el = etree.SubElement(ext, "{%s}slideId" % PB_NS, nsmap={"pb": PB_NS})
            el.set("val", sid)
    prs.save(out)
    print("wrote", out, "ext" if with_ext else "")


if __name__ == "__main__":
    main()
