"""スライド・図形の列挙と、タグによるIDの埋め込み・照合。

IDの持ち方(FINDINGS.md 検証1):
  スライド: p:cSld/p:custDataLst/p:tags  -> ppt/tags/tagN.xml の PB_SLIDE_ID
  図形    : <nv*Pr>/p:nvPr/p:custDataLst/p:tags            の PB_SHAPE_ID
複製されたスライド・図形はタグもコピーされるため、記録済みの
「埋め込みID + PowerPoint側のID(sldId / cNvPr id)」の組と照合して新しいIDを振る。
"""
from __future__ import annotations

import re
import secrets
from dataclasses import dataclass, field

from lxml import etree

from .opc import NS, RT, Package, qn

TAG_SLIDE = "PB_SLIDE_ID"
TAG_SHAPE = "PB_SHAPE_ID"
RT_TAGS = RT + "tags"
RT_SLIDE = RT + "slide"
RT_NOTES = RT + "notesSlide"
CT_TAGS = "application/vnd.openxmlformats-officedocument.presentationml.tags+xml"
RID = "{%s}id" % NS["r"]

# nvPr 内で custDataLst より後ろに来る要素 / cSld 内で custDataLst より後ろに来る要素
_AFTER_CUSTDATA = {qn("p:extLst"), qn("p:controls")}


def new_id(prefix: str, used: set[str]) -> str:
    while True:
        i = "%s%s" % (prefix, secrets.token_hex(4))
        if i not in used:
            used.add(i)
            return i


@dataclass
class SlideRef:
    sld_id: str  # PowerPoint側のスライドID (sldId@id)
    rid: str  # presentation.xml.rels での rId
    part: str  # ppt/slides/slideN.xml


def slide_refs(pkg: Package) -> list[SlideRef]:
    pres = pkg.xml("ppt/presentation.xml")
    prels = pkg.rels("ppt/presentation.xml")
    out = []
    for s in pres.findall("p:sldIdLst/p:sldId", NS):
        out.append(SlideRef(s.get("id"), s.get(RID), prels.get(s.get(RID)).target))
    return out


def top_shapes(slide_root: etree._Element) -> list[tuple[etree._Element, etree._Element | None, etree._Element | None]]:
    """spTree直下の図形を (要素, cNvPr, nvPr) で返す。mc:AlternateContent など未対応のものは cNvPr=None。"""
    tree = slide_root.find("p:cSld/p:spTree", NS)
    out = []
    for el in tree:
        if not isinstance(el.tag, str) or el.tag in (qn("p:nvGrpSpPr"), qn("p:grpSpPr"), qn("p:extLst")):
            continue
        nv = el[0] if len(el) and isinstance(el[0].tag, str) and el[0].tag.startswith("{%s}nv" % NS["p"]) else None
        if nv is None:
            out.append((el, None, None))
            continue
        out.append((el, nv.find("p:cNvPr", NS), nv.find("p:nvPr", NS)))
    return out


# ---------------------------------------------------------------------- tags
def read_tags(pkg: Package, part: str, owner: etree._Element) -> dict[str, str]:
    t = owner.find("p:custDataLst/p:tags", NS)
    if t is None:
        return {}
    rel = pkg.rels(part).get(t.get(RID))
    if rel is None or rel.target not in pkg.parts:
        return {}
    root = pkg.xml(rel.target)
    return {tag.get("name"): tag.get("val") for tag in root.findall("p:tag", NS)}


def write_tag(pkg: Package, part: str, rels, owner: etree._Element, name: str, value: str) -> None:
    """owner(cSld または nvPr)にタグを書く。

    既存のタグパートは複製元と共有されている可能性があるので書き換えず、
    既存タグを引き継いだ新しいタグパートを作って参照を付け替える。古いパートは prune で消える。
    """
    tags = read_tags(pkg, part, owner)
    tags[name] = value
    xml = etree.Element(qn("p:tagLst"), nsmap={"p": NS["p"]})
    for k, v in tags.items():
        e = etree.SubElement(xml, qn("p:tag"))
        e.set("name", k)
        e.set("val", v)
    tag_part = pkg.unique_name("ppt/tags/tag%d.xml")
    pkg.add_part(tag_part, etree.tostring(xml, xml_declaration=True, encoding="UTF-8", standalone=True), CT_TAGS)
    rid = rels.add(RT_TAGS, tag_part)

    cdl = owner.find("p:custDataLst", NS)
    if cdl is None:
        cdl = etree.Element(qn("p:custDataLst"))
        anchor = next((c for c in owner if c.tag in _AFTER_CUSTDATA), None)
        if anchor is not None:
            anchor.addprevious(cdl)
        else:
            owner.append(cdl)
    t = cdl.find("p:tags", NS)
    if t is None:
        t = etree.SubElement(cdl, qn("p:tags"))
    else:
        old = t.get(RID)
        if old and sum(1 for x in owner.getroottree().iter() if x.get(RID) == old) <= 1:
            rels.remove(old)
    t.set(RID, rid)


# ---------------------------------------------------------------------- clone
# 複製したスライドでも元と共有してよいパート(それ以外=タグ・ノート・グラフ・SmartArt・コメントなどはスライド専用なので複製する)
_SHARED_KINDS = {"slideLayout", "slideMaster", "notesMaster", "theme", "image", "media", "video", "audio",
                 "hyperlink", "slide"}


def _copy_owned(pkg: Package, part: str, new: str, swap: dict[str, str]) -> None:
    """part の rels を new 用に作る。専用パートは複製し(再帰)、swap にある参照先は付け替える。"""
    rels = pkg.rels(part)
    rels.source = new
    for r in list(rels):
        if r.external or r.target not in pkg.parts:
            continue
        if r.target in swap:
            rels.retarget(r.id, swap[r.target])
        elif r.kind not in _SHARED_KINDS:
            copy = pkg.unique_name(re.sub(r"\d*(\.[^./]+)$", r"%d\1", r.target.replace("%", "")))
            pkg.add_part(copy, pkg.parts[r.target], pkg.content_type(r.target))
            swap[r.target] = copy
            _copy_owned(pkg, r.target, copy, swap)
            rels.retarget(r.id, copy)
    # Rels の相対パス計算は source のディレクトリ基準なので、同じディレクトリなら Target はそのままでよい
    pkg.set_rels(rels)


def clone_slide(pkg: Package, part: str) -> str:
    """スライドパートを複製する。新しいパート名を返す。

    スライド専用のパート(ノート・タグ・グラフ・SmartArt・コメントなど)も複製する。
    元と共有すると PowerPoint が「修復が必要」と判断する。画像・レイアウトなどは共有のまま。
    """
    new = pkg.unique_name("ppt/slides/slide%d.xml")
    pkg.add_part(new, pkg.parts[part], pkg.content_type(part))
    _copy_owned(pkg, part, new, {part: new})
    return new


# ---------------------------------------------------------------------- summary
def slide_text(slide_root: etree._Element) -> tuple[str, list[str]]:
    """GUI表示用に (タイトル, 本文の先頭数行) を返す。"""
    title, lines = "", []
    for el, cnv, nvpr in top_shapes(slide_root):
        paras = ["".join(t.text or "" for t in p.iter(qn("a:t"))) for p in el.iter(qn("a:p"))]
        paras = [p.strip() for p in paras if p.strip()]
        if not paras:
            continue
        ph = nvpr.find("p:ph", NS) if nvpr is not None else None
        if not title and ph is not None and ph.get("type") in ("title", "ctrTitle"):
            title = " ".join(paras)
        else:
            lines.extend(paras)
    if not title and lines:
        title = lines.pop(0)
    return title[:120], [l[:120] for l in lines[:4]]


# ---------------------------------------------------------------------- reconcile
@dataclass
class SyncReport:
    new_slides: list[str] = field(default_factory=list)
    duplicated_slides: list[tuple[str, str]] = field(default_factory=list)  # (新ID, 複製元ID)
    deleted_slides: list[str] = field(default_factory=list)
    new_shapes: int = 0
    duplicated_shapes: int = 0
    # 今回タグを書き込んだ要素。読み込んだファイル側の sldId / "sldId:cNvPrId" -> 振ったID
    # (PowerPointで開いたままのファイルには書き込まれないので、次の読み戻しの手がかりに使う)
    assigned_slides: dict[str, str] = field(default_factory=dict)
    assigned_shapes: dict[str, str] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "new_slides": self.new_slides,
            "duplicated_slides": [{"id": a, "from": b} for a, b in self.duplicated_slides],
            "deleted_slides": self.deleted_slides,
            "new_shapes": self.new_shapes,
            "duplicated_shapes": self.duplicated_shapes,
            "assigned_slides": self.assigned_slides,
            "assigned_shapes": self.assigned_shapes,
        }


def assign_ids(pkg: Package, registry: list[dict] | None = None, hints: dict | None = None) -> tuple[list[dict], SyncReport]:
    """パッケージ内の全スライド・図形にIDを確定させ、タグを書き込む。

    registry: 前回記録した [{"id", "sldId", "shapes": {shapeId: cNvPrId}}]。初回は None。
    hints: 同じファイルを前回読み戻したときに振ったID {"slides": {sldId: id}, "shapes": {"sldId:cNvPrId": id}}。
        PowerPointで開いたまま保存を繰り返すと、前回振ったIDがファイル側に無いため、これで引き継ぐ。
        タグより優先する(複製で写ったタグを上書きするため)。
    返り値: 新しい registry と照合結果。
    """
    hint_slides = (hints or {}).get("slides", {})
    hint_shapes = (hints or {}).get("shapes", {})
    registry = registry or []
    known = {s["id"]: s for s in registry}
    shape_owner = {sh: (s["id"], cnv) for s in registry for sh, cnv in s.get("shapes", {}).items()}
    report = SyncReport()
    used_slide_ids = set(known)
    used_shape_ids = set(shape_owner)

    slides = []
    for ref in slide_refs(pkg):
        root = pkg.xml(ref.part)
        csld = root.find("p:cSld", NS)
        tag = read_tags(pkg, ref.part, csld).get(TAG_SLIDE)
        hinted = hint_slides.get(ref.sld_id)
        slides.append({"ref": ref, "root": root, "csld": csld, "tag": hinted or tag, "hinted": bool(hinted and hinted != tag)})
    for s in slides:
        if s["tag"]:
            used_slide_ids.add(s["tag"])

    # --- スライドID: 同じタグが複数あれば、記録した sldId と一致するものが元、残りは複製
    groups: dict[str, list[dict]] = {}
    for s in slides:
        if s["tag"]:
            groups.setdefault(s["tag"], []).append(s)
    for tag, group in groups.items():
        rec = known.get(tag)
        keeper = next((s for s in group if rec and s["ref"].sld_id == rec["sldId"]), group[0])
        for s in group:
            s["id"] = tag if s is keeper else None
            if s is not keeper:
                s["dup_of"] = tag
    for s in slides:
        s.setdefault("id", None)
        if s["id"] is not None and s["hinted"]:
            s["dirty"] = True  # ファイル側にはまだタグが無い
        if s["id"] is None:
            s["id"] = new_id("s-", used_slide_ids)
            s["dirty"] = True
            if "dup_of" in s:
                report.duplicated_slides.append((s["id"], s["dup_of"]))
            else:
                report.new_slides.append(s["id"])

    # --- 図形ID: プロジェクト全体で一意。記録した所属スライドと cNvPr id が一致するものを元とする
    shapes = []
    for s in slides:
        for el, cnv, nvpr in top_shapes(s["root"]):
            if cnv is None or nvpr is None:
                continue
            tag = read_tags(pkg, s["ref"].part, nvpr).get(TAG_SHAPE)
            hinted = hint_shapes.get("%s:%s" % (s["ref"].sld_id, cnv.get("id")))
            shapes.append({"slide": s, "cnv": cnv, "nvpr": nvpr, "tag": hinted or tag, "hinted": bool(hinted and hinted != tag)})
            tag = hinted or tag
            if tag:
                used_shape_ids.add(tag)
    sgroups: dict[str, list[dict]] = {}
    for sh in shapes:
        if sh["tag"]:
            sgroups.setdefault(sh["tag"], []).append(sh)
    for tag, group in sgroups.items():
        owner = shape_owner.get(tag)

        def score(sh):
            if owner is None:
                return 0
            return (sh["slide"]["id"] == owner[0]) * 2 + (sh["cnv"].get("id") == owner[1])

        keeper = max(group, key=score)  # 同点なら先頭
        for sh in group:
            sh["id"] = tag if sh is keeper else None
    for sh in shapes:
        if sh.get("id") is not None and sh["hinted"]:
            sh["dirty"] = True
        if sh.get("id") is None:
            if sh["tag"]:
                report.duplicated_shapes += 1
            else:
                report.new_shapes += 1
            sh["id"] = new_id("h-", used_shape_ids)
            sh["dirty"] = True

    # --- タグの書き込み
    for s in slides:
        if s.get("dirty"):
            report.assigned_slides[s["ref"].sld_id] = s["id"]
    for sh in shapes:
        if sh.get("dirty"):
            report.assigned_shapes["%s:%s" % (sh["slide"]["ref"].sld_id, sh["cnv"].get("id"))] = sh["id"]
    for s in slides:
        part = s["ref"].part
        dirty_shapes = [sh for sh in shapes if sh["slide"] is s and sh.get("dirty")]
        if not s.get("dirty") and not dirty_shapes:
            continue
        rels = pkg.rels(part)
        if s.get("dirty"):
            write_tag(pkg, part, rels, s["csld"], TAG_SLIDE, s["id"])
        for sh in dirty_shapes:
            write_tag(pkg, part, rels, sh["nvpr"], TAG_SHAPE, sh["id"])
        pkg.set_rels(rels)
        pkg.set_xml(part, s["root"])
    pkg.prune()

    present = {s["id"] for s in slides}
    report.deleted_slides = [s["id"] for s in registry if s["id"] not in present]
    new_registry = []
    for s in slides:
        title, lines = slide_text(s["root"])
        new_registry.append({
            "id": s["id"],
            "sldId": s["ref"].sld_id,
            "title": title,
            "lines": lines,
            "shapes": {sh["id"]: sh["cnv"].get("id") for sh in shapes if sh["slide"] is s},
            "names": {sh["id"]: sh["cnv"].get("name", "") for sh in shapes if sh["slide"] is s},
        })
    return new_registry, report
