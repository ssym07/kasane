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
