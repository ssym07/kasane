import os
import time

import pytest
from integrity import check_package, slide_ids
from lxml import etree
from pptx import Presentation

from pbranch.deck import RID
from pbranch.edit import EditSession
from pbranch.export import export_branch
from pbranch.opc import NS, Package
from pbranch.project import Project
from test_core import _duplicate_slide


@pytest.fixture
def proj(tmp_path, deck) -> Project:
    return Project.create(tmp_path / "p.pbranch", deck)


def titles(path):
    return [s.shapes.title.text if s.shapes.title is not None else "" for s in Presentation(path).slides]


def test_blank_slide_middle_and_end(proj):
    n = [x["id"] for x in proj.nodes]
    lay = proj.layouts()
    assert any(l["type"] == "titleOnly" for l in lay)
    r = proj.add_blank_slide(title="新しいスライド", branch="main", after=n[1])
    p = Project(proj.root)
    assert p.branch("main")["nodes"] == n[:2] + [r["node"]] + n[2:]
    assert [s["id"] for s in p.slides].index(r["slide"]) == 2  # Base でも2枚目の後ろ
    assert check_package(p.base_path) == []
    r2 = p.add_blank_slide(layout=lay[0]["name"], branch="main")  # 末尾
    p = Project(proj.root)
    assert p.branch("main")["nodes"][-1] == r2["node"]
    out, _ = export_branch(p, "main", proj.root / "exports" / "m.pptx")
    assert check_package(out) == []
    assert titles(out)[2] == "新しいスライド" and len(titles(out)) == 7


def _save(path, mutate):
    mutate(path)
    st = os.stat(path)
    os.utime(path, (st.st_atime, st.st_mtime + 2))


def _move_slide(path, frm, to):
    pkg = Package.open(path)
    pres = pkg.xml("ppt/presentation.xml")
    lst = pres.find("p:sldIdLst", NS)
    e = lst[frm]
    lst.remove(e)
    lst.insert(to, e)
    pkg.set_xml("ppt/presentation.xml", pres)
    pkg.save(path)


def test_branch_edit_session(proj):
    n = [x["id"] for x in proj.nodes]
    proj.create_branch("dev")
    proj.set_branch_nodes("dev", [n[0], n[2], n[4]])
    proj.save()
    s = EditSession(proj.root)
    f = s.start(open_app=False, branch="dev")["file"]
    assert titles(f) == ["Slide 1", "Slide 3", "Slide 5"]

    def edit(path):
        prs = Presentation(path)
        prs.slides[1].shapes.title.text = "Slide 3 edited"
        prs.slides.add_slide(prs.slide_layouts[5]).shapes.title.text = "Added in PPT"
        lst = prs.slides._sldIdLst  # 3枚目(Slide 5)をこのBranchから削除
        prs.part.drop_rel(lst[2].rId)
        lst.remove(lst[2])
        prs.save(path)
        _move_slide(path, 2, 1)  # 追加したスライドを2枚目へ

    _save(f, edit)
    assert s.check(now=time.time() + 10), s.load()["error"]
    p = Project(proj.root)
    dev = p.branch("dev")["nodes"]
    assert [p.slide(p.node(x)["slide"])["title"] for x in dev] == ["Slide 1", "Added in PPT", "Slide 3 edited"]
    assert dev[0] == n[0] and dev[2] == n[2]
    assert p.branch("main")["nodes"] == n  # 他のBranchはそのまま
    assert len(p.slides) == 6  # Slide 5 は Base に残り、追加分が増える
    # 追加したスライドは、Branch上で直前にあるスライド(Slide 1)の後ろに入る
    assert titles(p.base_path) == ["Slide 1", "Added in PPT", "Slide 2", "Slide 3 edited", "Slide 4", "Slide 5"]
    assert check_package(p.base_path) == []
    assert slide_ids(p.base_path) == [x["id"] for x in p.slides]
    new_node = dev[1]

    # 開いたまま2回目の保存: 追加スライドにタグが無くても同じスライド・ノードのまま
    def edit2(path):
        prs = Presentation(path)
        prs.slides[1].shapes.title.text = "Added v2"
        prs.save(path)

    _save(f, edit2)
    assert s.check(now=time.time() + 10), s.load()["error"]
    p = Project(proj.root)
    assert p.branch("dev")["nodes"] == dev and len(p.slides) == 6
    assert p.slide(p.node(new_node)["slide"])["title"] == "Added v2"
    ids = [h for x in p.slides for h in x["shapes"]]
    assert len(ids) == len(set(ids))

    # PowerPointで複製(タグも写る)したスライドは新しいスライドになる
    def dup(path):
        pkg = Package.open(path)
        _duplicate_slide(pkg, 0)
        pkg.save(path)

    _save(f, dup)
    assert s.check(now=time.time() + 10), s.load()["error"]
    p = Project(proj.root)
    assert len(p.slides) == 7 and len(p.branch("dev")["nodes"]) == 4
    assert p.slide(p.node(p.branch("dev")["nodes"][-1])["slide"])["title"] == "Slide 1"
    assert p.node(p.branch("dev")["nodes"][-1])["slide"] != p.slides[0]["id"]
    s.stop()
    out, _ = export_branch(p, "dev", proj.root / "exports" / "d.pptx")
    assert check_package(out) == []


def test_branch_edit_with_repeated_slide_and_notes(proj):
    n = [x["id"] for x in proj.nodes]
    again = proj.add_node(proj.slides[0]["id"])["id"]
    proj.create_branch("dev")
    proj.set_branch_nodes("dev", [n[0], n[1], again])
    proj.save()
    s = EditSession(proj.root)
    f = s.start(open_app=False, branch="dev")["file"]
    _save(f, lambda path: None)
    assert s.check(now=time.time() + 10), s.load()["error"]
    p = Project(proj.root)
    assert p.branch("dev")["nodes"] == [n[0], n[1], again] and len(p.slides) == 5
    assert Presentation(p.base_path).slides[0].notes_slide.notes_text_frame.text == "note 1"
    assert check_package(p.base_path) == []


def test_layer_edit_scoped_to_branch(proj):
    n = [x["id"] for x in proj.nodes]
    proj.create_branch("dev")
    proj.set_branch_nodes("dev", [n[1], n[3]])
    proj.save()
    proj.create_layer("English")
    s = EditSession(proj.root)
    f = s.start(open_app=False, layer="English", branch="dev")["file"]

    def edit(path):
        prs = Presentation(path)
        prs.slides[0].shapes.title.text = "Slide 2 EN"
        prs.save(path)

    _save(f, edit)
    assert s.check(now=time.time() + 10), s.load()["error"]
    st = s.load()
    assert st["last_report"]["changed_slides"] == 1 and st["last_report"]["warnings"] == []
    p = Project(proj.root)
    out, _ = export_branch(p, "main", proj.root / "exports" / "m.pptx", layer="English")
    assert titles(out) == ["Slide 1", "Slide 2 EN", "Slide 3", "Slide 4", "Slide 5"]


def test_create_branch_planned(proj, tmp_path):
    n = [x["id"] for x in proj.nodes]
    plan = [
        {"node": n[0], "action": "share"},
        {"node": n[1], "action": "duplicate"},
        {"node": n[2], "action": "blank"},
        {"node": n[3], "action": "skip"},
        {"node": n[4], "action": "share"},
    ]
    r = proj.create_branch_planned("dev", plan)
    p = Project(proj.root)
    dev = p.branch("dev")["nodes"]
    assert dev == r["nodes"] and len(dev) == 4
    assert dev[0] == n[0] and dev[3] == n[4]
    assert dev[1] not in n and dev[2] not in n
    assert p.branch("main")["nodes"] == n
    dup, blank = p.slide(p.node(dev[1])["slide"]), p.slide(p.node(dev[2])["slide"])
    assert dup["title"] == "Slide 2" and dup["lines"] == ["body 2", "box 2"]
    assert blank["title"] == "Slide 3" and blank["lines"] == []  # 同じレイアウト・タイトルの空スライド
    # Base では元のスライドの直後に入る
    assert titles(p.base_path) == ["Slide 1", "Slide 2", "Slide 2", "Slide 3", "Slide 3", "Slide 4", "Slide 5"]
    assert check_package(p.base_path) == []
    out, _ = export_branch(p, "dev", tmp_path / "dev.pptx")
    assert check_package(out) == [] and titles(out) == ["Slide 1", "Slide 2", "Slide 3", "Slide 5"]


def test_create_branch_planned_share_only_and_errors(proj):
    n = [x["id"] for x in proj.nodes]
    proj.create_branch_planned("short", [{"node": x, "action": "share" if i < 2 else "skip"} for i, x in enumerate(n)])
    assert Project(proj.root).branch("short")["nodes"] == n[:2]
    from pbranch.project import ProjectError
    with pytest.raises(ProjectError, match="同名"):
        proj.create_branch_planned("main", [])
    with pytest.raises(ProjectError, match="不明"):
        proj.create_branch_planned("x", [{"node": n[0], "action": "move"}])
