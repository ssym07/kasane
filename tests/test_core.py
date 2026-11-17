import json
import shutil

import pytest
from integrity import check_package, slide_ids
from pptx import Presentation

from pbranch.deck import TAG_SLIDE, assign_ids, read_tags, slide_refs
from pbranch.export import export_branch
from pbranch.opc import NS, Package
from pbranch.project import Project, ProjectError

from conftest import SAMPLE


@pytest.fixture
def proj(tmp_path, deck) -> Project:
    return Project.create(tmp_path / "p.pbranch", deck)


def nodes(p):
    return [n["id"] for n in p.nodes]


def test_init_assigns_unique_ids(proj):
    assert len(proj.slides) == 5
    assert len({s["id"] for s in proj.slides}) == 5
    shape_ids = [h for s in proj.slides for h in s["shapes"]]
    assert len(shape_ids) == len(set(shape_ids))
    assert proj.branch("main")["nodes"] == nodes(proj)
    assert check_package(proj.base_path) == []
    assert slide_ids(proj.base_path) == [s["id"] for s in proj.slides]


def test_reimport_of_tagged_base_is_stable(proj):
    registry, report = assign_ids(Package.open(proj.base_path), proj.slides)
    assert [s["id"] for s in registry] == [s["id"] for s in proj.slides]
    assert [s["shapes"] for s in registry] == [s["shapes"] for s in proj.slides]
    assert report.new_slides == [] and report.new_shapes == 0 and report.deleted_slides == []


def test_branch_fork_merge_and_export(proj, tmp_path):
    n = nodes(proj)
    proj.set_branch_nodes("main", [n[0], n[1], n[4]])
    proj.create_branch("dev", "main", until=n[0])
    proj.set_branch_nodes("dev", [n[0], n[2], n[3], n[4]])  # n[4] で合流
    proj.save()
    edges = {(e["source"], e["target"]): e["branches"] for e in proj.edges()}
    assert edges[(n[0], n[1])] == ["main"] and edges[(n[3], n[4])] == ["dev"]
    for b in ["main", "dev"]:
        out, _ = export_branch(proj, b, tmp_path / ("%s.pptx" % b))
        assert check_package(out) == []
        assert slide_ids(out) == [s["id"] for _, s in proj.path_slides(b)]
    # main は3枚目(ハイパーリンク元)を含まない、dev は含む(リンク先1枚目も含む)
    assert len(Presentation(tmp_path / "main.pptx").slides) == 3
    assert len(Presentation(tmp_path / "dev.pptx").slides) == 4


def test_export_drops_link_to_removed_slide(proj, tmp_path):
    n = nodes(proj)
    proj.set_branch_nodes("main", [n[1], n[2]])  # リンク先の1枚目を外す
    out, _ = export_branch(proj, "main", tmp_path / "o.pptx")
    assert check_package(out) == []


def test_same_slide_twice_is_cloned(proj, tmp_path):
    n = nodes(proj)
    again = proj.add_node(proj.slides[0]["id"])
    proj.set_branch_nodes("main", [n[0], n[1], again["id"]])
    out, mapping = export_branch(proj, "main", tmp_path / "o.pptx")
    assert check_package(out) == []
    prs = Presentation(out)
    assert [s.shapes.title.text for s in prs.slides] == ["Slide 1", "Slide 2", "Slide 1"]
    assert prs.slides[2].notes_slide.notes_text_frame.text == "note 1"
    assert len({m["sldId"] for m in mapping}) == 3
    rec = json.loads((proj.root / "exports" / "o.export.json").read_text())
    assert [m["node"] for m in rec["slides"]] == [n[0], n[1], again["id"]]


def test_cycle_and_duplicates_rejected(proj):
    n = nodes(proj)
    proj.create_branch("dev")
    with pytest.raises(ProjectError, match="循環"):
        proj.set_branch_nodes("dev", [n[1], n[0]])
    assert proj.branch("dev")["nodes"] == []  # ロールバック
    with pytest.raises(ProjectError, match="2回"):
        proj.set_branch_nodes("dev", [n[0], n[0]])
    with pytest.raises(ProjectError, match="同名"):
        proj.create_branch("main")


def test_connect(proj):
    n = nodes(proj)
    proj.create_branch("dev", "main", until=n[0])
    extra = proj.add_node(proj.slides[2]["id"])["id"]
    proj.connect("dev", n[0], extra)  # 経路にないノード: 挿入
    assert proj.branch("dev")["nodes"] == [n[0], extra]
    proj.connect("main", n[1], n[4])  # 後ろのノード: 間をスキップ
    assert proj.branch("main")["nodes"] == [n[0], n[1], n[4]]
    with pytest.raises(ProjectError):
        proj.connect("main", n[4], n[0])


def _duplicate_slide(pkg: Package, index: int) -> None:
    """PowerPointの「スライドの複製」を模す: パートとタグ参照をそのままコピーし、新しい sldId で末尾に追加。"""
    from pbranch.export import _clone_slide
    from lxml import etree
    from pbranch.opc import qn, RT

    ref = slide_refs(pkg)[index]
    new = _clone_slide(pkg, ref.part)
    pres = pkg.xml("ppt/presentation.xml")
    prels = pkg.rels("ppt/presentation.xml")
    rid = prels.add(RT + "slide", new)
    lst = pres.find("p:sldIdLst", NS)
    next_id = max(int(x.get("id")) for x in lst) + 1
    e = etree.SubElement(lst, qn("p:sldId"))
    e.set("id", str(next_id))
    e.set("{%s}id" % NS["r"], rid)
    pkg.set_xml("ppt/presentation.xml", pres)
    pkg.set_rels(prels)


def test_sync_detects_duplicate_and_new(proj, tmp_path):
    edited = tmp_path / "edited.pptx"
    export_branch(proj, None, edited)
    pkg = Package.open(edited)
    _duplicate_slide(pkg, 1)
    pkg.save(edited)
    prs = Presentation(edited)  # 新規スライド(タグなし)を追加
    prs.slides.add_slide(prs.slide_layouts[5]).shapes.title.text = "New"
    prs.save(edited)

    before = [s["id"] for s in proj.slides]
    report = proj.sync_base(edited)
    assert report["deleted_slides"] == []
    assert len(report["new_slides"]) == 1
    assert [d["from"] for d in report["duplicated_slides"]] == [before[1]]
    assert [s["id"] for s in proj.slides][:5] == before
    assert len(proj.slides) == 7
    # 新しいスライドはどのBranchにも属さないノードになる
    assert len(proj.nodes) == 7 and len(proj.branch("main")["nodes"]) == 5
    # 複製の図形IDも元と被らない
    shape_ids = [h for s in proj.slides for h in s["shapes"]]
    assert len(shape_ids) == len(set(shape_ids))
    assert check_package(proj.base_path) == []
    # 再同期しても安定
    report = proj.sync_base(proj.base_path.parent / "base.pptx")
    assert report["new_slides"] == [] and report["duplicated_slides"] == []


def test_sync_refuses_partial_deck(proj, tmp_path):
    n = nodes(proj)
    proj.set_branch_nodes("main", n[:2])
    out, _ = export_branch(proj, "main", tmp_path / "m.pptx")
    with pytest.raises(ProjectError, match="消えます"):
        proj.sync_base(out)
    report = proj.sync_base(out, allow_delete=True)
    assert len(report["deleted_slides"]) == 3
    assert any(i["level"] == "warning" for i in proj.issues())


@pytest.mark.skipif(not SAMPLE.exists(), reason="pbranch-spike/sample.pptx がない")
def test_real_sample(tmp_path):
    p = Project.create(tmp_path / "s.pbranch", SAMPLE)
    n = nodes(p)
    p.set_branch_nodes("main", n[:3] + n[8:])
    p.create_branch("dev", "main", until=n[0])
    p.set_branch_nodes("dev", [n[0]] + n[3:8] + [p.add_node(p.slides[1]["id"])["id"]] + n[8:])
    p.save()
    for b in ["main", "dev"]:
        out, _ = export_branch(p, b)
        assert check_package(out) == []
        assert slide_ids(out) == [s["id"] for _, s in p.path_slides(b)]
