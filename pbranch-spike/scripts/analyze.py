"""PPTXに埋めたIDの生存状況を一覧する。

usage: python analyze.py <file.pptx> [...]
各スライドについて: 順序, sldId, パート名, スライドタグ, 独自ext, p14:creationId
各図形について   : cNvPr id, name, descr, 図形タグ, a16:creationId, 段落ごとのrun数とテキスト
"""
import sys
import zipfile
import posixpath
from lxml import etree

NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "p14": "http://schemas.microsoft.com/office/powerpoint/2010/main",
    "a16": "http://schemas.microsoft.com/office/drawing/2014/main",
    "pb": "https://example.invalid/pbranch/2026",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
}


def rels(z, part):
    d, f = posixpath.split(part)
    path = posixpath.join(d, "_rels", f + ".rels")
    if path not in z.namelist():
        return {}
    root = etree.fromstring(z.read(path))
    out = {}
    for r in root.findall("rel:Relationship", NS):
        out[r.get("Id")] = (r.get("Type").rsplit("/", 1)[-1], posixpath.normpath(posixpath.join(d, r.get("Target"))))
    return out


def tags_of(z, part_rels, el):
    """el直下の custDataLst/tags を辿って {name: val} を返す。"""
    out = {}
    for t in el.findall("p:custDataLst/p:tags", NS):
        rid = t.get("{%s}id" % NS["r"])
        if rid in part_rels and part_rels[rid][1] in z.namelist():
            root = etree.fromstring(z.read(part_rels[rid][1]))
            for tag in root.findall("p:tag", NS):
                out[tag.get("name")] = tag.get("val")
        else:
            out["<broken rel %s>" % rid] = ""
    return out


def analyze(path):
    z = zipfile.ZipFile(path)
    pres = etree.fromstring(z.read("ppt/presentation.xml"))
    prels = rels(z, "ppt/presentation.xml")
    result = []
    for sldId in pres.findall("p:sldIdLst/p:sldId", NS):
        part = prels[sldId.get("{%s}id" % NS["r"])][1]
        root = etree.fromstring(z.read(part))
        srels = rels(z, part)
        csld = root.find("p:cSld", NS)
        slide = {
            "sldId": sldId.get("id"),
            "part": part,
            "tags": tags_of(z, srels, csld),
            "pb_ext": root.xpath("string(.//pb:slideId/@val)", namespaces=NS),
            "creationId": root.xpath("string(.//p14:creationId/@val)", namespaces=NS),
            "shapes": [],
        }
        for nv in root.xpath(".//p:cNvPr", namespaces=NS):
            sp = nv.getparent().getparent()
            if sp.tag.endswith("}spTree"):
                continue
            nvpr = nv.getparent().find("p:nvPr", NS)
            paras = []
            for para in sp.findall("p:txBody/a:p", NS):
                runs = para.findall("a:r", NS)
                paras.append((len(runs), "".join(r.findtext("a:t", "", NS) for r in runs)))
            slide["shapes"].append({
                "kind": etree.QName(sp).localname,
                "id": nv.get("id"),
                "name": nv.get("name"),
                "descr": nv.get("descr"),
                "tags": tags_of(z, srels, nvpr) if nvpr is not None else {},
                "creationId": nv.xpath("string(.//a16:creationId/@id)", namespaces=NS),
                "paras": paras,
            })
        result.append(slide)
    return result


def report(path):
    print("=" * 78)
    print(path)
    app = zipfile.ZipFile(path).read("docProps/app.xml").decode("utf-8", "replace")
    i = app.find("<Application>")
    print("  app:", app[i + 13: app.find("</Application>")] if i >= 0 else "?")
    for n, s in enumerate(analyze(path), 1):
        print("-- #%d sldId=%s %s" % (n, s["sldId"], s["part"]))
        print("   slideTag=%s  pbExt=%r  p14:creationId=%s" % (s["tags"] or "-", s["pb_ext"] or "-", s["creationId"] or "-"))
        for sh in s["shapes"]:
            print("   [%s id=%s] name=%r descr=%r tag=%s a16=%s" % (
                sh["kind"], sh["id"], sh["name"], sh["descr"], sh["tags"] or "-", sh["creationId"] or "-"))
            for nr, text in sh["paras"]:
                print("        runs=%d %r" % (nr, text))


if __name__ == "__main__":
    for p in sys.argv[1:]:
        report(p)
