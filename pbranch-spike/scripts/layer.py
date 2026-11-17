"""検証3: 図形単位レイヤーの抽出と適用。

  python layer.py extract <base.pptx> <variant.pptx> <layer_dir>
      base と variant を比べ、違う図形だけを layer_dir に保存する。
  python layer.py apply <base.pptx> <layer_dir> <out.pptx>
      base にレイヤーを重ねて PPTX を書き出す。Base 側が変わっていた図形は STALE として報告する。
  python layer.py verify <a.pptx> <b.pptx>
      2つのPPTXのスライド内容が(rIdの振り方を除いて)完全一致するか確認する。

レイヤーの中身:
  layer.json  スライド(sldId)ごとの図形の並び。各要素は {"base": id}(Baseを使う) か
              {"own": id}(レイヤーの図形で置き換え/追加)。Baseにあって並びにない図形は削除扱い。
  shapes/     置き換え・追加する図形のXML。リレーション参照は pbrel:N に置換してある。
  media/      Base に存在しない画像等(内容ハッシュ名)。
"""
import sys
import os
import json
import copy
import zipfile
import hashlib
import posixpath
from lxml import etree

P = "http://schemas.openxmlformats.org/presentationml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
NS = {"p": P, "r": R, "rel": PKG_REL}
RNS = "{%s}" % R


def sha(b):
    return hashlib.sha1(b).hexdigest()


class Deck:
    def __init__(self, path):
        self.z = zipfile.ZipFile(path)
        self.names = set(self.z.namelist())
        self._hash = {}
        pres = etree.fromstring(self.z.read("ppt/presentation.xml"))
        prels = self.rels("ppt/presentation.xml")
        self.slides = [(s.get("id"), prels[s.get(RNS + "id")]["target"]) for s in pres.findall("p:sldIdLst/p:sldId", NS)]

    def rels_path(self, part):
        d, f = posixpath.split(part)
        return posixpath.join(d, "_rels", f + ".rels")

    def rels(self, part):
        out = {}
        rp = self.rels_path(part)
        if rp in self.names:
            d = posixpath.dirname(part)
            for r in etree.fromstring(self.z.read(rp)).findall("rel:Relationship", NS):
                ext = r.get("TargetMode") == "External"
                tgt = r.get("Target") if ext else posixpath.normpath(posixpath.join(d, r.get("Target")))
                out[r.get("Id")] = {"type": r.get("Type"), "target": tgt, "external": ext}
        return out

    def part_hash(self, name):
        if name not in self._hash:
            self._hash[name] = sha(self.z.read(name))
        return self._hash[name]

    def rel_key(self, rel):
        """リレーションの同一性: 種類 + (内部なら内容ハッシュ / 外部ならURL)。"""
        if rel["external"] or rel["target"] not in self.names:
            return rel["type"] + "|" + rel["target"]
        return rel["type"] + "|#" + self.part_hash(rel["target"])


def items(root):
    """spTree直下の図形要素を返す。想定外の要素があれば中断する。"""
    tree = root.find("p:cSld/p:spTree", NS)
    out = []
    for el in tree:
        ln = etree.QName(el).localname
        if ln in ("nvGrpSpPr", "grpSpPr"):
            continue
        nv = el.find(".//p:cNvPr", NS)
        if nv is None:
            raise SystemExit("未対応の要素: %s" % ln)
        out.append((nv.get("id"), el))
    ids = [i for i, _ in out]
    if len(ids) != len(set(ids)):
        raise SystemExit("図形idが重複しているスライドがあります")
    return tree, out


def resolved(deck, rels, el):
    """rIdを内容ベースのキーに置き換えた正規化XML。図形の同一性判定に使う。"""
    e = copy.deepcopy(el)
    for n in e.iter():
        for k, v in list(n.attrib.items()):
            if k.startswith(RNS):
                n.attrib[k] = deck.rel_key(rels[v]) if v in rels else "?" + v
    return etree.tostring(e, method="c14n")


def frame(root):
    """図形を除いたスライドの外枠(背景・アニメーション・切替など)。"""
    f = copy.deepcopy(root)
    tree, its = items(f)
    for _, el in its:
        tree.remove(el)
    return f


# --------------------------------------------------------------------------- extract
def extract(base_path, var_path, out_dir):
    b, v = Deck(base_path), Deck(var_path)
    os.makedirs(os.path.join(out_dir, "shapes"), exist_ok=True)
    os.makedirs(os.path.join(out_dir, "media"), exist_ok=True)
    base_parts = {sid: part for sid, part in b.slides}
    base_hashes = {b.part_hash(n): n for n in b.names if not n.endswith("/")}
    layer = {"format": "pbranch-layer-spike/1", "slides": {}}
    if [s for s, _ in b.slides] != [s for s, _ in v.slides]:
        raise SystemExit("スライド構成(sldIdの並び)が違います。経路の違いはBranchで扱う想定です。")
    stat = {"base": 0, "own_replace": 0, "own_added": 0, "removed": 0, "media_added": 0}
    for sid, vpart in v.slides:
        bpart = base_parts[sid]
        broot, vroot = etree.fromstring(b.z.read(bpart)), etree.fromstring(v.z.read(vpart))
        brels, vrels = b.rels(bpart), v.rels(vpart)
        if resolved(b, brels, frame(broot)) != resolved(v, vrels, frame(vroot)):
            raise SystemExit("slide %s: 図形以外(背景/アニメーション等)に差分があります。このスパイクでは未対応" % sid)
        _, bits = items(broot)
        _, vits = items(vroot)
        bmap = {i: resolved(b, brels, el) for i, el in bits}
        order, slide_rels = [], {}
        for i, el in vits:
            if i in bmap and bmap[i] == resolved(v, vrels, el):
                order.append({"base": i})
                stat["base"] += 1
                continue
            e = copy.deepcopy(el)
            for n in e.iter():
                for k, val in list(n.attrib.items()):
                    if k.startswith(RNS) and val in vrels:  # 空のr:id等はそのまま残す
                        rel = vrels[val]
                        key = v.rel_key(rel)
                        tok = "pbrel:%d" % (list(slide_rels).index(key) if key in slide_rels else len(slide_rels))
                        if key not in slide_rels:
                            entry = {"type": rel["type"], "external": rel["external"]}
                            if rel["external"] or rel["target"] not in v.names:
                                entry["target"] = rel["target"]
                            else:
                                h = v.part_hash(rel["target"])
                                entry["sha1"] = h
                                entry["ext"] = posixpath.splitext(rel["target"])[1]
                                if h not in base_hashes:
                                    with open(os.path.join(out_dir, "media", h + entry["ext"]), "wb") as f:
                                        f.write(v.z.read(rel["target"]))
                                    stat["media_added"] += 1
                            slide_rels[key] = entry
                        n.attrib[k] = tok
            fn = "shapes/%s_%s.xml" % (sid, i)
            with open(os.path.join(out_dir, fn), "wb") as f:
                f.write(etree.tostring(e, xml_declaration=True, encoding="UTF-8"))
            item = {"own": i, "file": fn}
            if i in bmap:
                item["base_hash"] = sha(bmap[i])  # 置き換え時点のBase図形。後でBaseが変わったら検知する
                stat["own_replace"] += 1
            else:
                stat["own_added"] += 1
            order.append(item)
        removed = [i for i, _ in bits if i not in {x for x, _ in vits}]
        stat["removed"] += len(removed)
        base_order = [i for i, _ in bits if i not in removed]
        same_order = [o.get("base") or o["own"] for o in order if (o.get("base") or o["own"]) in bmap] == base_order
        if all("base" in o for o in order) and not removed and same_order:
            continue  # このスライドはBaseと同一
        layer["slides"][sid] = {"order": order, "removed": removed, "rels": list(slide_rels.values())}
    with open(os.path.join(out_dir, "layer.json"), "w", encoding="utf-8") as f:
        json.dump(layer, f, ensure_ascii=False, indent=1)
    print("extract:", stat, "slides with diff: %d/%d" % (len(layer["slides"]), len(v.slides)))


# --------------------------------------------------------------------------- apply
def apply(base_path, layer_dir, out_path):
    b = Deck(base_path)
    with open(os.path.join(layer_dir, "layer.json"), encoding="utf-8") as f:
        layer = json.load(f)
    replaced, added = {}, {}
    hash_to_part = {}
    for n in b.names:
        if n.startswith("ppt/media/"):
            hash_to_part[b.part_hash(n)] = n
    new_ext = set()
    stale, orphan = [], []
    for sid, part in b.slides:
        spec = layer["slides"].get(sid)
        if spec is None:
            continue
        root = etree.fromstring(b.z.read(part))
        rels = b.rels(part)
        tree, bits = items(root)
        bmap = dict(bits)
        bres = {i: sha(resolved(b, rels, el)) for i, el in bits}
        for _, el in bits:
            tree.remove(el)
        by_key = {b.rel_key(r): rid for rid, r in rels.items()}
        new_rels = []

        def rid_for(entry):
            if "sha1" in entry:
                key = entry["type"] + "|#" + entry["sha1"]
            else:
                key = entry["type"] + "|" + entry["target"]
            if key in by_key:
                return by_key[key]
            n = 1
            while "rId%d" % n in rels or any(x[0] == "rId%d" % n for x in new_rels):
                n += 1
            rid = "rId%d" % n
            if "sha1" in entry:
                tgt = hash_to_part.get(entry["sha1"])
                if tgt is None:
                    tgt = "ppt/media/pb_%s%s" % (entry["sha1"][:16], entry["ext"])
                    with open(os.path.join(layer_dir, "media", entry["sha1"] + entry["ext"]), "rb") as f:
                        added[tgt] = f.read()
                    hash_to_part[entry["sha1"]] = tgt
                    new_ext.add(entry["ext"].lstrip(".").lower())
                target = posixpath.relpath(tgt, posixpath.dirname(part))
            else:
                target = entry["target"]
            new_rels.append((rid, entry["type"], target, entry["external"]))
            by_key[key] = rid
            return rid

        for o in spec["order"]:
            if "base" in o:
                if o["base"] not in bmap:
                    orphan.append((sid, o["base"]))
                    continue
                tree.append(bmap[o["base"]])
                continue
            el = etree.parse(os.path.join(layer_dir, o["file"])).getroot()
            for n in el.iter():
                for k, val in list(n.attrib.items()):
                    if k.startswith(RNS) and val.startswith("pbrel:"):
                        n.attrib[k] = rid_for(spec["rels"][int(val[6:])])
            tree.append(el)
            if "base_hash" in o and bres.get(o["own"]) != o["base_hash"]:
                stale.append((sid, o["own"], "Baseから削除" if o["own"] not in bres else "Baseが変更"))
        # レイヤー抽出後にBaseへ追加された図形は末尾(最前面)に残す
        known = {o.get("base") or o["own"] for o in spec["order"]} | set(spec["removed"])
        for i, el in bits:
            if i not in known:
                tree.append(el)
        replaced[part] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
        if new_rels:
            rp = b.rels_path(part)
            rroot = etree.fromstring(b.z.read(rp))
            for rid, typ, target, external in new_rels:
                r = etree.SubElement(rroot, "{%s}Relationship" % PKG_REL)
                r.set("Id", rid)
                r.set("Type", typ)
                r.set("Target", target)
                if external:
                    r.set("TargetMode", "External")
            replaced[rp] = etree.tostring(rroot, xml_declaration=True, encoding="UTF-8", standalone=True)
    if new_ext:
        CT = "http://schemas.openxmlformats.org/package/2006/content-types"
        ct = etree.fromstring(b.z.read("[Content_Types].xml"))
        have = {d.get("Extension").lower() for d in ct.findall("{%s}Default" % CT)}
        import mimetypes
        for e in new_ext - have:
            d = etree.Element("{%s}Default" % CT)
            d.set("Extension", e)
            d.set("ContentType", mimetypes.guess_type("x." + e)[0] or "application/octet-stream")
            ct.insert(0, d)
        replaced["[Content_Types].xml"] = etree.tostring(ct, xml_declaration=True, encoding="UTF-8", standalone=True)
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as out:
        for info in b.z.infolist():
            data = replaced.get(info.filename, None)
            out.writestr(info, b.z.read(info.filename) if data is None else data)
        for name, data in added.items():
            out.writestr(name, data)
    print("apply: wrote %s (slides patched: %d, media added: %d)" % (out_path, len(layer["slides"]), len(added)))
    for sid, i, why in stale:
        print("  STALE  slide %s shape %s: %s -> レイヤー側の見直しが必要" % (sid, i, why))
    for sid, i in orphan:
        print("  GONE   slide %s shape %s: Baseから削除された共有図形" % (sid, i))
    return stale


# --------------------------------------------------------------------------- verify
def verify(a_path, b_path):
    a, b = Deck(a_path), Deck(b_path)
    ok = [s for s, _ in a.slides] == [s for s, _ in b.slides]
    bad = []
    for (sid, pa), (_, pb) in zip(a.slides, b.slides):
        ra, rb = etree.fromstring(a.z.read(pa)), etree.fromstring(b.z.read(pb))
        if resolved(a, a.rels(pa), ra) != resolved(b, b.rels(pb), rb):
            bad.append(sid)
    print("verify: slides=%d order_same=%s mismatched=%s" % (len(a.slides), ok, bad or "none"))
    return ok and not bad


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "extract":
        extract(*sys.argv[2:5])
    elif cmd == "apply":
        apply(*sys.argv[2:5])
    elif cmd == "verify":
        sys.exit(0 if verify(*sys.argv[2:4]) else 1)
