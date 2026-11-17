"""書き出したPPTXの構造チェック(テストと手動確認で共用)。"""
from pptx import Presentation

from pbranch.deck import RID, TAG_SLIDE, read_tags, slide_refs
from pbranch.opc import NS, Package


def check_package(path) -> list[str]:
    pkg = Package.open(path)
    problems = []
    names = set(pkg.parts)
    for part in ["", *names]:
        if part.endswith(".rels") or part == "[Content_Types].xml":
            continue
        rels = pkg.rels(part)
        for r in rels:
            if not r.external and r.target not in names:
                problems.append("dangling rel %s %s -> %s" % (part, r.id, r.target))
        if part.endswith(".xml"):
            ids = rels.ids()
            for el in pkg.xml(part).iter():
                if isinstance(el.tag, str):
                    for k, v in el.attrib.items():
                        if k.startswith("{%s}" % NS["r"]) and v and v not in ids:
                            problems.append("undefined r:id %s in %s" % (v, part))
    for n in names:
        if not n.endswith("/") and n != "[Content_Types].xml" and pkg.content_type(n) is None:
            problems.append("no content type: %s" % n)
    sld = [r.sld_id for r in slide_refs(pkg)]
    if len(sld) != len(set(sld)):
        problems.append("duplicate sldId")
    Presentation(path)  # python-pptx で開けること
    return problems


def slide_ids(path) -> list[str]:
    pkg = Package.open(path)
    return [read_tags(pkg, r.part, pkg.xml(r.part).find("p:cSld", NS)).get(TAG_SLIDE) for r in slide_refs(pkg)]
