import os
import time

import pytest
from integrity import check_package, slide_ids
from pptx import Presentation

from pbranch.edit import EditSession
from pbranch.opc import Package
from pbranch.project import Project, ProjectError
from test_core import _duplicate_slide


@pytest.fixture
def proj(tmp_path, deck) -> Project:
    return Project.create(tmp_path / "p.pbranch", deck)


def test_duplicate_slide_into_branch(proj):
    n = [x["id"] for x in proj.nodes]
    src = proj.slides[1]["id"]
    r = proj.duplicate_slide(src, "main", after=n[1])
    p = Project(proj.root)
    assert p.branch("main")["nodes"] == n[:2] + [r["node"]] + n[2:]
    assert [s["id"] for s in p.slides][:3] == [p.slides[0]["id"], src, r["slide"]]  # 元の直後
    assert p.slide(r["slide"])["title"] == "Slide 2"
    assert not set(p.slide(r["slide"])["shapes"]) & set(p.slide(src)["shapes"])
    assert check_package(p.base_path) == []
    assert slide_ids(p.base_path) == [s["id"] for s in p.slides]
    # 複製したスライドは書き出しにも入る
    from pbranch.export import export_branch
    out, _ = export_branch(p, "main", proj.root / "exports" / "m.pptx")
    assert check_package(out) == [] and len(Presentation(out).slides) == 6


def _save_as_powerpoint_would(path, mutate=None):
    """開いたままのファイルを編集して保存する(更新時刻を確実に進める)。"""
    if mutate:
        mutate(path)
    st = os.stat(path)
    os.utime(path, (st.st_atime, st.st_mtime + 2))


def _add_untagged_slide(path, title="New"):
    prs = Presentation(path)
    prs.slides.add_slide(prs.slide_layouts[5]).shapes.title.text = title
    prs.save(path)


def test_edit_session_repeated_saves_keep_ids(proj):
    s = EditSession(proj.root)
    st = s.start(open_app=False)
    f = st["file"]
    assert Project(proj.root).editing
    assert not s.check(now=time.time() + 10)  # まだ保存されていない

    # 1回目の保存: 新しいスライドを追加
    _save_as_powerpoint_would(f, _add_untagged_slide)
    assert s.check(now=time.time() + 10)
    p = Project(proj.root)
    assert len(p.slides) == 6
    new_id = p.slides[-1]["id"]
    new_shapes = p.slides[-1]["shapes"]

    # 2回目の保存: 開いたままのファイルには新スライドのタグが無いが、IDは引き継がれる
    def edit_title(path):
        prs = Presentation(path)
        prs.slides[0].shapes.title.text = "Slide 1 edited"
        prs.save(path)

    _save_as_powerpoint_would(f, edit_title)
    assert s.check(now=time.time() + 10)
    p = Project(proj.root)
    assert len(p.slides) == 6 and p.slides[-1]["id"] == new_id
    assert p.slides[-1]["shapes"] == new_shapes
    assert p.slides[0]["title"] == "Slide 1 edited"
    assert s.load()["last_report"]["new_slides"] == []

    # PowerPointでの複製(タグも写る)も、繰り返し保存で安定する
    def dup(path):
        pkg = Package.open(path)
        _duplicate_slide(pkg, 0)
        pkg.save(path)

    _save_as_powerpoint_would(f, dup)
    assert s.check(now=time.time() + 10)
    dup_id = Project(proj.root).slides[-1]["id"]
    _save_as_powerpoint_would(f)
    assert s.check(now=time.time() + 10)
    p = Project(proj.root)
    assert [x["id"] for x in p.slides][-1] == dup_id and len(p.slides) == 7
    ids = [h for x in p.slides for h in x["shapes"]]
    assert len(ids) == len(set(ids))


def test_edit_session_blocks_app_side_changes_and_confirms_delete(proj):
    s = EditSession(proj.root)
    f = s.start(open_app=False)["file"]
    with pytest.raises(ProjectError, match="編集中"):
        proj.duplicate_slide(proj.slides[0]["id"])

    def drop_last(path):
        prs = Presentation(path)
        lst = prs.slides._sldIdLst
        last = lst[-1]
        prs.part.drop_rel(last.rId)
        lst.remove(last)
        prs.save(path)

    _save_as_powerpoint_would(f, drop_last)
    assert not s.check(now=time.time() + 10)
    st = s.load()
    assert st["needs_confirm"] and "消えます" in st["error"]
    assert len(Project(proj.root).slides) == 5  # まだ反映しない
    assert s.confirm_delete()
    assert len(Project(proj.root).slides) == 4
    s.stop()
    assert not Project(proj.root).editing
