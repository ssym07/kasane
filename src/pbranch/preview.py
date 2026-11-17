"""スライドのプレビュー画像。macOS の Quick Look(qlmanage)で描画する。

Quick Look は資料の1枚目しか描かないので、スライドを1枚ずつ単独の資料として書き出して描かせる。
画像はその1枚の資料の中身(スライド・レイアウト・画像などのパート)のハッシュをキーに previews/ に保存し、
中身が変わったスライドだけ作り直す。レイヤーを指定すると、レイヤーを重ねた見た目で描く。

  previews/<key>.png                画像
  previews/map-<base|レイヤーID>.json  スライドID -> key
previews/ は作り直せるキャッシュなので、履歴には含めない。
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from .export import build_branch_package
from .opc import Package
from .project import Project

SIZE = 640  # 画像の長辺(px)
TIMEOUT_BASE, TIMEOUT_PER_SLIDE = 20, 3  # Quick Look の待ち時間(秒)。固まったら打ち切って作れた分を使う


def available() -> bool:
    return shutil.which("qlmanage") is not None


def _single_slide(base: Package, slide_id: str) -> Package:
    """1枚だけの資料。ノートは外す(画像には出ないうえ、ノート付きの資料で Quick Look が固まることがある)。"""
    from .deck import slide_refs

    pkg, _ = build_branch_package(Package(dict(base.parts), list(base.order)), [(None, slide_id)])
    ref = slide_refs(pkg)[0]
    rels = pkg.rels(ref.part)
    for r in list(rels):
        if r.kind == "notesSlide":
            rels.remove(r.id)
    pkg.set_rels(rels)
    pkg.prune()
    return pkg


def _key(pkg: Package) -> str:
    h = hashlib.sha1()
    for name in sorted(pkg.parts):
        if name == "[Content_Types].xml" or name.startswith("docProps/"):
            continue
        h.update(name.encode())
        h.update(hashlib.sha1(pkg.parts[name]).digest())
    return h.hexdigest()


class Previews:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.dir = self.root / "previews"
        self._lock = threading.Lock()
        self._running: set[str] = set()
        self._done: dict[str, str] = {}  # 対象 -> 最後に作り終えたときのプロジェクトの状態
        self.errors: dict[str, str] = {}

    def stamp(self, layer: str | None) -> str:
        """画像に影響しうる状態(プロジェクトの更新時刻・Base・レイヤーの更新時刻)。"""
        parts = [(self.root / "manifest.json").stat().st_mtime_ns, (self.root / "slides/base.pptx").stat().st_mtime_ns]
        if layer:
            lj = self.root / "layers" / layer / "layer.json"
            parts.append(lj.stat().st_mtime_ns if lj.exists() else 0)
        return ":".join(map(str, parts))

    def _map_path(self, layer: str | None) -> Path:
        return self.dir / ("map-%s.json" % (layer or "base"))

    def mapping(self, layer: str | None = None) -> dict[str, str]:
        p = self._map_path(layer)
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    def image(self, key: str) -> Path | None:
        p = self.dir / ("%s.png" % key)
        return p if len(key) == 40 and all(c in "0123456789abcdef" for c in key) and p.exists() else None

    def status(self, layer: str | None = None) -> dict:
        """今のスライドに対して画像があるか。古い画像(中身が変わった)も返すが stale 扱いにする。"""
        with self._lock:
            running = (layer or "base") in self._running
        return {"available": available(), "running": running, "images": self.mapping(layer),
                "error": self.errors.get(layer or "base")}

    def ensure(self, layer: str | None = None, background: bool = True) -> None:
        """足りない画像を作る(既に作業中なら何もしない)。"""
        tag = layer or "base"
        stamp = self.stamp(layer)
        with self._lock:
            if tag in self._running or not available() or self._done.get(tag) == stamp:
                return
            self._running.add(tag)
        if background:
            threading.Thread(target=self._run, args=(layer,), daemon=True).start()
        else:
            self._run(layer)

    def _run(self, layer: str | None) -> None:
        tag = layer or "base"
        stamp = self.stamp(layer)
        try:
            self.errors.pop(tag, None)
            self._generate(layer)
            self._done[tag] = stamp
        except Exception as e:  # プレビューは補助機能なので、失敗しても他を止めない
            self.errors[tag] = str(e)
        finally:
            with self._lock:
                self._running.discard(tag)

    def _generate(self, layer: str | None) -> None:
        p = Project(self.root)
        base = Package.open(p.base_path)
        if layer:
            from .layer import apply

            apply(p.layer_store, p.layer(layer)["id"], base)
        self.dir.mkdir(exist_ok=True)
        mapping: dict[str, str] = {}
        todo: list[tuple[str, str, Package]] = []
        for s in p.slides:
            pkg = _single_slide(base, s["id"])
            key = _key(pkg)
            mapping[s["id"]] = key
            if not (self.dir / ("%s.png" % key)).exists():
                todo.append((s["id"], key, pkg))
        if todo:
            with tempfile.TemporaryDirectory(prefix="pbranch-preview-") as tmp:
                files = []
                for sid, key, pkg in todo:
                    f = Path(tmp) / ("%s.pptx" % key)
                    pkg.save(f)
                    files.append(f)
                # 一度に渡すと速い。失敗しても作れた分は使う
                try:
                    subprocess.run(["qlmanage", "-t", "-s", str(SIZE), "-o", tmp, *map(str, files)],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
                                   timeout=TIMEOUT_BASE + TIMEOUT_PER_SLIDE * len(files))
                except subprocess.TimeoutExpired:
                    self.errors[layer or "base"] = "一部のスライドの画像を作れませんでした（Quick Look が応答しません）"
                for sid, key, _ in todo:
                    png = Path(tmp) / ("%s.pptx.png" % key)
                    if png.exists():
                        shutil.move(str(png), self.dir / ("%s.png" % key))
                    else:
                        mapping.pop(sid, None)
        tmp_map = self._map_path(layer).with_suffix(".tmp")
        tmp_map.write_text(json.dumps(mapping, indent=0) + "\n", encoding="utf-8")
        tmp_map.replace(self._map_path(layer))
        self._cleanup()

    def _cleanup(self) -> None:
        """どの対応表からも参照されない画像を消す。"""
        used = set()
        for m in self.dir.glob("map-*.json"):
            used |= set(json.loads(m.read_text(encoding="utf-8")).values())
        for f in self.dir.glob("*.png"):
            if f.stem not in used:
                f.unlink(missing_ok=True)
