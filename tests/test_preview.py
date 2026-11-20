import sys

import pytest

from pbranch.preview import Previews, available
from pbranch.project import Project

pytestmark = pytest.mark.skipif(sys.platform != "darwin" or not available(), reason="Quick Look(qlmanage)が必要")


def test_previews_generate_and_reuse(tmp_path, deck):
    p = Project.create(tmp_path / "p.pbranch", deck)
    pv = Previews(p.root)
    pv.ensure(background=False)
    st = pv.status()
    assert st["error"] is None and set(st["images"]) == {s["id"] for s in p.slides}
    assert all(pv.image(k) for k in st["images"].values())
    first = dict(st["images"])

    # 1枚だけ変えると、そのスライドの画像だけ作り直す
    from pptx import Presentation
    from pbranch.export import export_branch

    b, _ = export_branch(p, None, tmp_path / "b.pptx")
    prs = Presentation(b)
    prs.slides[1].shapes.title.text = "changed"
    prs.save(b)
    p.sync_base(b)
    pv.ensure(background=False)
    after = pv.status()["images"]
    changed = [sid for sid in after if after[sid] != first[sid]]
    assert changed == [p.slides[1]["id"]]
    assert len(list((p.root / "previews").glob("*.png"))) == len(p.slides)  # 古い画像は消える


def test_previews_with_layer(tmp_path, deck):
    from pptx import Presentation
    from pbranch.export import export_branch

    p = Project.create(tmp_path / "p.pbranch", deck)
    lid = p.create_layer("English")["id"]
    f, _ = export_branch(p, None, tmp_path / "en.pptx", layer="English")
    prs = Presentation(f)
    prs.slides[0].shapes.title.text = "Slide 1 EN"
    prs.save(f)
    p.sync_layer("English", f)
    pv = Previews(p.root)
    pv.ensure(background=False)
    pv.ensure(lid, background=False)
    base, en = pv.status()["images"], pv.status(lid)["images"]
    sid0, sid1 = p.slides[0]["id"], p.slides[1]["id"]
    assert base[sid0] != en[sid0] and base[sid1] == en[sid1]  # 差分のあるスライドだけ別の画像


def test_previews_isolate_and_remember_failures(tmp_path, deck, monkeypatch):
    """まとめて作ると1枚が固まって全部失敗しても、1枚ずつ作り直して描けるものは救う。
    描けなかったスライドは覚えておき、中身が変わるまで作り直さない。"""
    from pathlib import Path

    import pbranch.preview as pv_mod

    p = Project.create(tmp_path / "p.pbranch", deck)
    bad_slide = p.slides[1]["id"]
    bad_key: list[str] = []
    calls: list[int] = []

    def fake_quicklook(files, out_dir, timeout):
        calls.append(len(files))
        if len(files) > 1:  # まとめて渡すと固まる(1枚も作れない)
            return
        f = Path(files[0])
        if f.stem in bad_key:  # このスライドだけは描けない
            return
        (Path(out_dir) / (f.name + ".png")).write_bytes(b"png")

    pv = Previews(p.root)
    base = pv_mod.Package.open(p.base_path)
    bad_key.append(pv_mod._key(pv_mod._single_slide(base, bad_slide)))
    monkeypatch.setattr(pv_mod, "_quicklook", fake_quicklook)

    pv.ensure(background=False)
    st = pv.status()
    assert st["failed"] == [bad_slide]
    assert set(st["images"]) == {s["id"] for s in p.slides} - {bad_slide}
    assert calls == [len(p.slides)] + [1] * len(p.slides)  # まとめて1回 → 1枚ずつ

    # 中身が同じなら、描けなかったスライドも作り直さない
    calls.clear()
    pv._done.clear()
    pv.ensure(background=False)
    assert calls == [] and pv.status()["failed"] == [bad_slide]


def test_preview_of_hidden_slide(tmp_path, deck):
    """非表示スライドも描ける(Quick Look は非表示スライドを描かないので、プレビュー用の資料では表示にする)。"""
    from pbranch.deck import slide_refs
    from pbranch.opc import Package
    from pbranch.preview import _single_slide

    p = Project.create(tmp_path / "p.pbranch", deck)
    base = Package.open(p.base_path)
    ref = slide_refs(base)[1]
    x = base.xml(ref.part)
    x.set("show", "0")
    base.set_xml(ref.part, x)
    base.save(p.base_path)

    one = _single_slide(Package.open(p.base_path), p.slides[1]["id"])
    assert one.xml(slide_refs(one)[0].part).get("show") is None
    pv = Previews(p.root)
    pv.ensure(background=False)
    st = pv.status()
    assert st["failed"] == [] and set(st["images"]) == {s["id"] for s in p.slides}
