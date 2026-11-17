"""プロジェクト(.pbranch ディレクトリ)の読み書きと、グラフ・Branch の操作。

正本の決め方(README「未決定事項」へのMVP 1での回答):
  - Branch(ノードIDの順序付きリスト)を正本とし、エッジは全Branchの隣接ペアから導出する。
    エッジを別に保存しないので、GraphとBranchの不整合は起きない。
  - ノードはスライドへの参照と画面上の座標を持つ。どのBranchにも属さないノードも置ける。
  - メタデータはJSONファイル群を正本とする(差分が読めて、将来Gitで管理しやすい)。

ディレクトリ構成:
  manifest.json        形式・名前・日時
  slides/base.pptx     タグ埋め込み済みのBase資料(全スライド)
  slides/index.json    スライドの登録簿(ID・sldId・図形ID・表示用テキスト)
  graph.json           ノード(スライド参照・座標)
  branches.json        Branch(ノード列)
  exports/             書き出したPPTXと、その対応表(*.export.json)
"""
from __future__ import annotations

import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from .deck import assign_ids, new_id
from .opc import Package

FORMAT = "pbranch/0.1"
BRANCH_NAME = re.compile(r"^[^\s/\\:*?\"<>|][^/\\:*?\"<>|]{0,63}$")
COLORS = ["#2563eb", "#db2777", "#16a34a", "#ea580c", "#7c3aed", "#0891b2", "#ca8a04", "#dc2626"]
X_STEP, Y_STEP = 260, 200


class ProjectError(Exception):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read(path: Path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, data) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(path)


class Project:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        manifest = _read(self.root / "manifest.json", None)
        if manifest is None:
            raise ProjectError("プロジェクトが見つかりません: %s" % self.root)
        if manifest.get("format") != FORMAT:
            raise ProjectError("未対応の形式です: %s" % manifest.get("format"))
        self.manifest = manifest
        self.slides: list[dict] = _read(self.root / "slides/index.json", {"slides": []})["slides"]
        self.nodes: list[dict] = _read(self.root / "graph.json", {"nodes": []})["nodes"]
        b = _read(self.root / "branches.json", {"branches": []})
        self.branches: list[dict] = b["branches"]

    # ------------------------------------------------------------------ create / save
    @classmethod
    def create(cls, root: str | Path, pptx: str | Path, name: str | None = None) -> "Project":
        root = Path(root)
        if root.exists() and any(root.iterdir()):
            raise ProjectError("既に存在します: %s" % root)
        pkg = Package.open(pptx)
        registry, _ = assign_ids(pkg)
        (root / "slides").mkdir(parents=True, exist_ok=True)
        (root / "exports").mkdir(exist_ok=True)
        pkg.save(root / "slides/base.pptx")
        name = name or Path(pptx).stem
        _write(root / "manifest.json", {"format": FORMAT, "name": name, "created": _now(), "updated": _now()})
        _write(root / "slides/index.json", {"slides": registry})
        used: set[str] = set()
        nodes = [{"id": new_id("n-", used), "slide": s["id"], "x": i * X_STEP, "y": 0} for i, s in enumerate(registry)]
        _write(root / "graph.json", {"nodes": nodes})
        _write(root / "branches.json", {"branches": [{"name": "main", "color": COLORS[0], "nodes": [n["id"] for n in nodes]}]})
        return cls(root)

    def save(self) -> None:
        self.check()
        self.manifest["updated"] = _now()
        _write(self.root / "manifest.json", self.manifest)
        _write(self.root / "slides/index.json", {"slides": self.slides})
        _write(self.root / "graph.json", {"nodes": self.nodes})
        _write(self.root / "branches.json", {"branches": self.branches})

    @property
    def base_path(self) -> Path:
        return self.root / "slides/base.pptx"

    # ------------------------------------------------------------------ lookup
    def slide(self, sid: str) -> dict | None:
        return next((s for s in self.slides if s["id"] == sid), None)

    def node(self, nid: str) -> dict:
        n = next((n for n in self.nodes if n["id"] == nid), None)
        if n is None:
            raise ProjectError("ノードがありません: %s" % nid)
        return n

    def branch(self, name: str) -> dict:
        b = next((b for b in self.branches if b["name"] == name), None)
        if b is None:
            raise ProjectError("Branchがありません: %s" % name)
        return b

    def edges(self) -> list[dict]:
        """全Branchの隣接ペアから導出したエッジ。同じエッジを通るBranchをまとめる。"""
        out: dict[tuple[str, str], list[str]] = {}
        for b in self.branches:
            for a, c in zip(b["nodes"], b["nodes"][1:]):
                out.setdefault((a, c), []).append(b["name"])
        return [{"source": a, "target": c, "branches": names} for (a, c), names in out.items()]

    # ------------------------------------------------------------------ validation
    def issues(self) -> list[dict]:
        """保存は妨げないが利用者に知らせる問題(参照先スライドの削除など)。"""
        out = []
        slide_ids = {s["id"] for s in self.slides}
        for n in self.nodes:
            if n["slide"] not in slide_ids:
                out.append({"level": "warning", "node": n["id"], "message": "参照先のスライド %s がBaseから削除されています" % n["slide"]})
        for b in self.branches:
            if not b["nodes"]:
                out.append({"level": "warning", "branch": b["name"], "message": "Branch %s にスライドがありません" % b["name"]})
            for nid in b["nodes"]:
                n = next((x for x in self.nodes if x["id"] == nid), None)
                if n and n["slide"] not in slide_ids:
                    out.append({"level": "error", "branch": b["name"], "node": nid,
                                "message": "Branch %s が削除済みスライドを通っています(書き出せません)" % b["name"]})
        return out

    def check(self) -> None:
        """保存してはいけない不整合(壊れた参照・重複・循環)を検出したら例外。"""
        node_ids = [n["id"] for n in self.nodes]
        if len(node_ids) != len(set(node_ids)):
            raise ProjectError("ノードIDが重複しています")
        names = [b["name"] for b in self.branches]
        if len(names) != len(set(names)):
            raise ProjectError("Branch名が重複しています")
        ids = set(node_ids)
        for b in self.branches:
            if not BRANCH_NAME.match(b["name"]):
                raise ProjectError("Branch名が不正です: %r" % b["name"])
            missing = [n for n in b["nodes"] if n not in ids]
            if missing:
                raise ProjectError("Branch %s が存在しないノードを参照しています: %s" % (b["name"], missing))
            if len(b["nodes"]) != len(set(b["nodes"])):
                raise ProjectError("Branch %s が同じノードを2回通っています" % b["name"])
        cycle = self._find_cycle()
        if cycle:
            raise ProjectError("経路が循環します: %s" % " → ".join(cycle))

    def _find_cycle(self) -> list[str] | None:
        adj: dict[str, list[str]] = {}
        for e in self.edges():
            adj.setdefault(e["source"], []).append(e["target"])
        state: dict[str, int] = {}
        path: list[str] = []

        def visit(n: str) -> list[str] | None:
            state[n] = 1
            path.append(n)
            for m in adj.get(n, []):
                if state.get(m) == 1:
                    return path[path.index(m):] + [m]
                if m not in state:
                    c = visit(m)
                    if c:
                        return c
            state[n] = 2
            path.pop()
            return None

        for n in list(adj):
            if n not in state:
                c = visit(n)
                if c:
                    return c
        return None

    def _transaction(self, fn):
        """操作を適用し、check() に通らなければ元に戻す。"""
        snapshot = json.dumps([self.nodes, self.branches])
        try:
            result = fn()
            self.check()
            return result
        except Exception:
            self.nodes, self.branches = json.loads(snapshot)
            raise

    # ------------------------------------------------------------------ node ops
    def add_node(self, slide_id: str, x: float | None = None, y: float | None = None) -> dict:
        if self.slide(slide_id) is None:
            raise ProjectError("スライドがありません: %s" % slide_id)
        if x is None:
            x = max((n["x"] for n in self.nodes), default=-X_STEP) + X_STEP
        if y is None:
            y = max((n["y"] for n in self.nodes), default=-Y_STEP) + Y_STEP
        n = {"id": new_id("n-", {n["id"] for n in self.nodes}), "slide": slide_id, "x": x, "y": y}
        self.nodes.append(n)
        return n

    def remove_node(self, nid: str) -> None:
        self.node(nid)
        self.nodes = [n for n in self.nodes if n["id"] != nid]
        for b in self.branches:
            b["nodes"] = [x for x in b["nodes"] if x != nid]

    def move_nodes(self, positions: dict[str, dict]) -> None:
        for nid, pos in positions.items():
            n = self.node(nid)
            n["x"], n["y"] = float(pos["x"]), float(pos["y"])

    def auto_layout(self) -> None:
        """経路の深さ(最長経路の段数)で列、Branchの並び順で行を決めて配置する。

        共通部分は上の行に揃い、分岐した部分だけが下の行にずれる。どの経路にもないノードは最下段に並べる。
        """
        preds: dict[str, set[str]] = {n["id"]: set() for n in self.nodes}
        for e in self.edges():
            preds[e["target"]].add(e["source"])
        rank: dict[str, int] = {}

        def depth(n: str) -> int:
            if n not in rank:
                rank[n] = 0  # check() 済みで循環はない
                rank[n] = max((depth(p) + 1 for p in preds[n]), default=0)
            return rank[n]

        lane: dict[str, int] = {}
        for i, b in enumerate(self.branches):
            for nid in b["nodes"]:
                lane.setdefault(nid, i)
        used: dict[tuple[int, int], int] = {}
        loose = 0
        lanes = max(lane.values(), default=-1) + 1
        rows_per_lane: dict[int, int] = {}
        placed: dict[str, tuple[int, int]] = {}
        for n in self.nodes:
            if n["id"] in lane:
                col = depth(n["id"])
                key = (col, lane[n["id"]])
                sub = used.get(key, 0)
                used[key] = sub + 1
                rows_per_lane[lane[n["id"]]] = max(rows_per_lane.get(lane[n["id"]], 1), sub + 1)
                placed[n["id"]] = (col, lane[n["id"]], sub)
        offsets, y = {}, 0
        for ln in range(lanes):
            offsets[ln] = y
            y += rows_per_lane.get(ln, 1)
        for n in self.nodes:
            if n["id"] in placed:
                col, ln, sub = placed[n["id"]]
                n["x"], n["y"] = col * X_STEP, (offsets[ln] + sub) * Y_STEP * 0.75
            else:
                n["x"], n["y"] = loose * X_STEP, (y + 0.5) * Y_STEP * 0.75
                loose += 1

    # ------------------------------------------------------------------ branch ops
    def create_branch(self, name: str, base: str | None = None, until: str | None = None) -> dict:
        """新しいBranch。base を指定すると、その経路(until を指定すればそのノードまで)を引き継ぐ。"""
        if any(b["name"] == name for b in self.branches):
            raise ProjectError("同名のBranchがあります: %s" % name)
        nodes: list[str] = []
        if base:
            nodes = list(self.branch(base)["nodes"])
            if until:
                if until not in nodes:
                    raise ProjectError("%s は %s 上にありません" % (until, base))
                nodes = nodes[: nodes.index(until) + 1]
        used = {b.get("color") for b in self.branches}
        color = next((c for c in COLORS if c not in used), COLORS[len(self.branches) % len(COLORS)])
        b = {"name": name, "color": color, "nodes": nodes}
        return self._transaction(lambda: (self.branches.append(b), b)[1])

    def delete_branch(self, name: str) -> None:
        self.branch(name)
        self.branches = [b for b in self.branches if b["name"] != name]

    def rename_branch(self, name: str, new: str) -> None:
        if any(b["name"] == new for b in self.branches):
            raise ProjectError("同名のBranchがあります: %s" % new)
        self._transaction(lambda: self.branch(name).__setitem__("name", new))

    def set_branch_nodes(self, name: str, nodes: list[str]) -> None:
        self._transaction(lambda: self.branch(name).__setitem__("nodes", list(nodes)))

    def connect(self, name: str, src: str, dst: str) -> None:
        """Branch上で src の次に dst を通るようにする。

        - dst が経路上にない: src の直後に挿入する(分岐・合流先の追加)。
        - dst が src より後ろにある: 間のノードを経路から外す(スキップ)。
        - src が経路上にない場合、経路が空なら [src, dst] で始める。
        """
        def op():
            b = self.branch(name)
            self.node(src), self.node(dst)
            seq = b["nodes"]
            if src not in seq:
                if seq:
                    raise ProjectError("%s は Branch %s 上にありません" % (src, name))
                b["nodes"] = [src, dst]
                return
            i = seq.index(src)
            if dst not in seq:
                b["nodes"] = seq[: i + 1] + [dst] + seq[i + 1:]
            elif seq.index(dst) > i:
                b["nodes"] = seq[: i + 1] + seq[seq.index(dst):]
            else:
                raise ProjectError("%s は %s より前にあるため接続すると循環します" % (dst, src))

        self._transaction(op)

    def path_slides(self, name: str) -> list[tuple[dict, dict]]:
        """Branchの経路を (ノード, スライド) の列で返す。"""
        out = []
        for nid in self.branch(name)["nodes"]:
            n = self.node(nid)
            s = self.slide(n["slide"])
            if s is None:
                raise ProjectError("Branch %s が削除済みスライド %s を通っています" % (name, n["slide"]))
            out.append((n, s))
        return out

    # ------------------------------------------------------------------ base sync
    def sync_base(self, pptx: str | Path, allow_delete: bool = False) -> dict:
        """PowerPointで編集したBase資料(全スライドを書き出したもの)を読み戻してBaseを更新する。

        新しいスライドはどのBranchにも属さないノードとして追加する。
        Baseから消えたスライドがある場合、allow_delete=True でなければ中断する
        (Branchの書き出し物を誤って読み戻した場合の事故防止)。
        """
        pkg = Package.open(pptx)
        registry, report = assign_ids(pkg, self.slides)
        if report.deleted_slides and not allow_delete:
            raise ProjectError(
                "%d枚のスライドがBaseから消えます(%s)。Branchの書き出し物ではなくBase全体を読み戻してください。"
                "削除が意図どおりなら allow_delete を指定してください。"
                % (len(report.deleted_slides), ", ".join(report.deleted_slides[:5])))
        backup = self.root / "slides/base.prev.pptx"
        shutil.copyfile(self.base_path, backup)
        pkg.save(self.base_path)
        self.slides = registry
        y = max((n["y"] for n in self.nodes), default=0) + Y_STEP
        known_slides = {n["slide"] for n in self.nodes}
        index = {s["id"]: i for i, s in enumerate(registry)}
        for sid in [s["id"] for s in registry if s["id"] not in known_slides]:
            self.add_node(sid, x=index[sid] * X_STEP, y=y)
        self.save()
        return report.as_dict()

    def to_dict(self) -> dict:
        return {
            "root": str(self.root),
            "manifest": self.manifest,
            "slides": self.slides,
            "nodes": self.nodes,
            "edges": self.edges(),
            "branches": self.branches,
            "issues": self.issues(),
        }
