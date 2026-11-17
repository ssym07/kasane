"""検証2: 2つのPPTX(例: 日本語版/英語版)の差分を図形単位で分類する。

usage: python compare_layers.py <base.pptx> <variant.pptx> [-v]

図形の対応付け: 同じ順位のスライド同士で、cNvPr id が一致する図形を同一とみなす。
図形ごとの分類:
  same      完全一致
  text      テキスト(a:t)だけが違う。段落数は同じ          -> テキストPatchで済む
  text+para テキストが違い段落数も違う                      -> 段落単位Patchなら可
  fmt       テキスト以外の書式/属性が違う(位置サイズは同じ)
  geom      位置・サイズが違う
  media     参照している画像等の中身が違う
  added / removed  片方にしかない
"""
import sys
import zipfile
import posixpath
import hashlib
import copy
from collections import Counter
from lxml import etree

NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "p14": "http://schemas.microsoft.com/office/powerpoint/2010/main",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
}
A = "{%s}" % NS["a"]
RNS = "{%s}" % NS["r"]


def rels(z, part):
    d, f = posixpath.split(part)
    path = posixpath.join(d, "_rels", f + ".rels")
    out = {}
    if path in z.namelist():
        for r in etree.fromstring(z.read(path)).findall("rel:Relationship", NS):
            tgt = r.get("Target")
            if r.get("TargetMode") != "External":
                tgt = posixpath.normpath(posixpath.join(d, tgt))
            out[r.get("Id")] = (r.get("Type").rsplit("/", 1)[-1], tgt)
    return out


def slides(z):
    pres = etree.fromstring(z.read("ppt/presentation.xml"))
    prels = rels(z, "ppt/presentation.xml")
    for s in pres.findall("p:sldIdLst/p:sldId", NS):
        yield s.get("id"), prels[s.get(RNS + "id")][1]


def top_shapes(root):
    tree = root.find("p:cSld/p:spTree", NS)
    return [el for el in tree if etree.QName(el).localname in ("sp", "pic", "graphicFrame", "grpSp", "cxnSp", "contentPart")]


def paras(el):
    return ["".join(t.text or "" for t in p.iter(A + "t")) for p in el.iter(A + "p")]


def geom(el):
    x = el.find(".//a:xfrm", NS)
    if x is None:
        x = el.find("p:xfrm", NS)
    if x is None:
        return None
    off, ext = x.find("a:off", NS), x.find("a:ext", NS)
    return tuple(int(v) for v in ((off.get("x"), off.get("y")) if off is not None else (0, 0)) +
                 ((ext.get("cx"), ext.get("cy")) if ext is not None else (0, 0)))


def media(z, srels, el):
    out = []
    for node in el.iter():
        for k, v in node.attrib.items():
            if k.startswith(RNS) and v in srels:
                typ, tgt = srels[v]
                if tgt in z.namelist():
                    out.append((typ, hashlib.sha1(z.read(tgt)).hexdigest()[:10]))
                else:
                    out.append((typ, tgt))
    return out


NOISE_ATTRS = ("lang", "altLang", "dirty", "err", "smtClean")


def skeleton(el):
    """テキスト・位置・rId・校正系属性を除いた構造。runの分割差を吸収するためrunは書式集合に畳む。"""
    e = copy.deepcopy(el)
    for x in e.iter(A + "xfrm"):
        x.getparent().remove(x)
    for p in e.iter(A + "p"):
        fmts = set()
        for r in list(p):
            ln = etree.QName(r).localname
            if ln in ("r", "br", "fld"):
                rpr = r.find(A + "rPr")
                if rpr is not None:
                    for a in NOISE_ATTRS:
                        rpr.attrib.pop(a, None)
                    fmts.add(etree.tostring(rpr, method="c14n"))
                p.remove(r)
            elif ln == "endParaRPr":
                p.remove(r)
        for i, f in enumerate(sorted(fmts)):
            etree.SubElement(p, "fmt").text = hashlib.sha1(f).hexdigest()[:8]
    for node in e.iter():
        for k in list(node.attrib):
            if k.startswith(RNS):
                node.attrib[k] = "rId"
    return etree.tostring(e, method="c14n")


def struct_only(el):
    """書式も無視して、段落数だけを残した粗い構造(=書式差かどうかの切り分け用)は使わない。"""
    return None


def describe(z, srels, el):
    nv = el.find(".//p:cNvPr", NS)
    ph = el.find(".//p:nvPr/p:ph", NS)
    return {
        "kind": etree.QName(el).localname,
        "id": nv.get("id"), "name": nv.get("name"),
        "ph": (ph.get("type") or "body") if ph is not None else None,
        "paras": paras(el), "geom": geom(el), "media": media(z, srels, el), "skel": skeleton(el),
        "n_sub": len(el.findall(".//p:cNvPr", NS)) - 1,
        "has_tbl": el.find(".//a:tbl", NS) is not None,
    }


def classify(b, v):
    tags = []
    if b["paras"] != v["paras"]:
        tags.append("text" if len(b["paras"]) == len(v["paras"]) else "text+para")
    if b["geom"] != v["geom"]:
        tags.append("geom")
    if b["media"] != v["media"]:
        tags.append("media")
    if b["skel"] != v["skel"]:
        tags.append("fmt")
    return tags or ["same"]


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    verbose = "-v" in sys.argv
    zb, zv = zipfile.ZipFile(args[0]), zipfile.ZipFile(args[1])
    sb, sv = list(slides(zb)), list(slides(zv))
    print("slides: base=%d variant=%d  sldId一致=%s" % (len(sb), len(sv), [x[0] for x in sb] == [x[0] for x in sv]))
    total = Counter()
    slide_class = Counter()
    rows = []
    for n, ((idb, pb), (idv, pv)) in enumerate(zip(sb, sv), 1):
        rb, rv = etree.fromstring(zb.read(pb)), etree.fromstring(zv.read(pv))
        relb, relv = rels(zb, pb), rels(zv, pv)
        db = {d["id"]: d for d in (describe(zb, relb, e) for e in top_shapes(rb))}
        dv = {d["id"]: d for d in (describe(zv, relv, e) for e in top_shapes(rv))}
        layout_same = [t for t in relb.values() if t[0] == "slideLayout"] == [t for t in relv.values() if t[0] == "slideLayout"]
        cnt = Counter()
        detail = []
        for sid in sorted(set(db) | set(dv), key=int):
            if sid not in dv:
                c = ["removed"]
            elif sid not in db:
                c = ["added"]
            else:
                c = classify(db[sid], dv[sid])
                if db[sid]["kind"] != dv[sid]["kind"]:
                    c = ["kind-changed"]
            key = "+".join(c)
            cnt[key] += 1
            total[key] += 1
            d = db.get(sid) or dv.get(sid)
            detail.append((sid, d["kind"], d["ph"], d["name"], key, db.get(sid), dv.get(sid)))
        keys = set(cnt)
        if keys <= {"same"}:
            sc = "A 同一"
        elif keys <= {"same", "text"}:
            sc = "B テキストPatchのみ"
        elif keys <= {"same", "text", "text+para", "text+fmt", "text+para+fmt", "fmt"}:
            sc = "C テキスト+段落/書式Patch"
        elif not (keys & {"added", "removed", "kind-changed"}):
            sc = "D 位置サイズ/画像も変更"
        else:
            sc = "E 図形の増減あり"
        if not layout_same:
            sc += " (レイアウト違い)"
        slide_class[sc[:1]] += 1
        rows.append((n, idb, idv, sc, dict(cnt), detail))

    for n, idb, idv, sc, cnt, detail in rows:
        print("#%-2d sldId %s/%s  %-28s %s" % (n, idb, idv, sc, cnt))
        if verbose:
            for sid, kind, ph, name, key, b, v in detail:
                if key == "same":
                    continue
                print("     [%s id=%s ph=%s] %r -> %s" % (kind, sid, ph, name, key))
                if b and v and b["geom"] != v["geom"]:
                    print("        geom %s -> %s" % (b["geom"], v["geom"]))
                if b and v and b["paras"] != v["paras"]:
                    print("        paras %d -> %d" % (len(b["paras"]), len(v["paras"])))
    print("\n== スライド分類 ==")
    for k in sorted(slide_class):
        print("  %s: %d" % (k, slide_class[k]))
    print("== 図形分類(トップレベル図形) ==")
    for k, v in total.most_common():
        print("  %-16s %d" % (k, v))


if __name__ == "__main__":
    main()
