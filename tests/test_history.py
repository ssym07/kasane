import pytest
from integrity import check_package, slide_ids
from pptx import Presentation

from conftest import SAMPLE
from pbranch.edit import EditSession
from pbranch.export import export_branch
from pbranch.history import History, diff
from pbranch.project import Project, ProjectError


@pytest.fixture
def proj(tmp_path, deck) -> Project:
    return Project.create(tmp_path / "p.pbranch", deck)


def test_commit_diff_restore(proj, tmp_path):
    h = History(proj.root)
    assert [r["id"] for r in h.log()] == ["r1"] and not h.is_dirty()
    n = [x["id"] for x in proj.nodes]

    # 変更: Branch、説明、配置、レイヤー、Base のスライド内容
    proj.create_branch("dev")
    proj.set_branch_nodes("dev", [n[0], n[2]])
    proj.set_branch_nodes("main", n[:4])
    proj.set_description(proj.slides[0]["id"], "表紙")
    proj.move_nodes({n[1]: {"x": 999, "y": 999}})
    proj.save(fix_flow=False)
    proj.create_layer("English")
    f, _ = export_branch(proj, None, tmp_path / "en.pptx", layer="English")
    prs = Presentation(f)
    prs.slides[1].shapes.title.text = "Slide 2 EN"
    prs.save(f)
    proj.sync_layer("English", f)
    b, _ = export_branch(proj, None, tmp_path / "b.pptx")
    prs = Presentation(b)
    prs.slides[2].shapes.title.text = "Slide 3 v2"
    prs.save(b)
    proj.sync_base(b)
    assert h.is_dirty()

    d = diff(h.resolve("r1"), h.resolve("current"))
    assert d["slides"]["changed"] == ["#3 Slide 3 v2"]
    assert d["descriptions"] == [{"slide": "#1 Slide 1", "before": "", "after": "表紙"}]
    assert d["branches"]["added"] == [{"name": "dev", "count": 2}]
    assert d["branches"]["changed"][0]["removed"] == ["#5 Slide 5"]
    assert d["moved_nodes"] >= 1  # ドラッグ分 + 後の保存で fix_flow がずらした分
    assert d["layers"]["added"] == ["English"]

    r2 = proj.commit("英語レイヤーとdev")
    assert r2["id"] == "r2" and r2["stats"] == {"slides": 5, "branches": 2, "layers": 1}
    assert not h.is_dirty() and diff(h.resolve("r2"), h.resolve("current"))["empty"]

    # r1 に戻す: r2 の内容は履歴に残り、r3 として「戻した」版ができる
    r3 = Project(proj.root).restore("r1")
    assert r3["id"] == "r3" and "r1" in r3["message"]
    p = Project(proj.root)
    assert [b["name"] for b in p.branches] == ["main"] and p.branch("main")["nodes"] == n
    assert p.descriptions == {} and p.layers() == []
    assert Presentation(p.base_path).slides[2].shapes.title.text == "Slide 3"
    assert check_package(p.base_path) == [] and slide_ids(p.base_path) == [s["id"] for s in p.slides]
    assert not (p.root / "assets").exists() or not any((p.root / "assets").iterdir())
    assert diff(h.resolve("r1"), h.resolve("r3"))["empty"]

    # r2 に戻し直せる(戻したことの取り消し)
    p.restore("r2")
    p = Project(p.root)
    assert [b["name"] for b in p.branches] == ["main", "dev"] and p.descriptions
    assert p.layer_summaries()[0]["changed_slides"]
    out, _ = export_branch(p, "main", tmp_path / "m.pptx", layer="English")
    assert [s.shapes.title.text for s in Presentation(out).slides][:2] == ["Slide 1", "Slide 2 EN"]


def test_restore_autocommits_unsaved_changes(proj):
    proj.set_description(proj.slides[0]["id"], "未記録のメモ")
    proj.save()
    proj.restore("r1")
    log = History(proj.root).log()
    assert [r["id"] for r in log] == ["r1", "r2", "r3"]
    assert log[1]["auto"] and "戻す前" in log[1]["message"]
    assert History(proj.root).snapshot("r2").json("slides/descriptions.json", {})["descriptions"]


def test_restore_blocked_while_editing(proj):
    s = EditSession(proj.root)
    s.start(open_app=False)
    with pytest.raises(ProjectError, match="編集中"):
        Project(proj.root).restore("r1")
    s.stop()


@pytest.mark.skipif(not SAMPLE.exists(), reason="pbranch-spike/sample.pptx がない")
def test_history_dedupes_storage(tmp_path):
    p = Project.create(tmp_path / "s.pbranch", SAMPLE)
    h = History(p.root)
    first = h.size()
    p.set_description(p.slides[0]["id"], "x")
    p.save()
    p.commit("説明だけ")
    assert h.size() - first < 200_000  # 17MBの資料でも、説明だけの変更なら増えるのはわずか
