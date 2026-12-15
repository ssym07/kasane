"""図形単位レイヤー(MVP 2)。

レイヤーはスライドごとに図形の並びを持つ(FINDINGS.md 検証3 / README「Layer」)。
  {"base": 図形ID}                    Baseの図形をそのまま使う
  {"own": 図形ID, "file", "rels", "base_hash"?}
                                      レイヤー固有の図形。base_hash があればBase図形の置き換え、無ければ追加
Baseにあって並びに無い図形は、そのレイヤーでは削除。差分の無いスライドは何も持たない。

保存場所:
  layers/index.json            レイヤー一覧
  layers/<id>/layer.json       上の並び
  layers/<id>/shapes/<図形ID>.xml  レイヤー固有の図形XML。リレーション参照は "pbrel:N" に置き換えてある
  assets/<sha1><拡張子>        レイヤーの図形が参照する画像・動画(内容ハッシュで共有)

図形の対応付けは MVP 1 で埋め込んだタグID(PB_SHAPE_ID)で行う。
同一性の比較は、PowerPointが保存時に加える揺れ(runの分割、dirty属性、タグパートの書き直し等)を除いて行う。
"""
from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

from lxml import etree

from .deck import RID, RT_SLIDE, TAG_SHAPE, TAG_SLIDE, new_id, read_tags, slide_refs, top_shapes, write_tag
from .opc import NS, NS_R, Package, Rels, qn, rels_path, sha1

FORMAT = "pbranch-layer/1"
RNS = "{%s}" % NS_R
_NOISE_ATTRS = ("dirty", "err", "noProof", "smtClean", "smtId")
_TEXT_PROPS = (qn("a:rPr"), qn("a:endParaRPr"), qn("a:defRPr"))


class LayerError(Exception):
    pass


# ---------------------------------------------------------------------- 正規化
def slide_of_part(pkg: Package) -> dict[str, str]:
    """スライドパート名 -> スライドID(タグ)"""
    out = {}
    for ref in slide_refs(pkg):
        sid = read_tags(pkg, ref.part, pkg.xml(ref.part).find("p:cSld", NS)).get(TAG_SLIDE)
        if sid:
            out[ref.part] = sid
    return out


def rel_key(pkg: Package, rel, slides: dict[str, str]) -> str:
    if rel.external:
        return "%s|%s" % (rel.type, rel.target)
    if rel.type == RT_SLIDE:
        return "%s|slide:%s" % (rel.type, slides.get(rel.target, rel.target))
    if rel.target not in pkg.parts:
        return "%s|missing:%s" % (rel.type, rel.target)
    return "%s|#%s" % (rel.type, sha1(pkg.parts[rel.target]))


def _merge_runs(e: etree._Element) -> None:
    """同じ書式の隣り合うrunを1つにする(PowerPointは保存時にrunを分割することがある)。"""
    for p in e.iter(qn("a:p")):
        prev = None
        for child in list(p):
            if child.tag != qn("a:r"):
                prev = None
                continue
            t = child.find("a:t", NS)
            if t is None or not t.text:
                p.remove(child)
                continue
            rpr = child.find("a:rPr", NS)
            key = etree.tostring(rpr, method="c14n", exclusive=True) if rpr is not None else b""
            if prev is not None and prev[1] == key:
                pt = prev[0].find("a:t", NS)
                pt.text = (pt.text or "") + t.text
                p.remove(child)
            else:
                prev = (child, key)


def normalize(pkg: Package, rels: Rels, el: etree._Element, slides: dict[str, str]) -> bytes:
    """図形の比較用の正規形。IDの埋め込みやPowerPointの保存時の揺れを取り除き、リレーションを内容で表す。"""
    e = copy.deepcopy(el)
    for cnv in e.iter(qn("p:cNvPr")):
        cnv.attrib.pop("id", None)
        for x in cnv.findall("a:extLst", NS):  # a16:creationId など
            cnv.remove(x)
    for nvpr in e.iter(qn("p:nvPr")):
        for x in nvpr.findall("p:custDataLst", NS):
            nvpr.remove(x)
    for x in list(e.iter(*_TEXT_PROPS)):
        for a in _NOISE_ATTRS:
            x.attrib.pop(a, None)
        if not x.attrib and len(x) == 0 and x.tag != qn("a:defRPr"):
            x.getparent().remove(x)  # 空の書式指定は無いのと同じ
    _merge_runs(e)
    for n in e.iter():
        if not isinstance(n.tag, str):
            continue
        for k, v in list(n.attrib.items()):
            if k.startswith(RNS):
                rel = rels.get(v)
                n.attrib[k] = rel_key(pkg, rel, slides) if rel else "?"
    return etree.tostring(e, method="c14n", exclusive=True)


def shape_hash(pkg: Package, rels: Rels, el: etree._Element, slides: dict[str, str]) -> str:
    return sha1(normalize(pkg, rels, el, slides))


def _frame(pkg: Package, rels: Rels, root: etree._Element, slides) -> bytes:
    """図形を除いたスライドの外枠(背景・切替・アニメーション)の正規形。"""
    f = copy.deepcopy(root)
    tree = f.find("p:cSld/p:spTree", NS)
    for el in list(tree):
        if el.tag not in (qn("p:nvGrpSpPr"), qn("p:grpSpPr")):
            tree.remove(el)
    for x in f.findall("p:cSld/p:custDataLst", NS):
        x.getparent().remove(x)
    timing = f.find("p:timing", NS)
    if timing is not None:  # spid(図形の番号)は保存で振り直されうるので除く
        for n in timing.iter():
            n.attrib.pop("spid", None)
    return normalize(pkg, rels, f, slides)


def same_slide(pkg: Package, a: str, b: str) -> bool:
    """2つのスライドパートの見た目・動き・ノートが同じか(IDの埋め込みや保存時の揺れは無視する)。"""
    from .scripts import read_notes

    slides = slide_of_part(pkg)

    def content(part):
        root, rels = copy.deepcopy(pkg.xml(part)), pkg.rels(part)
        for e in list(root.iter("{*}creationId", "{*}modId")):  # PowerPointがスライドごとに振り直す番号
            e.getparent().remove(e)
        return (_frame(pkg, rels, root, slides), [normalize(pkg, rels, el, slides) for el, _, _ in top_shapes(root)],
                read_notes(pkg, part).strip())

    return content(a) == content(b)


def _shape_tag(pkg: Package, part: str, nvpr) -> str | None:
    return read_tags(pkg, part, nvpr).get(TAG_SHAPE) if nvpr is not None else None


def base_shapes(pkg: Package) -> dict[str, dict]:
    """Baseの各スライド: {slideId: {"ref", "root", "rels", "shapes": {shapeId: el}, "order": [shapeId|None]}}"""
    out = {}
    for ref in slide_refs(pkg):
        root = pkg.xml(ref.part)
        sid = read_tags(pkg, ref.part, root.find("p:cSld", NS)).get(TAG_SLIDE)
        if not sid:
            continue
        shapes, order = {}, []
        for el, cnv, nvpr in top_shapes(root):
            tag = _shape_tag(pkg, ref.part, nvpr)
            if tag and tag not in shapes:
                shapes[tag] = el
            order.append(tag)
        out[sid] = {"ref": ref, "root": root, "rels": pkg.rels(ref.part), "shapes": shapes, "order": order}
    return out


def base_hashes(pkg: Package) -> dict[str, dict[str, str]]:
    slides = slide_of_part(pkg)
    return {sid: {h: shape_hash(pkg, s["rels"], el, slides) for h, el in s["shapes"].items()}
            for sid, s in base_shapes(pkg).items()}


# ---------------------------------------------------------------------- 保存
class LayerStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.dir = self.root / "layers"
        self.assets = self.root / "assets"

    def index(self) -> list[dict]:
        p = self.dir / "index.json"
        return json.loads(p.read_text(encoding="utf-8"))["layers"] if p.exists() else []

    def save_index(self, layers: list[dict]) -> None:
        self.dir.mkdir(exist_ok=True)
        (self.dir / "index.json").write_text(json.dumps({"layers": layers}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    def get(self, lid: str) -> dict:
        meta = next((l for l in self.index() if l["id"] == lid), None)
        if meta is None:
            raise LayerError("レイヤーがありません: %s" % lid)
        return meta

    def load(self, lid: str) -> dict:
        p = self.dir / lid / "layer.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"format": FORMAT, "slides": {}}

    def save(self, lid: str, data: dict) -> None:
        d = self.dir / lid
        (d / "shapes").mkdir(parents=True, exist_ok=True)
        tmp = d / "layer.json.tmp"
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        tmp.replace(d / "layer.json")
        used = {o["file"] for s in data["slides"].values() for o in s["order"] if "file" in o}
        for f in (d / "shapes").iterdir():
            if "shapes/" + f.name not in used:
                f.unlink()

    def remove(self, lid: str) -> None:
        shutil.rmtree(self.dir / lid, ignore_errors=True)


# ---------------------------------------------------------------------- 抽出(読み戻し)
def extract(store: LayerStore, lid: str, base: Package, edited: Package, used_ids: set[str],
            hints: dict | None = None, scope: set[str] | None = None, exported: set[str] | None = None) -> dict:
    """PowerPointで編集した(レイヤー適用済みの)全スライド資料と Base を比べ、レイヤーの内容を作り直す。

    hints: {"sldId:cNvPrId": 図形ID}。前回の読み戻しで追加図形に振ったID(開いたまま保存した場合用)。
    scope: Branchの経路だけを編集した場合の、書き出したスライドID。範囲外のスライドはレイヤーの内容をそのまま保つ。
    exported: 書き出したスライドの sldId。これに無い sldId はPowerPointでのコピー。
    返り値: 結果の要約。"assigned_shapes" に今回振ったIDを返す。
    """
    hints = hints or {}
    prev = store.load(lid)
    bs = base_shapes(base)
    b_slides = slide_of_part(base)
    e_slides = slide_of_part(edited)
    data = {"format": FORMAT, "slides": {}}
    report = {"changed_slides": 0, "replaced": 0, "added": 0, "removed": 0, "warnings": [], "assigned_shapes": {}}
    warn = report["warnings"].append

    seen: set[str] = set()
    # 書き出しでは元のスライドの sldId は Base と同じ。コピー(タグも写る)が前にあっても、元を先に見る
    for ref in sorted(slide_refs(edited), key=lambda r: getattr(bs.get(e_slides.get(r.part), {}).get("ref"), "sld_id", None) != r.sld_id):
        root = edited.xml(ref.part)
        sid = e_slides.get(ref.part)
        if sid is None or sid not in bs:
            warn("追加されたスライドは取り込みません（スライドの追加はBaseで行ってください）")
            continue
        if sid in seen:
            if ref.sld_id not in (exported or ()):  # Branchの書き出しでは同じスライドを2回通すことがある
                warn("複製されたスライドは取り込みません（スライドの複製はBaseで行ってください）")
            continue
        seen.add(sid)
        b = bs[sid]
        erels = edited.rels(ref.part)
        if _frame(edited, erels, root, e_slides) != _frame(base, b["rels"], b["root"], b_slides):
            warn("スライド %s: 背景・アニメーション・切り替えの変更はレイヤーでは扱いません（Baseのまま）" % sid)
        prev_slide = {o.get("own"): o for o in prev["slides"].get(sid, {}).get("order", []) if "own" in o}

        # 図形IDを決める: タグ(重複したら2つ目以降は新規)・前回のヒント・新規
        items = []
        taken: set[str] = set()
        for el, cnv, nvpr in top_shapes(root):
            if cnv is None:
                warn("スライド %s: 未対応の要素（%s）は取り込みません" % (sid, etree.QName(el).localname))
                continue
            key = "%s:%s" % (ref.sld_id, cnv.get("id"))
            tag = hints.get(key) or _shape_tag(edited, ref.part, nvpr)
            if not tag or tag in taken or (tag not in b["shapes"] and tag not in prev_slide):
                tag = new_id("h-", used_ids)
                report["assigned_shapes"][key] = tag
            taken.add(tag)
            items.append((tag, el))

        order, changed = [], False
        for tag, el in items:
            if tag in b["shapes"] and normalize(edited, erels, el, e_slides) == normalize(base, b["rels"], b["shapes"][tag], b_slides):
                order.append({"base": tag})
                continue
            entry = _store_shape(store, lid, sid, tag, edited, erels, el, e_slides)
            if entry is None:  # 保存できない図形(グラフ等)
                warn("スライド %s: グラフなど別パートを持つ図形はレイヤーで置き換えられません（Baseのまま）" % sid)
                if tag in b["shapes"]:
                    order.append({"base": tag})
                continue
            changed = True
            if tag in b["shapes"]:
                cur = shape_hash(base, b["rels"], b["shapes"][tag], b_slides)
                old = prev_slide.get(tag)
                # 前回と同じ内容のままなら、置き換えた時点のBase(見直し判定の基準)を引き継ぐ
                same = old is not None and old.get("norm") == entry["norm"]
                entry["base_hash"] = old["base_hash"] if same and "base_hash" in old else cur
                report["replaced"] += 1
            else:
                report["added"] += 1
            order.append(entry)
        present = {t for t, _ in items}
        removed = [t for t in b["shapes"] if t not in present]
        base_order = [t for t in b["order"] if t and t in b["shapes"] and t not in removed]
        if changed or removed or [o["base"] for o in order if "base" in o] != base_order:
            data["slides"][sid] = {"order": order, "removed": removed}
            report["changed_slides"] += 1
            report["removed"] += len(removed)
    for sid in bs:
        if sid not in seen and sid in prev["slides"]:
            data["slides"][sid] = prev["slides"][sid]  # 書き出しから外れていたスライドは前の内容を保つ
            if scope is None or sid in scope:
                warn("スライド %s が編集ファイルにありません（レイヤーの内容はそのまま）" % sid)
    store.save(lid, data)
    return report


def _store_shape(store: LayerStore, lid: str, sid: str, tag: str, pkg: Package, rels: Rels, el, slides) -> dict | None:
    e = copy.deepcopy(el)
    for nvpr in e.iter(qn("p:nvPr")):
        for x in nvpr.findall("p:custDataLst", NS):
            nvpr.remove(x)
    entries: list[dict] = []
    keys: dict[str, int] = {}
    for n in e.iter():
        if not isinstance(n.tag, str):
            continue
        for k, v in list(n.attrib.items()):
            if not k.startswith(RNS) or not v:
                continue
            rel = rels.get(v)
            if rel is None:
                continue
            key = rel_key(pkg, rel, slides)
            if key not in keys:
                if rel.external:
                    ent = {"type": rel.type, "target": rel.target, "external": True}
                elif rel.type == RT_SLIDE:
                    ent = {"type": rel.type, "slide": slides.get(rel.target)}
                elif rel.target not in pkg.parts or rels_path(rel.target) in pkg.parts:
                    return None  # 自分のリレーションを持つパート(グラフ・埋め込み等)は未対応
                else:
                    data = pkg.parts[rel.target]
                    h = sha1(data)
                    ext = Path(rel.target).suffix
                    store.assets.mkdir(exist_ok=True)
                    asset = store.assets / (h + ext)
                    if not asset.exists():
                        asset.write_bytes(data)
                    ent = {"type": rel.type, "sha1": h, "ext": ext, "content_type": pkg.content_type(rel.target)}
                keys[key] = len(entries)
                entries.append(ent)
            n.attrib[k] = "pbrel:%d" % keys[key]
    fn = "shapes/%s_%s.xml" % (sid, tag)
    d = store.dir / lid / "shapes"
    d.mkdir(parents=True, exist_ok=True)
    (store.dir / lid / fn).write_bytes(etree.tostring(e, xml_declaration=True, encoding="UTF-8", standalone=True))
    return {"own": tag, "file": fn, "rels": entries, "norm": sha1(normalize(pkg, rels, el, slides))}


# ---------------------------------------------------------------------- 適用(書き出し)
def apply(store: LayerStore, lid: str, pkg: Package) -> list[dict]:
    """Base資料のパッケージ(全スライド)にレイヤーを重ねる。pkg をその場で書き換える。

    返り値: 見直しが必要な図形 [{"slide", "shape", "reason"}]。
    """
    data = store.load(lid)
    slides = slide_of_part(pkg)
    part_of_slide = {v: k for k, v in slides.items()}
    media_by_hash = {sha1(b): n for n, b in pkg.parts.items() if n.startswith("ppt/media/")}
    stale: list[dict] = []
    for ref in slide_refs(pkg):
        sid = slides.get(ref.part)
        spec = data["slides"].get(sid) if sid else None
        if spec is None:
            continue
        root = pkg.xml(ref.part)
        rels = pkg.rels(ref.part)
        tree = root.find("p:cSld/p:spTree", NS)
        base_map, unknown = {}, []
        for el, cnv, nvpr in top_shapes(root):
            tag = _shape_tag(pkg, ref.part, nvpr)
            if tag and tag not in base_map:
                base_map[tag] = el
            else:
                unknown.append(el)
            tree.remove(el)
        by_key = {rel_key(pkg, r, slides): r.id for r in rels}

        def rid_for(ent: dict) -> str | None:
            if ent.get("external"):
                key = "%s|%s" % (ent["type"], ent["target"])
            elif "slide" in ent:
                target = part_of_slide.get(ent["slide"])
                if target is None:
                    return None
                key = "%s|slide:%s" % (ent["type"], ent["slide"])
            else:
                key = "%s|#%s" % (ent["type"], ent["sha1"])
            if key in by_key:
                return by_key[key]
            if ent.get("external"):
                rid = rels.add(ent["type"], ent["target"], external=True)
            elif "slide" in ent:
                rid = rels.add(ent["type"], target)
            else:
                part = media_by_hash.get(ent["sha1"])
                if part is None:
                    part = pkg.unique_name("ppt/media/pb_" + ent["sha1"][:12] + "_%d" + ent["ext"])
                    pkg.add_part(part, (store.assets / (ent["sha1"] + ent["ext"])).read_bytes(), ent.get("content_type"))
                    media_by_hash[ent["sha1"]] = part
                rid = rels.add(ent["type"], part)
            by_key[key] = rid
            return rid

        known = set()
        for o in spec["order"]:
            if "base" in o:
                known.add(o["base"])
                if o["base"] in base_map:
                    tree.append(base_map[o["base"]])
                continue
            tag = o["own"]
            known.add(tag)
            el = etree.parse(str(store.dir / lid / o["file"])).getroot()
            for n in el.iter():
                if not isinstance(n.tag, str):
                    continue
                for k, v in list(n.attrib.items()):
                    if k.startswith(RNS) and v.startswith("pbrel:"):
                        rid = rid_for(o["rels"][int(v[6:])])
                        if rid is None:  # リンク先のスライドが無い
                            if n.tag in (qn("a:hlinkClick"), qn("a:hlinkHover")):
                                n.getparent().remove(n)
                            else:
                                del n.attrib[k]
                        else:
                            n.attrib[k] = rid
            nvpr = next((x for x in el.iter(qn("p:nvPr"))), None)
            if nvpr is not None:
                write_tag(pkg, ref.part, rels, nvpr, TAG_SHAPE, tag)
            tree.append(el)
            if "base_hash" in o:
                if tag not in base_map:
                    stale.append({"slide": sid, "shape": tag, "reason": "Baseから削除"})
                elif shape_hash(pkg, pkg.rels(ref.part), base_map[tag], slides) != o["base_hash"]:
                    stale.append({"slide": sid, "shape": tag, "reason": "Baseが変更"})
        # レイヤーを作った後にBaseへ追加された図形・未対応の要素は残す(最前面)
        for tag, el in base_map.items():
            if tag not in known and tag not in spec.get("removed", []):
                tree.append(el)
        for el in unknown:
            tree.append(el)
        _dedupe_shape_ids(tree)
        pkg.set_xml(ref.part, root)
        pkg.set_rels(rels)
    pkg.prune()
    return stale


def _dedupe_shape_ids(tree: etree._Element) -> None:
    """1枚のスライド内で cNvPr id が重複しないようにする(重複は修復ダイアログの原因になる)。"""
    used: set[str] = set()
    cnvs = list(tree.iter(qn("p:cNvPr")))
    nums = [int(c.get("id")) for c in cnvs if (c.get("id") or "").isdigit()]
    nxt = max(nums, default=1) + 1
    for c in cnvs:
        if c.get("id") in used:
            c.set("id", str(nxt))
            nxt += 1
        used.add(c.get("id"))


def stale_of(store: LayerStore, lid: str, hashes: dict[str, dict[str, str]]) -> list[dict]:
    """適用せずに見直し対象を求める(Baseの図形ハッシュのキャッシュを使う)。"""
    out = []
    for sid, spec in store.load(lid)["slides"].items():
        if sid not in hashes:
            out.append({"slide": sid, "shape": None, "reason": "スライドがBaseから削除"})
            continue
        for o in spec["order"]:
            if "base_hash" not in o:
                continue
            cur = hashes[sid].get(o["own"])
            if cur is None:
                out.append({"slide": sid, "shape": o["own"], "reason": "Baseから削除"})
            elif cur != o["base_hash"]:
                out.append({"slide": sid, "shape": o["own"], "reason": "Baseが変更"})
    return out
