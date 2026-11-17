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
    from pbranch.deck import clone_slide
    from lxml import etree
    from pbranch.opc import qn, RT

    ref = slide_refs(pkg)[index]
    new = clone_slide(pkg, ref.part)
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


def test_descriptions(proj, tmp_path):
    sid = proj.slides[1]["id"]
    proj.set_description(sid, "  背景の説明。結果の前に置く  ")
    proj.save()
    p = Project(proj.root)
    assert p.descriptions == {sid: "背景の説明。結果の前に置く"}
    assert p.to_dict()["slides"][1]["description"] == "背景の説明。結果の前に置く"
    assert p.to_dict()["slides"][0]["description"] == ""
    r = p.duplicate_slide(sid)  # 複製すると説明も引き継ぐ
    assert Project(proj.root).descriptions[r["slide"]] == "背景の説明。結果の前に置く"
    p = Project(proj.root)
    p.set_description(sid, "")
    p.save()
    assert sid not in Project(proj.root).descriptions
    with pytest.raises(ProjectError):
        p.set_description("s-none", "x")
    # 説明は書き出したPPTXには入らない
    out, _ = export_branch(p, "main", tmp_path / "o.pptx")
    assert not any("背景の説明".encode() in b for b in Package.open(out).parts.values())


def test_merge_into(proj):
    n = nodes(proj)
    extra = proj.add_node(proj.slides[2]["id"])["id"]
    proj.create_branch("dev")
    proj.set_branch_nodes("dev", [n[0], extra])
    # main の #4 に合流 → #4, #5 を引き継ぐ
    assert proj.merge_options("dev", n[3]) == [{"branches": ["main"], "nodes": n[3:], "ok": True}]
    assert proj.merge_into("dev", n[3]) == n[3:]
    assert proj.branch("dev")["nodes"] == [n[0], extra] + n[3:]
    with pytest.raises(ProjectError, match="既に"):
        proj.merge_into("dev", n[4])
    # 続きが違うBranchが2つあるときは指定が必要
    proj.create_branch("alt")
    proj.set_branch_nodes("alt", [n[1], n[4]])
    proj.create_branch("x")
    proj.set_branch_nodes("x", [extra])
    with pytest.raises(ProjectError, match="複数"):
        proj.merge_into("x", n[1])
    assert proj.merge_into("x", n[1], follow="alt") == [n[1], n[4]]
    # 既に通ったスライドを含む続きには合流できない
    proj.create_branch("y")
    proj.set_branch_nodes("y", [n[4]])
    with pytest.raises(ProjectError, match="合流できません"):
        proj.merge_into("y", n[3])


def _flow_ok(p):
    pos = {n["id"]: n for n in p.nodes}
    for e in p.edges():
        if pos[e["target"]]["x"] < pos[e["source"]]["x"] + 260:
            return False
    for a in p.nodes:
        for b in p.nodes:
            if a is not b and abs(a["x"] - b["x"]) < 234 and abs(a["y"] - b["y"]) < 110:
                return False
    return True


def test_fix_flow_after_merge(proj):
    n = nodes(proj)
    proj.auto_layout()
    proj.save()
    # 合流先(main の #3)より右に置いた2枚を通る Branch を作り、#3 に合流させる
    a = proj.add_node(proj.slides[0]["id"], x=600, y=300)["id"]
    b = proj.add_node(proj.slides[1]["id"], x=900, y=300)["id"]
    proj.create_branch("purple")
    proj.set_branch_nodes("purple", [a, b])
    proj.merge_into("purple", n[2])
    before = {x["id"]: (x["x"], x["y"]) for x in proj.nodes}
    proj.save()
    p = Project(proj.root)
    assert _flow_ok(p)
    after = {x["id"]: (x["x"], x["y"]) for x in p.nodes}
    assert after[a] == before[a] and after[b] == before[b]  # 正しい位置のノードは動かさない
    assert after[n[0]] == before[n[0]] and after[n[1]] == before[n[1]]
    assert after[n[2]][0] >= before[b][0] + 260  # 合流先は合流元より右へ
    assert after[n[3]][0] > after[n[2]][0] and after[n[4]][0] > after[n[3]][0]  # 続きも一緒にずれる


def test_drag_positions_are_respected(tmp_path, deck):
    from fastapi.testclient import TestClient

    from pbranch.server import create_app

    p = Project.create(tmp_path / "q.pbranch", deck)
    c = TestClient(create_app(p.root))
    n = nodes(p)
    d = c.put("/api/nodes/positions", json={"positions": {n[1]: {"x": -500, "y": 0}}}).json()
    assert next(x for x in d["nodes"] if x["id"] == n[1])["x"] == -500  # ドラッグは自動でずらさない
