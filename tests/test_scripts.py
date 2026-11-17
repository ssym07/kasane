import os
import re
import time

import pytest
from pptx import Presentation

from pbranch.edit import EditSession
from pbranch.export import export_branch
from pbranch.history import History, diff
from pbranch.pdf import script_pdf
from pbranch.project import Project, ProjectError
from pbranch.scripts import Scripts, chain


@pytest.fixture
def proj(tmp_path, deck) -> Project:
    return Project.create(tmp_path / "p.pbranch", deck)


def notes(path):
    return [s.notes_slide.notes_text_frame.text if s.has_notes_slide else "" for s in Presentation(path).slides]


def test_notes_imported_on_create(proj):
    rows = proj.script_rows("main", None)
    assert [r["text"] for r in rows] == ["note %d" % i for i in range(1, 6)]
    assert all(r["source"] == "*" for r in rows)


def test_resolution_chain_and_export_notes(proj, tmp_path):
    assert chain("dev", "L") == [("B:dev|L:L", False), ("L:L", False), ("B:dev", True), ("*", True)]
    n = [x["id"] for x in proj.nodes]
    s1, s2 = proj.slides[0]["id"], proj.slides[1]["id"]
    proj.create_branch("dev")
    proj.set_branch_nodes("dev", [n[0], n[1]])
    proj.save()
    lid = proj.create_layer("English")["id"]
    proj.set_script(s1, "共通の原稿\n2行目")
    proj.set_script(s1, "devだけの原稿", branch="dev")
    proj.set_script(s1, "English script", layer="English")

    rows = {r["slide"]: r for r in proj.script_rows("dev", "English")}
    assert rows[s1]["text"] == "English script" and not rows[s1]["fallback"]
    assert rows[s2]["text"] == "note 2" and rows[s2]["fallback"]  # 未翻訳: 共通を借りる
    assert proj.script_rows("dev", None)[0]["text"] == "devだけの原稿"
    assert proj.script_rows("main", None)[0]["text"] == "共通の原稿\n2行目"

    out, _ = export_branch(proj, "main", tmp_path / "m.pptx")
    assert notes(out)[:2] == ["共通の原稿\n2行目", "note 2"]
    out, _ = export_branch(proj, "dev", tmp_path / "d.pptx", layer="English")
    assert notes(out) == ["English script", "note 2"]
    out, _ = export_branch(proj, "main", tmp_path / "n.pptx", notes=False)
    assert notes(out)[0] == "note 1"  # 原稿を入れなければ元のノート


def test_slide_without_notes_gets_notes(proj, tmp_path):
    r = proj.add_blank_slide(title="New", branch="main")
    proj = Project(proj.root)
    proj.set_script(r["slide"], "新しいスライドの原稿")
    out, _ = export_branch(proj, "main", tmp_path / "m.pptx")
    assert notes(out)[-1] == "新しいスライドの原稿"
    from integrity import check_package
    assert check_package(out) == []


def test_branch_rename_delete_follow(proj):
    s1 = proj.slides[0]["id"]
    proj.create_branch("dev")
    proj.set_script(s1, "dev原稿", branch="dev")
    proj.rename_branch("dev", "detail")
    assert Scripts(proj.root).get(s1, "B:detail") == "dev原稿"
    proj.delete_branch("detail")
    assert Scripts(proj.root).get(s1, "B:detail") == ""
    with pytest.raises(ProjectError):
        proj.set_script("s-none", "x")


def _save(path, mutate):
    mutate(path)
    st = os.stat(path)
    os.utime(path, (st.st_atime, st.st_mtime + 2))


def test_notes_edited_in_powerpoint_are_written_back(proj):
    s1, s2 = proj.slides[0]["id"], proj.slides[1]["id"]
    lid = proj.create_layer("English")["id"]
    proj.set_script(s1, "Hello", layer="English")
    s = EditSession(proj.root)
    f = s.start(open_app=False, layer="English", branch="main")["file"]
    assert notes(f)[:2] == ["Hello", "note 2"]

    def edit(path):
        prs = Presentation(path)
        prs.slides[0].notes_slide.notes_text_frame.text = "Hello, everyone"
        prs.slides[1].notes_slide.notes_text_frame.text = "Second slide in English"
        prs.save(path)

    _save(f, edit)
    assert s.check(now=time.time() + 10), s.load()["error"]
    assert s.load()["last_report"]["notes_updated"] == 2
    sc = Scripts(proj.root)
    assert sc.get(s1, "L:" + lid) == "Hello, everyone"
    assert sc.get(s2, "L:" + lid) == "Second slide in English"  # 未翻訳だったものはレイヤーの原稿になる
    assert sc.get(s2, "*") == "note 2"  # 共通の原稿はそのまま

    # 開いたまま、ノート以外を直して保存しても原稿は変わらない
    _save(f, lambda path: Presentation(path).save(path))
    assert s.check(now=time.time() + 10)
    assert s.load()["last_report"]["notes_updated"] == 0
    s.stop()


def test_script_pdf_and_history(proj, tmp_path):
    proj.set_script(proj.slides[0]["id"], "これは原稿です。<タグ> & 記号も入る\n\n2段落目")
    out = script_pdf(proj, "main", None, tmp_path / "s.pdf")
    data = out.read_bytes()
    assert data.startswith(b"%PDF")
    assert len(re.findall(rb"/Type /Page\b", data)) == 5  # スライドごとに1ページ
    h = History(proj.root)
    assert diff(h.resolve("r1"), h.resolve("current"))["scripts"] == ["#1 Slide 1"]
