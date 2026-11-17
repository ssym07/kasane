import time

import pytest
from integrity import check_package
from lxml import etree
from pptx import Presentation
from pptx.util import Inches

from conftest import SAMPLE
from pbranch.deck import TAG_SHAPE, TAG_SLIDE, read_tags, slide_refs, top_shapes, write_tag
from pbranch.edit import EditSession
from pbranch.export import export_branch
from pbranch.layer import normalize, slide_of_part
from pbranch.opc import NS, Package, qn
from pbranch.project import Project, ProjectError


@pytest.fixture
def proj(tmp_path, deck) -> Project:
    return Project.create(tmp_path / "p.pbranch", deck)


def layer_edit_file(p: Project, layer: str, path):
    out, _ = export_branch(p, None, path, layer=layer)
    return out


def texts(path, i):
    return [sh.text_frame.text for sh in Presentation(path).slides[i].shapes if sh.has_text_frame]


def test_layer_extract_apply_roundtrip(proj, tmp_path):
    proj.create_layer("English")
    f = layer_edit_file(proj, "English", tmp_path / "en.pptx")
    prs = Presentation(f)
    s0 = prs.slides[0]
    s0.shapes.title.text = "Title EN"                       # 置き換え(文言)
    s0.shapes[2].left += Inches(1)                           # 置き換え(位置)
    tb = s0.shapes.add_textbox(Inches(1), Inches(1), Inches(2), Inches(1))
    tb.text_frame.text = "added"                             # 追加
    body = prs.slides[1].placeholders[1]._element
    body.getparent().remove(body)                            # 削除
    prs.save(f)

    r = proj.sync_layer("English", f)
    assert (r["changed_slides"], r["replaced"], r["added"], r["removed"]) == (2, 2, 1, 1)
    summ = Project(proj.root).layer_summaries()[0]
    assert summ["counts"] == {"replaced": 2, "added": 1, "removed": 1} and summ["stale"] == []

    n = [x["id"] for x in proj.nodes]
    out, _ = export_branch(proj, "main", tmp_path / "main-en.pptx", layer="English")
    assert check_package(out) == []
    assert texts(out, 0) == ["Title EN", "body 1", "box 1", "added"]
    assert texts(out, 1) == ["Slide 2", "box 2"]
    assert texts(out, 2) == ["Slide 3", "body 3", "box 3", ""]  # 差分なし(ハイパーリンクの空テキストボックス含む)
    # Base は変わらない
    assert texts(proj.base_path, 0) == ["Slide 1", "body 1", "box 1"]

    # 書き出したレイヤーをそのまま読み戻しても変わらない(タグで対応付けできる)
    f2 = layer_edit_file(proj, "English", tmp_path / "en2.pptx")
    r2 = proj.sync_layer("English", f2)
    assert (r2["replaced"], r2["added"], r2["removed"]) == (2, 1, 1)
    assert r2["assigned_shapes"] == {}


def test_run_split_is_not_a_change(proj, tmp_path):
    """PowerPointが保存時にrunを分割・dirty属性を付けても、変更とみなさない。"""
    proj.create_layer("L")
    f = layer_edit_file(proj, "L", tmp_path / "l.pptx")
    pkg = Package.open(f)
    part = slide_refs(pkg)[0].part
    root = pkg.xml(part)
    r = next(root.iter(qn("a:r")))
    t = r.find("a:t", NS)
    r2 = etree.fromstring(etree.tostring(r))
    t.text, r2.find("a:t", NS).text = t.text[:3], t.text[3:]
    r.addnext(r2)
    rpr = r.find("a:rPr", NS)
    if rpr is None:
        rpr = etree.SubElement(r, qn("a:rPr"))
        r.insert(0, rpr)
        r2.insert(0, etree.fromstring(etree.tostring(rpr)))
    rpr.set("dirty", "0")
    pkg.set_xml(part, root)
    pkg.save(f)
    rep = proj.sync_layer("L", f)
    assert rep["changed_slides"] == 0


def test_stale_detection_and_resolve(proj, tmp_path):
    proj.create_layer("English")
    f = layer_edit_file(proj, "English", tmp_path / "en.pptx")
    prs = Presentation(f)
    prs.slides[0].shapes.title.text = "Title EN"
    prs.save(f)
    proj.sync_layer("English", f)

    # Base を編集: 置き換え済みのタイトルと、共有の本文を変更
    b = tmp_path / "base.pptx"
    export_branch(proj, None, b)
    prs = Presentation(b)
    prs.slides[0].shapes.title.text = "Slide 1 v2"
    prs.slides[0].placeholders[1].text_frame.text = "body 1 v2"
    prs.save(b)
    proj.sync_base(b)

    p = Project(proj.root)
    stale = p.layer_summaries()[0]["stale"]
    assert [(x["reason"], x["shape_name"]) for x in stale] == [("Baseが変更", "Title 1")]
    out, _ = export_branch(p, None, tmp_path / "o.pptx", layer="English")
    assert texts(out, 0)[:2] == ["Title EN", "body 1 v2"]  # 共有図形の変更は反映、置き換えはレイヤーのまま

    p.resolve_stale("English", stale[0]["slide"], stale[0]["shape"], "accept")
    assert Project(proj.root).layer_summaries()[0]["stale"] == []
    p.resolve_stale("English", stale[0]["slide"], stale[0]["shape"], "revert")
    out, _ = export_branch(p, None, tmp_path / "o2.pptx", layer="English")
    assert texts(out, 0)[0] == "Slide 1 v2"
    with pytest.raises(ProjectError):
        p.resolve_stale("English", stale[0]["slide"], stale[0]["shape"], "revert")


def test_layer_edit_session_keeps_added_shape_ids(proj):
    proj.create_layer("English")
    s = EditSession(proj.root)
    f = s.start(open_app=False, layer="English")["file"]

    def save(mutate):
        prs = Presentation(f)
        mutate(prs)
        prs.save(f)
        import os
        st = os.stat(f)
        os.utime(f, (st.st_atime, st.st_mtime + 2))
        assert s.check(now=time.time() + 10), s.load()["error"]

    save(lambda prs: setattr(prs.slides[0].shapes.add_textbox(0, 0, 100, 100).text_frame, "text", "new"))
    data = Project(proj.root).layer_store.load(Project(proj.root).layer("English")["id"])
    added = [o["own"] for spec in data["slides"].values() for o in spec["order"] if "own" in o]
    assert len(added) == 1
    save(lambda prs: setattr(prs.slides[1].shapes.title, "text", "S2 EN"))  # 開いたまま2回目の保存
    data = Project(proj.root).layer_store.load(Project(proj.root).layer("English")["id"])
    owns = [o["own"] for spec in data["slides"].values() for o in spec["order"] if "own" in o]
    assert added[0] in owns and len(owns) == 2
    with pytest.raises(ProjectError, match="別の編集"):
        s.start(open_app=False)
    s.stop()


def _tag_like_base(base: Package, variant_path, out_path):
    """sample_en.pptx に、Base(タグ付き)と同じ sldId / cNvPr id の要素へタグを写す。
    = PowerPointでレイヤー編集用ファイルを翻訳・調整して保存した状態を作る。"""
    v = Package.open(variant_path)
    bref = {r.sld_id: r for r in slide_refs(base)}
    for ref in slide_refs(v):
        b = bref[ref.sld_id]
        broot = base.xml(b.part)
        root = v.xml(ref.part)
        rels = v.rels(ref.part)
        write_tag(v, ref.part, rels, root.find("p:cSld", NS), TAG_SLIDE,
                  read_tags(base, b.part, broot.find("p:cSld", NS))[TAG_SLIDE])
        btags = {cnv.get("id"): read_tags(base, b.part, nv).get(TAG_SHAPE) for _, cnv, nv in top_shapes(broot) if cnv is not None}
        for _, cnv, nv in top_shapes(root):
            if cnv is not None and btags.get(cnv.get("id")):
                write_tag(v, ref.part, rels, nv, TAG_SHAPE, btags[cnv.get("id")])
        v.set_rels(rels)
        v.set_xml(ref.part, root)
    v.save(out_path)


@pytest.mark.skipif(not SAMPLE.exists(), reason="pbranch-spike/sample.pptx がない")
def test_real_sample_english_layer(tmp_path):
    en_path = SAMPLE.with_name("sample_en.pptx")
    p = Project.create(tmp_path / "s.pbranch", SAMPLE)
    p.create_layer("English")
    edited = tmp_path / "en_edited.pptx"
    _tag_like_base(Package.open(p.base_path), en_path, edited)
    r = p.sync_layer("English", edited)
    assert r["changed_slides"] == 17 and r["warnings"] == []
    assert (r["replaced"], r["added"], r["removed"]) == (157, 3, 7)  # FINDINGS 検証2と同じ内訳
    size = sum(f.stat().st_size for f in (p.root / "layers").rglob("*") if f.is_file())
    assert size < 1_000_000

    out, _ = export_branch(p, None, tmp_path / "rebuilt_en.pptx", layer="English")
    assert check_package(out) == []
    a, b = Package.open(out), Package.open(en_path)
    sa, sb = slide_of_part(a), {}
    for ra, rb in zip(slide_refs(a), slide_refs(b)):
        xa = [normalize(a, a.rels(ra.part), el, sa) for el, c, _ in top_shapes(a.xml(ra.part))]
        xb = [normalize(b, b.rels(rb.part), el, sb) for el, c, _ in top_shapes(b.xml(rb.part))]
        assert xa == xb, ra.sld_id
