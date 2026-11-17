"""選択したBranchの経路をPPTXとして書き出す。

Base資料のパッケージから経路上のスライドだけを残し、経路順に並べ替える。
同じスライドを複数のノードが参照している場合はスライドパートを複製する。
経路にないスライドへの参照(セクション・目的別スライドショー・スライドへのハイパーリンク)は取り除き、
辿れなくなったパート(画像・ノート等)は削除する。
"""
from __future__ import annotations

import json
import posixpath
from datetime import datetime, timezone
from pathlib import Path

from lxml import etree

from .deck import RID, slide_refs
from .opc import NS, RT, Package, qn, rels_path
from .project import Project, ProjectError

RT_SLIDE = RT + "slide"
RT_NOTES = RT + "notesSlide"


def _clone_slide(pkg: Package, part: str) -> str:
    """スライドパートを複製する(ノートがあればノートも複製)。新しいパート名を返す。"""
    new = pkg.unique_name("ppt/slides/slide%d.xml")
    pkg.add_part(new, pkg.parts[part], pkg.content_type(part))
    src_rels = pkg.rels(part)
    rels = pkg.rels(part)
    rels.source = new
    for r in src_rels:
        if r.type == RT_NOTES and not r.external:
            notes = pkg.unique_name("ppt/notesSlides/notesSlide%d.xml")
            pkg.add_part(notes, pkg.parts[r.target], pkg.content_type(r.target))
            nrels = pkg.rels(r.target)
            nrels.source = notes
            for nr in list(nrels):
                if nr.type == RT_SLIDE:
                    nrels.retarget(nr.id, new)
            pkg.set_rels(nrels)
            rels.retarget(r.id, notes)
    # Rels の相対パス計算は source のディレクトリ基準なので、同じディレクトリなら Target はそのままでよい
    pkg.set_rels(rels)
    return new


def build_branch_package(base: Package, path: list[tuple[str, str]]) -> tuple[Package, list[dict]]:
    """path: [(ノードID, スライドID)] の順に並んだPPTXを作る。

    返り値の対応表は、書き出したスライドの sldId とノード・スライドIDの組
    (読み戻し時に複製を見分けるための記録)。
    """
    pkg = Package(dict(base.parts), list(base.order))
    from .deck import TAG_SLIDE, read_tags

    by_slide: dict[str, list] = {}
    for ref in slide_refs(pkg):
        csld = pkg.xml(ref.part).find("p:cSld", NS)
        sid = read_tags(pkg, ref.part, csld).get(TAG_SLIDE)
        if sid:
            by_slide.setdefault(sid, []).append(ref)

    pres_part = "ppt/presentation.xml"
    pres = pkg.xml(pres_part)
    prels = pkg.rels(pres_part)
    lst = pres.find("p:sldIdLst", NS)
    old_entries = {e.get("id"): e for e in lst}
    max_sld = max([int(i) for i in old_entries] + [255])
    used_parts: set[str] = set()
    used_sld: set[str] = set()
    mapping = []
    new_entries = []
    for node_id, slide_id in path:
        refs = by_slide.get(slide_id)
        if not refs:
            raise ProjectError("Base資料にスライド %s が見つかりません" % slide_id)
        ref = refs[0]
        if ref.part not in used_parts:
            used_parts.add(ref.part)
            used_sld.add(ref.sld_id)
            e = old_entries[ref.sld_id]
            part = ref.part
        else:  # 同じスライドを2回目以降に通る: パートを複製
            part = _clone_slide(pkg, ref.part)
            used_parts.add(part)
            max_sld += 1
            rid = prels.add(RT_SLIDE, part)
            e = etree.Element(qn("p:sldId"))
            e.set("id", str(max_sld))
            e.set(RID, rid)
        new_entries.append(e)
        mapping.append({"sldId": e.get("id"), "node": node_id, "slide": slide_id, "part": part})

    # sldIdLst を経路順に作り直し、経路外スライドのリレーションを外す
    for e in list(lst):
        lst.remove(e)
    for e in new_entries:
        lst.append(e)
    kept_rids = {e.get(RID) for e in new_entries}
    for r in list(prels):
        if r.type == RT_SLIDE and r.id not in kept_rids:
            prels.remove(r.id)

    # セクション(p14:sectionLst)から経路外の sldId を除き、空になったセクションは消す
    kept_sld = {e.get("id") for e in new_entries}
    for sec_lst in pres.iter(qn("p14:sectionLst")):
        for sec in list(sec_lst):
            ids = sec.find("p14:sldIdLst", NS)
            if ids is None:
                continue
            for s in list(ids):
                if s.get("id") not in kept_sld:
                    ids.remove(s)
            if len(ids) == 0:
                sec_lst.remove(sec)
        if len(sec_lst) == 0:
            ext = sec_lst.getparent()
            ext.getparent().remove(ext)
    # 目的別スライドショーから経路外スライドを除く
    for show_lst in pres.findall("p:custShowLst", NS):
        for show in list(show_lst):
            sl = show.find("p:sldLst", NS)
            for s in list(sl if sl is not None else []):
                if s.get(RID) not in kept_rids:
                    sl.remove(s)
                    prels.remove(s.get(RID))
            if sl is None or len(sl) == 0:
                show_lst.remove(show)
        if len(show_lst) == 0:
            pres.remove(show_lst)
    pkg.set_xml(pres_part, pres)
    pkg.set_rels(prels)

    # 残すスライドから経路外スライドへのハイパーリンクを外す
    kept_parts = {m["part"] for m in mapping}
    for part in kept_parts:
        rels = pkg.rels(part)
        dead = [r.id for r in rels if r.type == RT_SLIDE and not r.external and r.target not in kept_parts]
        if not dead:
            continue
        root = pkg.xml(part)
        for el in list(root.iter()):
            if el.get(RID) in dead and el.tag in (qn("a:hlinkClick"), qn("a:hlinkHover"), qn("a:hlinkMouseOver")):
                el.getparent().remove(el)
            elif el.get(RID) in dead:
                el.attrib.pop(RID)
        for rid in dead:
            rels.remove(rid)
        pkg.set_xml(part, root)
        pkg.set_rels(rels)

    pkg.prune()
    return pkg, mapping


def export_branch(project: Project, branch: str | None, out: str | Path | None = None) -> tuple[Path, list[dict]]:
    """Branch を書き出す。branch=None ならBase全体(全スライド、編集・読み戻し用)。"""
    base = Package.open(project.base_path)
    if branch is None:
        path = [(None, s["id"]) for s in project.slides]
        label = "base"
    else:
        path = [(n["id"], s["id"]) for n, s in project.path_slides(branch)]
        if not path:
            raise ProjectError("Branch %s にスライドがありません" % branch)
        label = branch
    pkg, mapping = build_branch_package(base, path)
    if out is None:
        safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in label)
        out = project.root / "exports" / ("%s-%s.pptx" % (project.manifest["name"], safe))
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    pkg.save(out)
    record = {
        "branch": branch,
        "file": out.name,
        "exported": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "slides": mapping,
    }
    (project.root / "exports").mkdir(exist_ok=True)
    rec_path = project.root / "exports" / (out.stem + ".export.json")
    rec_path.write_text(json.dumps(record, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return out, mapping
