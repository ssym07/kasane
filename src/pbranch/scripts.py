"""発表原稿(Phase 2)。スライドに紐づく原稿を、レイヤー・Branchごとに重ねて持つ。

保存場所: scripts.json
  {"scripts": {スライドID: {スコープ: 原稿}}}
スコープ:
  "*"                 共通(Base)
  "L:<レイヤーID>"     そのレイヤー(例: 英語)の原稿
  "B:<Branch名>"       そのBranchだけの原稿(Base)
  "B:<Branch名>|L:<レイヤーID>"  そのBranch・レイヤーだけの原稿

(Branch B, レイヤー L)で使う原稿の決め方:
  L あり: B|L → L → (未翻訳として) B → *
  L なし: B → *

PowerPointのノート欄との入出力もここで扱う。
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from lxml import etree

from .deck import RT_NOTES, RT_SLIDE, TAG_SLIDE, read_tags, slide_refs
from .opc import NS, RT, Package, qn

FILE = "scripts.json"
RT_NOTES_MASTER = RT + "notesMaster"
CT_NOTES = "application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"


def scope_key(branch: str | None = None, layer: str | None = None) -> str:
    if branch and layer:
        return "B:%s|L:%s" % (branch, layer)
    if branch:
        return "B:%s" % branch
    if layer:
        return "L:%s" % layer
    return "*"


def chain(branch: str | None, layer: str | None) -> list[tuple[str, bool]]:
    """探す順のスコープと、それが別の言語からの借用(未翻訳)かどうか。"""
    out = []
    if layer:
        if branch:
            out.append((scope_key(branch, layer), False))
        out.append((scope_key(None, layer), False))
    if branch:
        out.append((scope_key(branch), bool(layer)))
    out.append(("*", bool(layer)))
    return out


class Scripts:
    def __init__(self, root: str | Path):
        self.path = Path(root) / FILE
        self.data: dict[str, dict[str, str]] = (
            json.loads(self.path.read_text(encoding="utf-8"))["scripts"] if self.path.exists() else {})

    def save(self) -> None:
        clean = {sid: {k: v for k, v in sc.items() if v} for sid, sc in self.data.items()}
        clean = {sid: sc for sid, sc in clean.items() if sc}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"scripts": clean}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        tmp.replace(self.path)
        self.data = clean

    def get(self, slide: str, key: str) -> str:
        return self.data.get(slide, {}).get(key, "")

    def set(self, slide: str, key: str, text: str) -> None:
        text = text.strip("\n")
        if text.strip():
            self.data.setdefault(slide, {})[key] = text
        else:
            self.data.get(slide, {}).pop(key, None)

    def resolve(self, slide: str, branch: str | None, layer: str | None) -> dict:
        """使う原稿: {"text", "source": スコープ, "fallback": 別の言語からの借用か}"""
        sc = self.data.get(slide, {})
        for key, borrowed in chain(branch, layer):
            if sc.get(key):
                return {"text": sc[key], "source": key, "fallback": borrowed}
        return {"text": "", "source": None, "fallback": False}

    # ---------------------------------------------------------------- 名前の変更・削除への追従
    def rename_branch(self, old: str, new: str) -> None:
        for sc in self.data.values():
            for k in list(sc):
                if k == "B:" + old or k.startswith("B:%s|" % old):
                    sc[k.replace("B:" + old, "B:" + new, 1)] = sc.pop(k)

    def drop(self, branch: str | None = None, layer: str | None = None) -> None:
        for sc in self.data.values():
            for k in list(sc):
                if (branch and (k == "B:" + branch or k.startswith("B:%s|" % branch))) or \
                        (layer and (k == "L:" + layer or k.endswith("|L:" + layer))):
                    del sc[k]

    def copy_slide(self, src: str, dst: str) -> None:
        if src in self.data:
            self.data[dst] = dict(self.data[src])


# ---------------------------------------------------------------------- ノート欄
def _notes_part(pkg: Package, slide_part: str) -> str | None:
    return next((r.target for r in pkg.rels(slide_part) if r.type == RT_NOTES and r.target in pkg.parts), None)


def _body(notes_root) -> etree._Element | None:
    for sp in notes_root.iter(qn("p:sp")):
        ph = sp.find("p:nvSpPr/p:nvPr/p:ph", NS)
        if ph is not None and ph.get("type") == "body":
            return sp
    return None


def read_notes(pkg: Package, slide_part: str) -> str:
    part = _notes_part(pkg, slide_part)
    if part is None:
        return ""
    sp = _body(pkg.xml(part))
    if sp is None:
        return ""
    lines = ["".join(t.text or "" for t in p.iter(qn("a:t"))) for p in sp.iter(qn("a:p"))]
    return "\n".join(lines).strip("\n")


def notes_by_slide(pkg: Package, ids: dict[str, str] | None = None) -> dict[str, str]:
    """スライドID -> ノートの本文(同じスライドが2回あれば最初)。

    ids: {sldId: スライドID}。PowerPointでのコピーにはタグも写るので、読み戻しではタグでなくこれで決める。
    """
    out = {}
    for ref in slide_refs(pkg):
        sid = ids.get(ref.sld_id) if ids is not None else read_tags(pkg, ref.part, pkg.xml(ref.part).find("p:cSld", NS)).get(TAG_SLIDE)
        if sid and sid not in out:
            out[sid] = read_notes(pkg, ref.part)
    return out


def _notes_master(pkg: Package) -> str | None:
    return next((r.target for r in pkg.rels("ppt/presentation.xml") if r.type == RT_NOTES_MASTER), None)


def _new_notes(pkg: Package, slide_part: str) -> str | None:
    """ノートの無いスライドに、ノートマスターから空のノートを作る。マスターが無ければ None。"""
    master = _notes_master(pkg)
    if master is None:
        return None
    P, A, R = NS["p"], NS["a"], NS["r"]
    root = etree.Element(qn("p:notes"), nsmap={"a": A, "r": R, "p": P})
    tree = etree.SubElement(etree.SubElement(root, qn("p:cSld")), qn("p:spTree"))
    nv = etree.SubElement(tree, qn("p:nvGrpSpPr"))
    c = etree.SubElement(nv, qn("p:cNvPr"))
    c.set("id", "1")
    c.set("name", "")
    etree.SubElement(nv, qn("p:cNvGrpSpPr"))
    etree.SubElement(nv, qn("p:nvPr"))
    etree.SubElement(tree, qn("p:grpSpPr"))
    for i, (typ, name) in enumerate((("sldImg", "Slide Image Placeholder 1"), ("body", "Notes Placeholder 2")), start=2):
        sp = etree.SubElement(tree, qn("p:sp"))
        nvsp = etree.SubElement(sp, qn("p:nvSpPr"))
        cnv = etree.SubElement(nvsp, qn("p:cNvPr"))
        cnv.set("id", str(i))
        cnv.set("name", name)
        locks = etree.SubElement(etree.SubElement(nvsp, qn("p:cNvSpPr")), qn("a:spLocks"))
        locks.set("noGrp", "1")
        if typ == "sldImg":
            locks.set("noRot", "1")
            locks.set("noChangeAspect", "1")
        ph = etree.SubElement(etree.SubElement(nvsp, qn("p:nvPr")), qn("p:ph"))
        ph.set("type", typ)
        if typ == "body":
            ph.set("idx", "1")
            etree.SubElement(sp, qn("p:spPr"))
            body = etree.SubElement(sp, qn("p:txBody"))
            etree.SubElement(body, qn("a:bodyPr"))
            etree.SubElement(body, qn("a:lstStyle"))
            etree.SubElement(body, qn("a:p"))
        else:
            etree.SubElement(sp, qn("p:spPr"))
    part = pkg.unique_name("ppt/notesSlides/notesSlide%d.xml")
    pkg.add_part(part, etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True), CT_NOTES)
    rels = pkg.rels(part)
    rels.add(RT_NOTES_MASTER, master)
    rels.add(RT_SLIDE, slide_part)
    pkg.set_rels(rels)
    srels = pkg.rels(slide_part)
    srels.add(RT_NOTES, part)
    pkg.set_rels(srels)
    return part


def write_notes(pkg: Package, slide_part: str, text: str) -> bool:
    """ノート欄の本文を text にする(段落ごとに行を分ける)。ノートを作れなければ False。"""
    part = _notes_part(pkg, slide_part)
    if part is None:
        if not text.strip():
            return True
        part = _new_notes(pkg, slide_part)
        if part is None:
            return False
    root = pkg.xml(part)
    sp = _body(root)
    if sp is None:
        return False
    body = sp.find("p:txBody", NS)
    if body is None:
        body = etree.SubElement(sp, qn("p:txBody"))
        etree.SubElement(body, qn("a:bodyPr"))
        etree.SubElement(body, qn("a:lstStyle"))
    old = body.findall("a:p", NS)
    rpr = next((copy.deepcopy(r) for p in old for r in p.iter(qn("a:rPr"))), None)  # 元の書式を引き継ぐ
    for p in old:
        body.remove(p)
    for line in (text.split("\n") if text else [""]):
        p = etree.SubElement(body, qn("a:p"))
        if line:
            r = etree.SubElement(p, qn("a:r"))
            if rpr is not None:
                for a in ("dirty", "err"):
                    rpr.attrib.pop(a, None)
                r.append(copy.deepcopy(rpr))
            etree.SubElement(r, qn("a:t")).text = line
    pkg.set_xml(part, root)
    return True


def apply_to_package(pkg: Package, scripts: Scripts, branch: str | None, layer: str | None) -> dict[str, dict]:
    """書き出す資料の各スライドのノートに原稿を入れる。

    原稿が無いスライドのノートはそのまま。同じスライドの2回目以降のパートにも同じ原稿を入れる。
    返り値: スライドID -> {"source", "text"}(読み戻しで、どこに書き戻すかの判断に使う)
    """
    out = {}
    for ref in slide_refs(pkg):
        sid = read_tags(pkg, ref.part, pkg.xml(ref.part).find("p:cSld", NS)).get(TAG_SLIDE)
        if not sid:
            continue
        r = scripts.resolve(sid, branch, layer)
        if r["text"]:
            write_notes(pkg, ref.part, r["text"])
        out.setdefault(sid, {"source": r["source"], "fallback": r["fallback"],
                             "text": r["text"] or read_notes(pkg, ref.part)})
    return out


def writeback_key(sent: dict, branch: str | None, layer: str | None) -> str:
    """PowerPointでノートを直したとき、どのスコープに書き戻すか。

    書き出したときに使ったスコープに戻す。ただし別の言語から借りていた(未翻訳)なら、そのレイヤーの原稿にする。
    原稿が無かったなら、レイヤーがあればレイヤー、無ければ共通。
    """
    if sent.get("source") and not sent.get("fallback"):
        return sent["source"]
    return scope_key(None, layer)
