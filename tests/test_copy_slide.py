"""PowerPointでスライドをコピーして改変したとき、コピーの内容が失われないこと。

コピーにはスライドIDのタグも写るので、タグだけでは元とコピーを見分けられない。
"""
import os
import time

import pytest
from integrity import check_package, slide_ids
from pptx import Presentation

from pbranch.edit import EditSession
from pbranch.export import export_branch
from pbranch.opc import Package
from pbranch.project import Project
from test_branch_edit import _move_slide, titles
from test_core import _duplicate_slide


@pytest.fixture
def proj(tmp_path, deck) -> Project:
    return Project.create(tmp_path / "p.pbranch", deck)


def copy_slide(path, index, to):
    """index 枚目をコピーして to 枚目に置く(タグも写り、sldId だけ新しくなる)。"""
    pkg = Package.open(path)
    _duplicate_slide(pkg, index)
    n = len(pkg.xml("ppt/presentation.xml").find("{*}sldIdLst"))
    pkg.save(path)
    _move_slide(path, n - 1, to)


def retitle(path, index, title, note=None):
    prs = Presentation(path)
    prs.slides[index].shapes.title.text = title
    if note is not None:
        prs.slides[index].notes_slide.notes_text_frame.text = note
    prs.save(path)


def save_and_sync(s, path):
    st = os.stat(path)
    os.utime(path, (st.st_atime, st.st_mtime + 2))
    assert s.check(now=time.time() + 10), s.load()["error"]


def reopened(s, proj, branch):
    """編集を終えて、もう一度編集を始めたときに開くファイル。"""
    s.stop()
    return s.start(open_app=False, branch=branch)["file"]


@pytest.mark.parametrize("branch", ["main", None])
@pytest.mark.parametrize("autosave", [False, True])  # コピー直後(改変前)に一度保存が入るか
@pytest.mark.parametrize("to", [1, 2, 5])  # 元の前 / 直後 / 末尾
def test_edited_copy_survives(proj, branch, autosave, to):
    src = proj.slides[1]["id"]
    s = EditSession(proj.root)
    f = s.start(open_app=False, branch=branch)["file"]
    copy_slide(f, 1, to)
    if autosave:
        save_and_sync(s, f)
    retitle(f, to, "COPY", "copy note")
    want = titles(f)
    save_and_sync(s, f)
    p = Project(proj.root)
    assert p.slide(src)["title"] == "Slide 2"  # 元は変わらない
    assert len(p.slides) == 6
    again = reopened(s, p, branch)
    if branch:
        assert titles(again) == want
    assert sorted(titles(again)) == sorted(want)
    notes = {x.shapes.title.text: x.notes_slide.notes_text_frame.text for x in Presentation(again).slides}
    assert notes["COPY"] == "copy note" and notes["Slide 2"] == "note 2"
    assert check_package(p.base_path) == [] and slide_ids(p.base_path) == [x["id"] for x in p.slides]


@pytest.mark.parametrize("which", [0, 2])
def test_edit_one_of_repeated_slide(proj, which):
    """同じスライドを2回通る経路で片方だけ直したら、保存したとおりになる(2回目は別のスライドに分かれる)。"""
    n = [x["id"] for x in proj.nodes]
    again = proj.add_node(proj.slides[0]["id"])["id"]
    proj.create_branch("dev")
    proj.set_branch_nodes("dev", [n[0], n[1], again])
    proj.save()
    s = EditSession(proj.root)
    f = s.start(open_app=False, branch="dev")["file"]
    for title in ("EDIT", "EDIT 2"):  # 開いたまま2回保存しても増えない
        retitle(f, which, title)
        want = titles(f)
        save_and_sync(s, f)
    p = Project(proj.root)
    assert len(p.slides) == 6
    assert titles(reopened(s, p, "dev")) == want
    assert check_package(p.base_path) == []


def test_paste_from_another_branch_does_not_overwrite(proj):
    """この経路に無いスライドを他の資料から貼って直しても、元のスライド(他のBranch)は変わらない。"""
    n = [x["id"] for x in proj.nodes]
    proj.create_branch("dev")
    proj.set_branch_nodes("dev", n[:2])
    proj.save()
    s = EditSession(proj.root)
    f = s.start(open_app=False, branch="dev")["file"]
    # main の書き出しを dev の編集ファイルに見立てる(3〜5枚目が貼り付けたもの)
    export_branch(proj, "main", proj.root / "exports" / "m.pptx")
    os.replace(proj.root / "exports" / "m.pptx", f)
    retitle(f, 2, "PASTED")
    save_and_sync(s, f)
    p = Project(proj.root)
    assert titles(export_branch(p, "main", proj.root / "exports" / "m.pptx")[0]) == ["Slide %d" % i for i in range(1, 6)]
    assert titles(reopened(s, p, "dev")) == ["Slide 1", "Slide 2", "PASTED", "Slide 4", "Slide 5"]


def test_cut_and_paste_keeps_slide(proj):
    """切り取って貼る(sldId だけ変わる)のは移動なので、同じスライドのまま。"""
    s = EditSession(proj.root)
    f = s.start(open_app=False, branch="main")["file"]
    copy_slide(f, 1, 5)
    prs = Presentation(f)
    lst = prs.slides._sldIdLst
    prs.part.drop_rel(lst[1].rId)
    lst.remove(lst[1])
    prs.save(f)
    before = [x["id"] for x in proj.slides]
    save_and_sync(s, f)
    p = Project(proj.root)
    assert sorted(x["id"] for x in p.slides) == sorted(before)
    assert titles(reopened(s, p, "main")) == ["Slide 1", "Slide 3", "Slide 4", "Slide 5", "Slide 2"]


@pytest.mark.parametrize("to", [1, 2])
def test_copy_in_layer_edit_is_reported(proj, to):
    """レイヤー編集ではスライドの追加は扱わない。コピーが元のレイヤーを上書きせず、黙って捨てもしない。"""
    proj.create_layer("English")
    s = EditSession(proj.root)
    f = s.start(open_app=False, branch="main", layer="English")["file"]
    copy_slide(f, 1, to)
    retitle(f, to, "COPY")
    save_and_sync(s, f)
    rep = s.load()["last_report"]
    assert rep["changed_slides"] == 0 and any("複製" in w for w in rep["warnings"])
