from fastapi.testclient import TestClient

from pbranch.project import Project
from pbranch.server import create_app


def test_api_roundtrip(tmp_path, deck):
    p = Project.create(tmp_path / "p.pbranch", deck)
    c = TestClient(create_app(p.root))
    d = c.get("/api/project").json()
    n = [x["id"] for x in d["nodes"]]
    assert d["branches"][0]["name"] == "main"

    d = c.patch("/api/branches/main", json={"nodes": n[:2]}).json()
    assert d["branches"][0]["nodes"] == n[:2]
    d = c.post("/api/branches", json={"name": "dev", "base": "main", "until": n[0]}).json()
    assert [b["name"] for b in d["branches"]] == ["main", "dev"]
    d = c.post("/api/branches/dev/connect", json={"source": n[0], "target": n[3]}).json()
    assert next(b for b in d["branches"] if b["name"] == "dev")["nodes"] == [n[0], n[3]]
    r = c.post("/api/branches/dev/connect", json={"source": n[3], "target": n[0]})
    assert r.status_code == 400 and "循環" in r.json()["detail"]

    d = c.post("/api/layout").json()
    assert {x["id"]: x for x in d["nodes"]}[n[3]]["y"] > 0  # dev だけが通るノードは下の行
    d = c.put("/api/nodes/positions", json={"positions": {n[0]: {"x": 5, "y": 7}}}).json()
    assert d["nodes"][0]["x"] == 5

    r = c.post("/api/export", json={"branch": "dev"}).json()
    assert r["slides"] == 2
    assert c.get("/api/exports/" + r["file"]).status_code == 200
    assert c.get("/api/exports/..%2Fmanifest.json").status_code == 404

    base = c.post("/api/export", json={"branch": None}).json()
    data = (p.root / "exports" / base["file"]).read_bytes()
    d = c.post("/api/sync", files={"file": ("b.pptx", data)}, data={"allow_delete": "false"}).json()
    assert d["result"]["new_slides"] == [] and len(d["slides"]) == 5

    part = (p.root / "exports" / r["file"]).read_bytes()  # 2枚だけのBranch書き出し物
    assert c.post("/api/sync", files={"file": ("d.pptx", part)}, data={"allow_delete": "false"}).status_code == 400

    d = c.delete("/api/nodes/" + n[3]).json()
    assert next(b for b in d["branches"] if b["name"] == "dev")["nodes"] == [n[0]]
    d = c.delete("/api/branches/dev").json()
    assert [b["name"] for b in d["branches"]] == ["main"]


def test_api_duplicate_and_edit_guard(tmp_path, deck):
    from pbranch.edit import EditSession

    p = Project.create(tmp_path / "p.pbranch", deck)
    c = TestClient(create_app(p.root))
    n = [x["id"] for x in p.nodes]
    d = c.post("/api/slides/%s/duplicate" % p.slides[0]["id"], json={"branch": "main", "after": n[0]}).json()
    assert len(d["slides"]) == 6 and d["branches"][0]["nodes"][1] == d["result"]["node"]
    assert c.get("/api/edit").json()["active"] is False

    EditSession(p.root).start(open_app=False)
    st = c.get("/api/edit").json()
    assert st["active"] and "hints" not in st
    assert c.post("/api/slides/%s/duplicate" % p.slides[0]["id"], json={}).status_code == 400
    assert c.get("/api/project").json()["editing"] is True
    d = c.post("/api/edit/stop").json()
    assert d["editing"] is False


def test_api_layers(tmp_path, deck):
    p = Project.create(tmp_path / "p.pbranch", deck)
    c = TestClient(create_app(p.root))
    d = c.post("/api/layers", json={"name": "English"}).json()
    assert d["layers"][0]["name"] == "English" and d["layers"][0]["stale"] == []
    assert c.post("/api/layers", json={"name": "English"}).status_code == 400
    r = c.post("/api/export", json={"branch": "main", "layer": "English"}).json()
    assert r["file"].endswith("main-English.pptx")
    d = c.patch("/api/layers/English", json={"new_name": "EN"}).json()
    assert d["layers"][0]["name"] == "EN"
    d = c.delete("/api/layers/EN").json()
    assert d["layers"] == []


def test_api_blank_slide(tmp_path, deck):
    p = Project.create(tmp_path / "p.pbranch", deck)
    c = TestClient(create_app(p.root))
    lay = c.get("/api/layouts").json()
    assert lay and {"part", "name", "type"} <= set(lay[0])
    n = [x["id"] for x in p.nodes]
    d = c.post("/api/slides", json={"layout": lay[0]["name"], "title": "T", "branch": "main", "after": n[0]}).json()
    assert d["branches"][0]["nodes"][1] == d["result"]["node"] and len(d["slides"]) == 6
