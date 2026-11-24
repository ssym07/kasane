"""書き出したPPTXの構造チェック(テストと手動確認で共用)。"""
from pptx import Presentation

from pbranch.deck import RID, TAG_SLIDE, read_tags, slide_refs
from pbranch.opc import NS, Package


# 複数のスライドから共有してよいパートの種類
SHARED_KINDS = {"slideLayout", "slideMaster", "notesMaster", "theme", "image", "media", "video", "audio", "hyperlink", "slide"}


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
    # スライド専用のパート(タグ・ノート・グラフなど)を複数のパートが参照していないこと(PowerPoint が修復を求める)
    owners: dict[str, set[str]] = {}
    for part in names:
        if part.endswith(".rels") or not part.endswith(".xml"):
            continue
        for r in pkg.rels(part):
            if not r.external and r.kind not in SHARED_KINDS and part.startswith(("ppt/slides/", "ppt/notesSlides/", "ppt/charts/", "ppt/tags/")):
                owners.setdefault(r.target, set()).add(part)
    for target, src in owners.items():
        if len(src) > 1:
            problems.append("shared part %s <- %s" % (target, sorted(src)))
    sld = [r.sld_id for r in slide_refs(pkg)]
    if len(sld) != len(set(sld)):
        problems.append("duplicate sldId")
    Presentation(path)  # python-pptx で開けること
    return problems


def slide_ids(path) -> list[str]:
    pkg = Package.open(path)
    return [read_tags(pkg, r.part, pkg.xml(r.part).find("p:cSld", NS)).get(TAG_SLIDE) for r in slide_refs(pkg)]
