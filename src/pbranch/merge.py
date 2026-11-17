"""別のパッケージ(Branchの書き出し物をPowerPointで編集したもの)のスライドを Base に取り込む。

スライドXMLはそのまま使い、リレーション先を Base 側の対応物に付け替える。
  レイアウト   : 内容が同じもの → 同じパート名・同じ名前のもの → 先頭のレイアウト
  ノート       : 複製し、ノートマスターと元スライドへの参照を Base 側に付け替える
  他のスライド : 取り込み先の対応表で付け替え(無ければリンクを外す)
  画像など     : 内容が同じパートがあれば共有、無ければ追加
  グラフ等     : 自分のリレーションごと再帰的に複製
"""
from __future__ import annotations

import posixpath

from lxml import etree

from .deck import RID, RT_NOTES, RT_SLIDE
from .opc import NS, RT, Package, Rels, qn, sha1

RT_LAYOUT = RT + "slideLayout"
RT_NOTES_MASTER = RT + "notesMaster"
RT_TAGS = RT + "tags"
CT_SLIDE = "application/vnd.openxmlformats-officedocument.presentationml.slide+xml"


def _pattern(name: str) -> str:
    """'ppt/media/image12.png' -> 'ppt/media/image%d.png'"""
    d, f = posixpath.split(name)
    stem, ext = posixpath.splitext(f)
    stem = stem.rstrip("0123456789") or "part"
    return posixpath.join(d, stem + "%d" + ext)


class Importer:
    def __init__(self, src: Package, dst: Package):
        self.src, self.dst = src, dst
        self._by_hash: dict[str, str] | None = None
        self.copied: dict[str, str] = {}  # src part -> dst part(再帰コピーの重複防止)

    def by_hash(self) -> dict[str, str]:
        if self._by_hash is None:
            self._by_hash = {sha1(b): n for n, b in self.dst.parts.items() if not n.endswith(".rels") and n.startswith("ppt/")}
        return self._by_hash

    # ------------------------------------------------------------------ 共有パートの対応
    def layout(self, src_part: str) -> str:
        dst_layouts = [r.target for m in self.dst.rels("ppt/presentation.xml") if m.kind == "slideMaster"
                       for r in self.dst.rels(m.target) if r.type == RT_LAYOUT]
        data = self.src.parts[src_part]
        for l in dst_layouts:
            if self.dst.parts[l] == data:
                return l
        name = self.src.xml(src_part).find("p:cSld", NS).get("name")
        if src_part in dst_layouts and self.dst.xml(src_part).find("p:cSld", NS).get("name") == name:
            return src_part
        for l in dst_layouts:
            if self.dst.xml(l).find("p:cSld", NS).get("name") == name:
                return l
        return dst_layouts[0]

    def notes_master(self) -> str | None:
        return next((r.target for r in self.dst.rels("ppt/presentation.xml") if r.type == RT_NOTES_MASTER), None)

    # ------------------------------------------------------------------ 複製
    def part(self, src_part: str) -> str:
        """一般のパートを複製する。リレーションを持たないものは内容が同じパートを共有する。"""
        if src_part in self.copied:
            return self.copied[src_part]
        data = self.src.parts[src_part]
        srels = list(self.src.rels(src_part))
        if not srels:
            h = sha1(data)
            if h in self.by_hash():
                self.copied[src_part] = self.by_hash()[h]
                return self.copied[src_part]
        new = self.dst.unique_name(_pattern(src_part))
        self.dst.add_part(new, data, self.src.content_type(src_part))
        self.copied[src_part] = new
        if not srels:
            self.by_hash()[sha1(data)] = new
            return new
        rels = Rels(new, None)
        for r in srels:
            if r.external:
                rels.add(r.type, r.target, external=True, rid=r.id)
            elif r.target in self.src.parts:
                rels.add(r.type, self.part(r.target), rid=r.id)
        self.dst.set_rels(rels)
        return new

    def slide(self, src_part: str, dst_part: str, slide_map: dict[str, str]) -> None:
        """src のスライドを dst_part に書き込む(既存なら置き換え)。slide_map: src のスライドパート -> dst のスライドパート。"""
        root = self.src.xml(src_part)
        rels = Rels(dst_part, None)
        dead: set[str] = set()
        for r in self.src.rels(src_part):
            if r.external:
                rels.add(r.type, r.target, external=True, rid=r.id)
            elif r.type == RT_LAYOUT:
                rels.add(r.type, self.layout(r.target), rid=r.id)
            elif r.type == RT_SLIDE:
                if r.target in slide_map:
                    rels.add(r.type, slide_map[r.target], rid=r.id)
                else:
                    dead.add(r.id)
            elif r.type == RT_NOTES:
                rels.add(r.type, self._notes(r.target, dst_part), rid=r.id)
            elif r.type == RT_TAGS:
                new = self.dst.unique_name("ppt/tags/tag%d.xml")
                self.dst.add_part(new, self.src.parts[r.target], self.src.content_type(r.target))
                rels.add(r.type, new, rid=r.id)
            elif r.target in self.src.parts:
                rels.add(r.type, self.part(r.target), rid=r.id)
        if dead:  # 取り込み先に無いスライドへのリンクを外す
            for el in list(root.iter()):
                if isinstance(el.tag, str) and el.get(RID) in dead:
                    if el.tag in (qn("a:hlinkClick"), qn("a:hlinkHover")):
                        el.getparent().remove(el)
                    else:
                        del el.attrib[RID]
        self.dst.add_part(dst_part, etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True), CT_SLIDE)
        self.dst.set_rels(rels)

    def _notes(self, src_notes: str, dst_slide: str) -> str:
        new = self.dst.unique_name("ppt/notesSlides/notesSlide%d.xml")
        self.dst.add_part(new, self.src.parts[src_notes], self.src.content_type(src_notes))
        rels = Rels(new, None)
        for r in self.src.rels(src_notes):
            if r.external:
                rels.add(r.type, r.target, external=True, rid=r.id)
            elif r.type == RT_SLIDE:
                rels.add(r.type, dst_slide, rid=r.id)
            elif r.type == RT_NOTES_MASTER:
                nm = self.notes_master()
                if nm:
                    rels.add(r.type, nm, rid=r.id)
            elif r.target in self.src.parts:
                rels.add(r.type, self.part(r.target), rid=r.id)
        self.dst.set_rels(rels)
        return new


# ---------------------------------------------------------------------- 空のスライド
def layouts(pkg: Package) -> list[dict]:
    """Baseのレイアウト一覧 [{"part", "name", "type"}](マスターの並び順)。"""
    out = []
    for m in pkg.rels("ppt/presentation.xml"):
        if m.kind != "slideMaster":
            continue
        mrels = pkg.rels(m.target)
        master = pkg.xml(m.target)
        for lid in master.findall("p:sldLayoutIdLst/p:sldLayoutId", NS):
            r = mrels.get(lid.get(RID))
            if r is None:
                continue
            root = pkg.xml(r.target)
            out.append({"part": r.target, "name": root.find("p:cSld", NS).get("name") or "", "type": root.get("type") or ""})
    return out


_NO_TEXT_PH = {"pic", "chart", "tbl", "dgm", "media", "clipArt"}


def blank_slide_xml(pkg: Package, layout_part: str, title: str = "") -> bytes:
    """レイアウトのプレースホルダー(日付・フッター・番号を除く)を空で置いたスライド。"""
    P, A, R = NS["p"], NS["a"], NS["r"]
    sld = etree.Element(qn("p:sld"), nsmap={"a": A, "r": R, "p": P})
    tree = etree.SubElement(etree.SubElement(sld, qn("p:cSld")), qn("p:spTree"))
    nv = etree.SubElement(tree, qn("p:nvGrpSpPr"))
    c = etree.SubElement(nv, qn("p:cNvPr"))
    c.set("id", "1")
    c.set("name", "")
    etree.SubElement(nv, qn("p:cNvGrpSpPr"))
    etree.SubElement(nv, qn("p:nvPr"))
    xfrm = etree.SubElement(etree.SubElement(tree, qn("p:grpSpPr")), qn("a:xfrm"))
    for tag, attrs in (("a:off", ("x", "y")), ("a:ext", ("cx", "cy")), ("a:chOff", ("x", "y")), ("a:chExt", ("cx", "cy"))):
        e = etree.SubElement(xfrm, qn(tag))
        for a in attrs:
            e.set(a, "0")
    layout = pkg.xml(layout_part)
    n = 2
    for sp in layout.find("p:cSld/p:spTree", NS).findall("p:sp", NS):
        ph = sp.find("p:nvSpPr/p:nvPr/p:ph", NS)
        if ph is None or ph.get("type") in ("dt", "ftr", "sldNum"):
            continue
        new = etree.SubElement(tree, qn("p:sp"))
        nvsp = etree.SubElement(new, qn("p:nvSpPr"))
        cnv = etree.SubElement(nvsp, qn("p:cNvPr"))
        cnv.set("id", str(n))
        cnv.set("name", sp.find("p:nvSpPr/p:cNvPr", NS).get("name", ""))
        n += 1
        locks = etree.SubElement(etree.SubElement(nvsp, qn("p:cNvSpPr")), qn("a:spLocks"))
        locks.set("noGrp", "1")
        nvpr = etree.SubElement(nvsp, qn("p:nvPr"))
        p2 = etree.SubElement(nvpr, qn("p:ph"))
        for k in ("type", "orient", "sz", "idx"):
            if ph.get(k) is not None:
                p2.set(k, ph.get(k))
        etree.SubElement(new, qn("p:spPr"))
        if ph.get("type") in _NO_TEXT_PH:
            continue
        body = etree.SubElement(new, qn("p:txBody"))
        etree.SubElement(body, qn("a:bodyPr"))
        etree.SubElement(body, qn("a:lstStyle"))
        para = etree.SubElement(body, qn("a:p"))
        if title and ph.get("type") in ("title", "ctrTitle"):
            run = etree.SubElement(para, qn("a:r"))
            etree.SubElement(run, qn("a:t")).text = title
        else:
            etree.SubElement(para, qn("a:endParaRPr"))
    clr = etree.SubElement(sld, qn("p:clrMapOvr"))
    etree.SubElement(clr, qn("a:masterClrMapping"))
    return etree.tostring(sld, xml_declaration=True, encoding="UTF-8", standalone=True)


def insert_slide(pkg: Package, part: str, after_sld_id: str | None) -> str:
    """presentation.xml にスライドを登録する。after_sld_id の直後(None なら末尾)。新しい sldId を返す。"""
    pres = pkg.xml("ppt/presentation.xml")
    prels = pkg.rels("ppt/presentation.xml")
    lst = pres.find("p:sldIdLst", NS)
    if lst is None:
        lst = etree.Element(qn("p:sldIdLst"))
        pres.find("p:sldMasterIdLst", NS).addnext(lst)
    e = etree.Element(qn("p:sldId"))
    e.set("id", str(max([int(x.get("id")) for x in lst] + [255]) + 1))
    e.set(RID, prels.add(RT_SLIDE, part))
    anchor = next((x for x in lst if x.get("id") == after_sld_id), None) if after_sld_id else None
    if anchor is not None:
        anchor.addnext(e)
    elif after_sld_id == "":
        lst.insert(0, e)
    else:
        lst.append(e)
    pkg.set_xml("ppt/presentation.xml", pres)
    pkg.set_rels(prels)
    return e.get("id")
