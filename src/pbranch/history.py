"""履歴管理(MVP 3): プロジェクトの状態を版(Revision)として記録・比較・復元する。

Branch(発表の経路)とは別の、編集の履歴。版は直線的に積み上がり、復元も「過去の版の内容を持つ新しい版」として記録する。

保存場所:
  revisions/index.json            版の一覧 [{"id", "parent", "created", "message", "stats"}]
  revisions/<id>.json             版の中身: {"files": {相対パス: sha1}, "base": {"order": [...], "parts": {パート名: sha1}}}
  revisions/objects/ab/<sha1>     内容(zlib圧縮)。同じ内容は版をまたいで共有する

記録するもの: Base資料(パート単位)、スライド一覧・説明、グラフ、Branch、レイヤー、素材、manifest.json。
記録しないもの: exports/、編集セッション、Baseの1つ前のバックアップ、ハッシュのキャッシュ。
"""
from __future__ import annotations

import hashlib
import io
import json
import shutil
import zipfile
import zlib
from datetime import datetime, timezone
from pathlib import Path

from lxml import etree

FILES = ["manifest.json", "slides/index.json", "slides/descriptions.json", "graph.json", "branches.json", "scripts.json"]
DIRS = ["layers", "assets"]
BASE = "slides/base.pptx"


class HistoryError(Exception):
    pass


def _sha(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------- スナップショット
class Snapshot:
    """版または作業中の状態を、同じ形で読むための窓口。"""

    def __init__(self, files: dict[str, str], base_order: list[str], base_parts: dict[str, str], read):
        self.files = files  # 相対パス -> sha1
        self.base_order = base_order
        self.base_parts = base_parts  # パート名 -> sha1
        self._read = read  # sha1 -> bytes

    def file(self, rel: str) -> bytes | None:
        h = self.files.get(rel)
        return self._read(h) if h else None

    def json(self, rel: str, default):
        data = self.file(rel)
        return json.loads(data) if data is not None else default

    def part(self, name: str) -> bytes | None:
        h = self.base_parts.get(name)
        return self._read(h) if h else None

    def manifest(self) -> dict:
        return {"files": self.files, "base": {"order": self.base_order, "parts": self.base_parts}}


def working_snapshot(root: Path) -> tuple[Snapshot, dict[str, bytes]]:
    """作業中の状態。返り値の2つ目は sha1 -> 内容(記録時に書き込む)。"""
    blobs: dict[str, bytes] = {}

    def put(data: bytes) -> str:
        h = _sha(data)
        blobs[h] = data
        return h

    files: dict[str, str] = {}
    for rel in FILES:
        p = root / rel
        if p.exists():
            files[rel] = put(p.read_bytes())
    for d in DIRS:
        base = root / d
        if base.exists():
            for p in sorted(base.rglob("*")):
                if p.is_file() and not p.name.endswith(".tmp"):
                    files[p.relative_to(root).as_posix()] = put(p.read_bytes())
    order, parts = [], {}
    with zipfile.ZipFile(root / BASE) as z:
        for info in z.infolist():
            if not info.filename.endswith("/"):
                order.append(info.filename)
                parts[info.filename] = put(z.read(info.filename))
    return Snapshot(files, order, parts, lambda h: blobs[h]), blobs


# ---------------------------------------------------------------------- 版の保存
class History:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.dir = self.root / "revisions"
        self.objects = self.dir / "objects"

    def log(self) -> list[dict]:
        p = self.dir / "index.json"
        return json.loads(p.read_text(encoding="utf-8"))["revisions"] if p.exists() else []

    def _save_log(self, revs: list[dict]) -> None:
        self.dir.mkdir(exist_ok=True)
        tmp = self.dir / "index.json.tmp"
        tmp.write_text(json.dumps({"revisions": revs}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        tmp.replace(self.dir / "index.json")

    def head(self) -> dict | None:
        revs = self.log()
        return revs[-1] if revs else None

    def _blob_path(self, h: str) -> Path:
        return self.objects / h[:2] / h

    def _read(self, h: str) -> bytes:
        p = self._blob_path(h)
        if not p.exists():
            raise HistoryError("履歴の内容が見つかりません: %s" % h)
        return zlib.decompress(p.read_bytes())

    def snapshot(self, rev_id: str) -> Snapshot:
        p = self.dir / ("%s.json" % rev_id)
        if not p.exists():
            raise HistoryError("版がありません: %s" % rev_id)
        m = json.loads(p.read_text(encoding="utf-8"))
        return Snapshot(m["files"], m["base"]["order"], m["base"]["parts"], self._read)

    def resolve(self, ref: str | None) -> Snapshot:
        """'r3' などの版、または None / 'current' で作業中の状態。"""
        if ref in (None, "", "current"):
            return working_snapshot(self.root)[0]
        return self.snapshot(ref)

    def is_dirty(self) -> bool:
        """最後の版から変更があるか(manifest の更新時刻だけの違いは無視)。"""
        head = self.head()
        if head is None:
            return True
        cur = working_snapshot(self.root)[0].manifest()
        old = self.snapshot(head["id"]).manifest()
        cur["files"].pop("manifest.json", None)
        old["files"].pop("manifest.json", None)
        return cur != old

    def commit(self, message: str, auto: bool = False) -> dict:
        message = message.strip() or "（メッセージなし）"
        snap, blobs = working_snapshot(self.root)
        for h, data in blobs.items():
            p = self._blob_path(h)
            if not p.exists():
                p.parent.mkdir(parents=True, exist_ok=True)
                tmp = p.with_suffix(".tmp")
                tmp.write_bytes(zlib.compress(data, 6))
                tmp.replace(p)
        revs = self.log()
        rid = "r%d" % (len(revs) + 1)
        (self.dir / ("%s.json" % rid)).write_text(json.dumps(snap.manifest(), indent=0) + "\n", encoding="utf-8")
        rev = {"id": rid, "parent": revs[-1]["id"] if revs else None, "created": _now(), "message": message,
               "auto": auto, "stats": stats(snap)}
        self._save_log(revs + [rev])
        return rev

    def restore(self, rev_id: str) -> dict:
        """rev_id の内容を作業中の状態に書き戻し、それを新しい版として記録する。

        記録していない変更があれば、先に自動で記録する(戻したことを取り消せるように)。
        """
        target = self.snapshot(rev_id)
        target_msg = next((r["message"] for r in self.log() if r["id"] == rev_id), "")
        if self.is_dirty():
            self.commit("「%s」に戻す前の状態（自動記録）" % rev_id, auto=True)
        # 管理対象のファイルを入れ替える
        for rel in FILES:
            (self.root / rel).unlink(missing_ok=True)
        for d in DIRS:
            shutil.rmtree(self.root / d, ignore_errors=True)
        for rel, h in target.files.items():
            p = self.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(self._read(h))
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for name in target.base_order:
                z.writestr(name, target.part(name))
        tmp = self.root / (BASE + ".tmp")
        tmp.write_bytes(buf.getvalue())
        tmp.replace(self.root / BASE)
        (self.root / "slides/shape-hashes.json").unlink(missing_ok=True)
        return self.commit("「%s」に戻した: %s" % (rev_id, target_msg))

    def size(self) -> int:
        return sum(p.stat().st_size for p in self.dir.rglob("*") if p.is_file()) if self.dir.exists() else 0


# ---------------------------------------------------------------------- 集計・比較
def stats(s: Snapshot) -> dict:
    return {
        "slides": len(s.json("slides/index.json", {"slides": []})["slides"]),
        "branches": len(s.json("branches.json", {"branches": []})["branches"]),
        "layers": len(s.json("layers/index.json", {"layers": []})["layers"]),
    }


def _slide_hashes(s: Snapshot) -> dict[str, str]:
    """スライドID -> 内容のハッシュ(スライドXMLと、その直接の参照先の内容)。"""
    registry = s.json("slides/index.json", {"slides": []})["slides"]
    pres = s.part("ppt/presentation.xml")
    prels = s.part("ppt/_rels/presentation.xml.rels")
    if pres is None or prels is None:
        return {}
    P = "http://schemas.openxmlformats.org/presentationml/2006/main"
    R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    REL = "http://schemas.openxmlformats.org/package/2006/relationships"
    targets = {r.get("Id"): r.get("Target") for r in etree.fromstring(prels).iter("{%s}Relationship" % REL)}
    by_sld = {}
    for e in etree.fromstring(pres).iter("{%s}sldId" % P):
        t = targets.get(e.get("{%s}id" % R), "")
        by_sld[e.get("id")] = "ppt/" + t.lstrip("/").removeprefix("ppt/") if t else ""
    out = {}
    for rec in registry:
        part = by_sld.get(rec["sldId"])
        if not part or part not in s.base_parts:
            continue
        h = [s.base_parts[part]]
        d, f = part.rsplit("/", 1)
        rels = s.part("%s/_rels/%s.rels" % (d, f))
        if rels is not None:
            for r in etree.fromstring(rels).iter("{%s}Relationship" % REL):
                if r.get("TargetMode") == "External" or r.get("Type", "").endswith("/tags"):
                    continue
                tgt = r.get("Target")
                name = (d + "/" + tgt) if not tgt.startswith("/") else tgt[1:]
                parts = []
                for seg in name.split("/"):
                    if seg == "..":
                        parts.pop()
                    elif seg not in ("", "."):
                        parts.append(seg)
                h.append(s.base_parts.get("/".join(parts), ""))
        out[rec["id"]] = _sha("|".join(h).encode())
    return out


def diff(a: Snapshot, b: Snapshot) -> dict:
    """a(古い) -> b(新しい) の違い。"""
    ra = {s["id"]: s for s in a.json("slides/index.json", {"slides": []})["slides"]}
    rb = {s["id"]: s for s in b.json("slides/index.json", {"slides": []})["slides"]}
    order_b = {sid: i + 1 for i, sid in enumerate(rb)}
    order_a = {sid: i + 1 for i, sid in enumerate(ra)}

    def label(sid: str) -> str:
        if sid in rb:
            return "#%d %s" % (order_b[sid], rb[sid]["title"] or "（無題）")
        if sid in ra:
            return "#%d %s" % (order_a[sid], ra[sid]["title"] or "（無題）")
        return sid

    ha, hb = _slide_hashes(a), _slide_hashes(b)
    slides = {
        "added": [label(s) for s in rb if s not in ra],
        "removed": [label(s) for s in ra if s not in rb],
        "changed": [label(s) for s in rb if s in ra and ha.get(s) != hb.get(s)],
    }

    da = a.json("slides/descriptions.json", {"descriptions": {}})["descriptions"]
    db = b.json("slides/descriptions.json", {"descriptions": {}})["descriptions"]
    descriptions = [{"slide": label(s), "before": da.get(s, ""), "after": db.get(s, "")}
                    for s in sorted(set(da) | set(db), key=lambda x: order_b.get(x, order_a.get(x, 0)))
                    if da.get(s, "") != db.get(s, "")]

    sa = a.json("scripts.json", {"scripts": {}})["scripts"]
    sb = b.json("scripts.json", {"scripts": {}})["scripts"]
    scripts = [label(s) for s in sorted(set(sa) | set(sb), key=lambda x: order_b.get(x, order_a.get(x, 0)))
               if sa.get(s, {}) != sb.get(s, {})]

    na = {n["id"]: n for n in a.json("graph.json", {"nodes": []})["nodes"]}
    nb = {n["id"]: n for n in b.json("graph.json", {"nodes": []})["nodes"]}

    def path_labels(nodes: dict, seq: list[str]) -> list[str]:
        return [label(nodes[x]["slide"]) if x in nodes else x for x in seq]

    ba = {x["name"]: x for x in a.json("branches.json", {"branches": []})["branches"]}
    bb = {x["name"]: x for x in b.json("branches.json", {"branches": []})["branches"]}
    branches = {
        "added": [{"name": k, "count": len(v["nodes"])} for k, v in bb.items() if k not in ba],
        "removed": [{"name": k, "count": len(v["nodes"])} for k, v in ba.items() if k not in bb],
        "changed": [],
    }
    for k in bb:
        if k in ba and ba[k]["nodes"] != bb[k]["nodes"]:
            before, after = path_labels(na, ba[k]["nodes"]), path_labels(nb, bb[k]["nodes"])
            branches["changed"].append({
                "name": k,
                "before": before,
                "after": after,
                "added": [x for x in after if x not in before],
                "removed": [x for x in before if x not in after],
            })
    moved = sum(1 for k in nb if k in na and (na[k]["x"], na[k]["y"]) != (nb[k]["x"], nb[k]["y"]))

    la = {x["id"]: x for x in a.json("layers/index.json", {"layers": []})["layers"]}
    lb = {x["id"]: x for x in b.json("layers/index.json", {"layers": []})["layers"]}
    layers = {"added": [v["name"] for k, v in lb.items() if k not in la],
              "removed": [v["name"] for k, v in la.items() if k not in lb], "changed": []}
    for k, meta in lb.items():
        if k not in la:
            continue
        ja = a.json("layers/%s/layer.json" % k, {"slides": {}})["slides"]
        jb = b.json("layers/%s/layer.json" % k, {"slides": {}})["slides"]

        def sig(snap: Snapshot, spec: dict) -> str:
            files = [snap.files.get("layers/%s/%s" % (k, o["file"]), "") for o in spec.get("order", []) if "file" in o]
            return json.dumps([spec, files], sort_keys=True)

        changed = [label(s) for s in sorted(set(ja) | set(jb), key=lambda x: order_b.get(x, order_a.get(x, 0)))
                   if (s in ja) != (s in jb) or (s in ja and sig(a, ja[s]) != sig(b, jb[s]))]
        if changed or la[k]["name"] != meta["name"]:
            layers["changed"].append({"name": meta["name"], "renamed_from": la[k]["name"] if la[k]["name"] != meta["name"] else None,
                                      "slides": changed})
    empty = not any([slides["added"], slides["removed"], slides["changed"], descriptions, scripts,
                     branches["added"], branches["removed"], branches["changed"], moved,
                     layers["added"], layers["removed"], layers["changed"]])
    return {"slides": slides, "descriptions": descriptions, "scripts": scripts, "branches": branches, "moved_nodes": moved,
            "layers": layers, "empty": empty}
