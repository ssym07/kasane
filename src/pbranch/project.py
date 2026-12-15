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
  slides/descriptions.json  スライドごとの説明(アプリ内だけのメモ。PPTXには書き出さない)
  graph.json           ノード(スライド参照・座標)
  branches.json        Branch(ノード列)
  exports/             書き出したPPTXと、その対応表(*.export.json)
  edit-session.json    PowerPointで編集中のときだけ存在する(edit.py)
  layers/, assets/     図形単位レイヤー(layer.py)
  revisions/           履歴(history.py)
  scripts.json         発表原稿(scripts.py)
"""
from __future__ import annotations

import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from lxml import etree

from .deck import RID, RT_SLIDE, assign_ids, clone_slide, new_id, slide_refs
from .opc import NS, RT, Package, qn

FORMAT = "pbranch/0.1"
BRANCH_NAME = re.compile(r"^[^\s/\\:*?\"<>|][^/\\:*?\"<>|]{0,63}$")
COLORS = ["#2563eb", "#db2777", "#16a34a", "#ea580c", "#7c3aed", "#0891b2", "#ca8a04", "#dc2626"]
X_STEP, Y_STEP = 260, 200
CARD_W, CARD_H = 214, 110  # GUIのカードの大きさ(重なり判定用、余白込みの目安)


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
        self.descriptions: dict[str, str] = _read(self.root / "slides/descriptions.json", {"descriptions": {}})["descriptions"]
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
        from .history import History

        from .scripts import Scripts, notes_by_slide

        sc = Scripts(root)  # 元の資料のノートを共通の原稿として取り込む
        for sid, text in notes_by_slide(pkg).items():
            if text.strip():
                sc.set(sid, "*", text)
        sc.save()
        History(root).commit("プロジェクトを作成（%s）" % Path(pptx).name)
        return cls(root)

    def save(self, fix_flow: bool = True) -> None:
        """保存する。fix_flow=True なら、矢印が左向きになっている・カードが重なっている所を右へずらす。"""
        self.check()
        if fix_flow:
            self.fix_flow()
        self.manifest["updated"] = _now()
        _write(self.root / "manifest.json", self.manifest)
        _write(self.root / "slides/index.json", {"slides": self.slides})
        present = {s["id"] for s in self.slides}
        self.descriptions = {k: v for k, v in self.descriptions.items() if k in present and v}
        _write(self.root / "slides/descriptions.json", {"descriptions": self.descriptions})
        _write(self.root / "graph.json", {"nodes": self.nodes})
        _write(self.root / "branches.json", {"branches": self.branches})

    @property
    def base_path(self) -> Path:
        return self.root / "slides/base.pptx"

    @property
    def editing(self) -> bool:
        """PowerPointでBaseを編集中か。編集中にアプリ側でBaseを変えると、次の保存で上書きされてしまう。"""
        return (self.root / "edit-session.json").exists()

    def _guard_base(self) -> None:
        if self.editing:
            raise ProjectError("PowerPointで編集中です。編集を終了してから操作してください。")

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

    def set_description(self, slide_id: str, text: str) -> None:
        """スライドの説明(簡単な内容のメモ)。空文字で削除。"""
        if self.slide(slide_id) is None:
            raise ProjectError("スライドがありません: %s" % slide_id)
        text = text.strip()
        if len(text) > 500:
            raise ProjectError("説明は500文字までです")
        if text:
            self.descriptions[slide_id] = text
        else:
            self.descriptions.pop(slide_id, None)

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

    def fix_flow(self) -> list[str]:
        """経路が左から右へ流れるように、必要なノードだけを右へずらす。動かしたノードIDを返す。

        - 矢印の先は、元のノードより X_STEP 以上右に置く(順にたどるので続きも一緒にずれる)。
        - 同じ行(縦の位置が近い)でカードが重なったら、右側のカードをさらに右へずらす。
        どちらも右へ動かすだけなので必ず止まる。既に条件を満たすノードは動かさない。
        """
        preds: dict[str, list[str]] = {n["id"]: [] for n in self.nodes}
        succs: dict[str, list[str]] = {n["id"]: [] for n in self.nodes}
        for e in self.edges():
            preds[e["target"]].append(e["source"])
            succs[e["source"]].append(e["target"])
        # トポロジカル順(check() 済みなので循環はない)
        indeg = {k: len(v) for k, v in preds.items()}
        queue = [n["id"] for n in self.nodes if indeg[n["id"]] == 0]
        order: list[str] = []
        while queue:
            k = queue.pop(0)
            order.append(k)
            for m in succs[k]:
                indeg[m] -= 1
                if indeg[m] == 0:
                    queue.append(m)
        rank = {k: i for i, k in enumerate(order)}
        by_id = {n["id"]: n for n in self.nodes}
        moved: set[str] = set()
        for _ in range(200):
            changed = False
            for k in order:
                need = max((by_id[p]["x"] + X_STEP for p in preds[k]), default=None)
                if need is not None and by_id[k]["x"] < need:
                    by_id[k]["x"] = need
                    moved.add(k)
                    changed = True
            row = sorted(self.nodes, key=lambda n: (n["x"], rank.get(n["id"], 0)))
            for i, a in enumerate(row):
                for b in row[i + 1:]:
                    if b["x"] - a["x"] >= CARD_W + 20:
                        break
                    if abs(b["y"] - a["y"]) < CARD_H:
                        b["x"] = a["x"] + CARD_W + 20
                        moved.add(b["id"])
                        changed = True
            if not changed:
                break
        return sorted(moved)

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
        sc = self.scripts()
        sc.drop(branch=name)
        sc.save()

    def rename_branch(self, name: str, new: str) -> None:
        if any(b["name"] == new for b in self.branches):
            raise ProjectError("同名のBranchがあります: %s" % new)
        self._transaction(lambda: self.branch(name).__setitem__("name", new))
        sc = self.scripts()
        sc.rename_branch(name, new)
        sc.save()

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

    def merge_options(self, name: str, dst: str) -> list[dict]:
        """Branch name の最後から dst に合流するときに引き継げる続き。

        dst を通る他のBranchごとに、dst から最後までのノード列。同じ続きはまとめる。
        """
        seq = self.branch(name)["nodes"]
        out: list[dict] = []
        for b in self.branches:
            if b["name"] == name or dst not in b["nodes"]:
                continue
            rest = b["nodes"][b["nodes"].index(dst):]
            same = next((o for o in out if o["nodes"] == rest), None)
            if same:
                same["branches"].append(b["name"])
            else:
                out.append({"branches": [b["name"]], "nodes": rest, "ok": not (set(rest) & set(seq))})
        return out

    def merge_into(self, name: str, dst: str, follow: str | None = None) -> list[str]:
        """Branch name の最後のスライドから dst に合流し、follow(Branch)の dst 以降を引き継ぐ。

        follow を省略すると、dst を通る他のBranchの続きが1通りならそれを使う。
        返り値: 追加したノード列。
        """
        self.node(dst)
        seq = self.branch(name)["nodes"]
        if dst in seq:
            raise ProjectError("合流先は既にこのBranchの経路にあります")
        opts = self.merge_options(name, dst)
        if follow:
            opt = next((o for o in opts if follow in o["branches"]), None)
            if opt is None:
                raise ProjectError("Branch %s は合流先を通っていません" % follow)
        elif len(opts) == 1:
            opt = opts[0]
        elif not opts:
            raise ProjectError("合流先は他のBranchの経路にありません")
        else:
            raise ProjectError("合流先を通るBranchが複数あります。どのBranchの続きを使うか指定してください")
        if not opt["ok"]:
            raise ProjectError("合流先の続きに、このBranchで既に通ったスライドが含まれるため合流できません")
        self.set_branch_nodes(name, seq + opt["nodes"])
        return opt["nodes"]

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
    def sync_base(self, pptx: str | Path, allow_delete: bool = False, hints: dict | None = None) -> dict:
        """PowerPointで編集したBase資料(全スライドを書き出したもの)を読み戻してBaseを更新する。

        新しいスライドはどのBranchにも属さないノードとして追加する。
        Baseから消えたスライドがある場合、allow_delete=True でなければ中断する
        (Branchの書き出し物を誤って読み戻した場合の事故防止)。
        """
        pkg = Package.open(pptx)
        registry, report = assign_ids(pkg, self.slides, hints)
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

    def _place(self, branch: str | None, after: str | None, new_nodes: list[str]) -> None:
        """新しいノードを branch の after の直後(after が経路に無ければ末尾)に入れる。"""
        if not branch:
            return
        seq = self.branch(branch)["nodes"]
        i = seq.index(after) + 1 if after in seq else len(seq)
        self.set_branch_nodes(branch, seq[:i] + new_nodes + seq[i:])

    def _commit_base(self, pkg: Package, fn) -> dict:
        """Base のパッケージを確定し(ID付与)、fn(登録簿の照合結果) でノード・経路を更新する。

        どこかで失敗したら Base もプロジェクトも元のまま。
        """
        registry, report = assign_ids(pkg, self.slides)
        snapshot = json.dumps([self.slides, self.nodes, self.branches, self.descriptions])
        self.slides = registry
        try:
            result = fn(report)
            self.check()
        except Exception:
            self.slides, self.nodes, self.branches, self.descriptions = json.loads(snapshot)
            raise
        shutil.copyfile(self.base_path, self.root / "slides/base.prev.pptx")
        pkg.save(self.base_path)
        self.save()
        return result

    def _node_pos(self, after: str | None, slide_id: str | None = None) -> tuple:
        anchor = self.node(after) if after else next((n for n in self.nodes if n["slide"] == slide_id), None)
        if anchor is None:
            return None, None
        return anchor["x"] + X_STEP, anchor["y"] + Y_STEP * 0.75

    def duplicate_slide(self, slide_id: str, branch: str | None = None, after: str | None = None) -> dict:
        """Base内でスライドを複製し(元の直後に置く)、新しいノードを作る。

        branch を指定すると、その経路の after ノードの直後(after が無ければ末尾)に入れる。
        返り値: {"slide": 新スライドID, "node": 新ノードID}
        """
        self._guard_base()
        rec = self.slide(slide_id)
        if rec is None:
            raise ProjectError("スライドがありません: %s" % slide_id)
        pkg = Package.open(self.base_path)
        ref = next((r for r in slide_refs(pkg) if r.sld_id == rec["sldId"]), None)
        if ref is None:
            raise ProjectError("Base資料にスライド %s が見つかりません" % slide_id)
        from .merge import insert_slide

        insert_slide(pkg, clone_slide(pkg, ref.part), ref.sld_id)
        x, y = self._node_pos(after, slide_id)

        def fn(report):
            new_slide = next(i for i, src in report.duplicated_slides if src == slide_id)
            if slide_id in self.descriptions:
                self.descriptions[new_slide] = self.descriptions[slide_id]
            sc = self.scripts()
            sc.copy_slide(slide_id, new_slide)
            sc.save()
            node = self.add_node(new_slide, x, y)
            self._place(branch, after, [node["id"]])
            return {"slide": new_slide, "node": node["id"]}

        return self._commit_base(pkg, fn)

    def create_branch_planned(self, name: str, plan: list[dict]) -> dict:
        """スライドごとに扱いを決めて新しいBranchを作る。

        plan: 経路順の [{"node": 元のノードID, "action": "share" | "duplicate" | "blank" | "skip"}]
          share     同じノード(スライド)をそのまま通る
          duplicate 元のスライドを複製した別のスライドを通る(Base内では元の直後に置く)
          blank     元のスライドと同じレイアウト・タイトルの空のスライドを通る(同上)
          skip      通らない
        返り値: {"branch": name, "nodes": [...]}。結果は保存まで行う。
        """
        from .merge import RT_LAYOUT, blank_slide_xml, insert_slide

        if any(b["name"] == name for b in self.branches):
            raise ProjectError("同名のBranchがあります: %s" % name)
        if not BRANCH_NAME.match(name):
            raise ProjectError("Branch名が不正です: %r" % name)
        actions = {"share", "duplicate", "blank", "skip"}
        for item in plan:
            if item.get("action") not in actions:
                raise ProjectError("不明な扱いです: %s" % item.get("action"))
            self.node(item["node"])
        creates = [i for i in plan if i["action"] in ("duplicate", "blank")]
        if not creates:
            self.create_branch(name)
            try:
                self.set_branch_nodes(name, [i["node"] for i in plan if i["action"] == "share"])
            except ProjectError:
                self.delete_branch(name)
                raise
            self.save()
            return {"branch": name, "nodes": self.branch(name)["nodes"]}

        self._guard_base()
        pkg = Package.open(self.base_path)
        refs = {r.sld_id: r for r in slide_refs(pkg)}
        for item in creates:
            rec = self.slide(self.node(item["node"])["slide"])
            if rec is None or rec["sldId"] not in refs:
                raise ProjectError("Base資料にスライドが見つかりません: %s" % item["node"])
            ref = refs[rec["sldId"]]
            if item["action"] == "duplicate":
                part = clone_slide(pkg, ref.part)
            else:
                layout = next(r.target for r in pkg.rels(ref.part) if r.type == RT_LAYOUT)
                part = pkg.unique_name("ppt/slides/slide%d.xml")
                pkg.add_part(part, blank_slide_xml(pkg, layout, rec.get("title", "")),
                             "application/vnd.openxmlformats-officedocument.presentationml.slide+xml")
                rels = pkg.rels(part)
                rels.add(RT_LAYOUT, layout)
                pkg.set_rels(rels)
            item["_sld"] = insert_slide(pkg, part, ref.sld_id)

        def fn(report):
            by_sld = {s["sldId"]: s["id"] for s in self.slides}
            path = []
            for item in plan:
                if item["action"] == "share":
                    path.append(item["node"])
                elif item["action"] in ("duplicate", "blank"):
                    src = self.node(item["node"])
                    new_slide = by_sld[item["_sld"]]
                    if item["action"] == "duplicate" and src["slide"] in self.descriptions:
                        self.descriptions[new_slide] = self.descriptions[src["slide"]]
                    if item["action"] == "duplicate":
                        sc = self.scripts()
                        sc.copy_slide(src["slide"], new_slide)
                        sc.save()
                    n = self.add_node(new_slide, src["x"], src["y"] + Y_STEP * 0.75)
                    path.append(n["id"])
            self.create_branch(name)
            self.set_branch_nodes(name, path)
            return {"branch": name, "nodes": path}

        return self._commit_base(pkg, fn)

    def layouts(self) -> list[dict]:
        from .merge import layouts

        return layouts(Package.open(self.base_path))

    def add_blank_slide(self, layout: str | None = None, title: str = "", branch: str | None = None,
                        after: str | None = None) -> dict:
        """レイアウトから空のスライドを作り、新しいノードとして branch の after の直後(無ければ末尾)に入れる。

        Base内では after ノードのスライドの直後(無ければ末尾)に置く。
        layout: レイアウトのパート名か名前。省略時は「タイトルのみ」相当、無ければ先頭。
        """
        from .merge import blank_slide_xml, insert_slide, layouts

        self._guard_base()
        pkg = Package.open(self.base_path)
        ls = layouts(pkg)
        if not ls:
            raise ProjectError("レイアウトがありません")
        lay = next((l for l in ls if layout in (l["part"], l["name"])), None) if layout else \
            next((l for l in ls if l["type"] == "titleOnly"), ls[0])
        if lay is None:
            raise ProjectError("レイアウトがありません: %s" % layout)
        part = pkg.unique_name("ppt/slides/slide%d.xml")
        pkg.add_part(part, blank_slide_xml(pkg, lay["part"], title), "application/vnd.openxmlformats-officedocument.presentationml.slide+xml")
        rels = pkg.rels(part)
        rels.add(RT + "slideLayout", lay["part"])
        pkg.set_rels(rels)
        after_slide = self.slide(self.node(after)["slide"]) if after else None
        sld = insert_slide(pkg, part, after_slide["sldId"] if after_slide else None)
        x, y = self._node_pos(after)

        def fn(report):
            new_slide = next(s["id"] for s in self.slides if s["sldId"] == sld)
            node = self.add_node(new_slide, x, y)
            self._place(branch, after, [node["id"]])
            return {"slide": new_slide, "node": node["id"]}

        return self._commit_base(pkg, fn)

    def sync_branch(self, branch: str, pptx: str | Path, export_map: list[dict], hints: dict | None = None) -> dict:
        """Branchの経路だけを書き出してPowerPointで編集したものを読み戻す。

        - 既存スライドの修正はBaseに反映する。
        - PowerPointで追加・複製したスライドはBaseに加え、その位置でBranchに入れる。
          複製にはスライドIDのタグも写るので、書き出したときの sldId のままのものを元、他を複製とする
          (複製が元より前にあっても、他のBranchから貼ったものでも、元のスライドは書き換えない)。
        - 同じスライドを2回通る経路で2回目の内容が1回目と違えば、2回目を別のスライドに分ける。
        - 並べ替えはBranchの順序に、削除はBranchから外すことに反映する(Baseからは消さない)。
        export_map: 書き出し時の [{"sldId", "node", "slide"}](export.json)。
        hints: {"slides": {編集ファイルのsldId: スライドID}, "shapes": {...}, "nodes": {スライドID: ノードID}}
            前回の読み戻しで振ったID(開いたまま保存した場合用)。
        返り値の "assigned_slides" / "assigned_shapes" / "assigned_nodes" を次回の hints に足す。
        """
        from .merge import Importer, insert_slide

        hints = hints or {}
        h_slides, h_shapes, h_nodes = hints.get("slides", {}), hints.get("shapes", {}), hints.get("nodes", {})
        b = self.branch(branch)
        ed = Package.open(pptx)
        base = Package.open(self.base_path)
        known = {s["id"]: s for s in self.slides}
        base_part = {r.sld_id: r.part for r in slide_refs(base)}
        exported = {m["sldId"]: m for m in export_map}

        from .deck import TAG_SLIDE, read_tags, write_tag
        from .layer import same_slide

        # 1. 編集ファイルの各スライドが、どのスライド(または新規)か
        entries = []
        for ref in slide_refs(ed):
            hinted = h_slides.get(ref.sld_id)
            tag = hinted or read_tags(ed, ref.part, ed.xml(ref.part).find("p:cSld", NS)).get(TAG_SLIDE)
            exp = exported.get(ref.sld_id)
            entries.append({"ref": ref, "kind": "new", "slide": None, "tag": tag if tag in known else None,
                            "original": bool(hinted or (exp and exp["slide"] == tag))})
        first: dict[str, dict] = {}  # スライドID -> 元とする出現
        for e in entries:
            if e["tag"] and e["original"]:
                first.setdefault(e["tag"], e)
        sent = {m["slide"] for m in export_map}
        for e in entries:  # 書き出した出現が消えてコピーだけがある = 切り取って貼った(移動)
            if e["tag"] in sent:
                first.setdefault(e["tag"], e)
        for e in entries:
            top = first.get(e["tag"])
            if top is e:
                e.update(kind="known", slide=e["tag"])
            elif top and e["original"] and same_slide(ed, top["ref"].part, e["ref"].part):
                e.update(kind="repeat", slide=e["tag"])  # 同じスライドを2回通す経路

        # 2. Base に取り込む(既存は置き換え、新規は直前のスライドの後ろに挿入)
        imp = Importer(ed, base)
        slide_map = {}
        for e in entries:
            if e["kind"] != "new":
                slide_map[e["ref"].part] = base_part[known[e["slide"]]["sldId"]]
        for e in entries:
            if e["kind"] == "new":
                e["part"] = base.unique_name("ppt/slides/slide%d.xml")
                base.parts[e["part"]] = b""  # 名前を確保
                slide_map[e["ref"].part] = e["part"]
        prev_sld = None
        for e in entries:
            if e["kind"] == "known":
                part = slide_map[e["ref"].part]
                imp.slide(e["ref"].part, part, slide_map)
                root = base.xml(part)  # 開いたままのファイルにはタグが無いことがある
                csld = root.find("p:cSld", NS)
                if read_tags(base, part, csld).get(TAG_SLIDE) != e["slide"]:
                    rels = base.rels(part)
                    write_tag(base, part, rels, csld, TAG_SLIDE, e["slide"])
                    base.set_rels(rels)
                    base.set_xml(part, root)
                prev_sld = known[e["slide"]]["sldId"]
            elif e["kind"] == "new":
                imp.slide(e["ref"].part, e["part"], slide_map)
                root = base.xml(e["part"])  # 複製元のスライドIDタグは外す(新しいIDを振らせる)
                for t in root.findall("p:cSld/p:custDataLst", NS):
                    t.getparent().remove(t)
                base.set_xml(e["part"], root)
                e["base_sld"] = insert_slide(base, e["part"], prev_sld)
                prev_sld = e["base_sld"]
            # repeat: 2回目以降の出現は取り込まない(1回目と同じ内容)

        # 図形IDのヒントを Base 側の sldId に読み替える
        to_base = {e["ref"].sld_id: (e.get("base_sld") or known[e["slide"]]["sldId"]) for e in entries if e["kind"] != "repeat"}
        from_base = {v: k for k, v in to_base.items()}
        shape_hints = {}
        for key, sid in h_shapes.items():
            s, cnv = key.split(":")
            if s in to_base:
                shape_hints["%s:%s" % (to_base[s], cnv)] = sid
        # 前回振ったスライドIDは、今回 known として扱われ、タグ無しでも Base 側の sldId で引き継がれる
        registry, report = assign_ids(base, self.slides, {"slides": {}, "shapes": shape_hints})

        def fn(_):
            nonlocal registry
            self.slides = registry
            assigned_nodes = {}
            path = []
            branch_nodes = set(b["nodes"])
            for e in entries:
                if e["kind"] == "new":
                    sid = next(s["id"] for s in registry if s["sldId"] == e["base_sld"])
                    e["slide"] = sid
                    nid = None
                else:
                    sid = e["slide"]
                    exp = exported.get(e["ref"].sld_id)
                    nid = exp["node"] if exp and exp.get("node") and exp["slide"] == sid else h_nodes.get(sid)
                    if nid and not any(n["id"] == nid for n in self.nodes):
                        nid = None
                    if nid is None:
                        nid = next((x for x in b["nodes"] if self.node(x)["slide"] == sid and x not in path), None)
                if nid is None or nid in path:
                    x, y = self._node_pos(path[-1] if path else None)
                    nid = self.add_node(sid, x, y)["id"]
                    assigned_nodes[sid] = nid
                path.append(nid)
            self.set_branch_nodes(branch, path)
            return {
                "branch": branch,
                "new_slides": [e["slide"] for e in entries if e["kind"] == "new"],
                "removed_from_branch": [n for n in branch_nodes if n not in path],
                "new_shapes": report.new_shapes,
                "duplicated_shapes": report.duplicated_shapes,
                # 移動(切り取って貼った)スライドも覚え、次の保存までにコピーされても元を取り違えないようにする
                "assigned_slides": {**{from_base[k]: v for k, v in report.assigned_slides.items() if k in from_base},
                                    **{e["ref"].sld_id: e["slide"] for e in entries if e["kind"] == "known" and not e["original"]}},
                "assigned_shapes": {"%s:%s" % (from_base[k.split(":")[0]], k.split(":")[1]): v
                                    for k, v in report.assigned_shapes.items() if k.split(":")[0] in from_base},
                "assigned_nodes": assigned_nodes,
                "slide_ids": {e["ref"].sld_id: e["slide"] for e in entries if e["kind"] != "repeat"},
            }

        snapshot = json.dumps([self.slides, self.nodes, self.branches])
        try:
            result = fn(None)
            self.check()
        except Exception:
            self.slides, self.nodes, self.branches = json.loads(snapshot)
            raise
        shutil.copyfile(self.base_path, self.root / "slides/base.prev.pptx")
        base.save(self.base_path)
        self.save()
        return result

    # ------------------------------------------------------------------ layers
    @property
    def layer_store(self):
        from .layer import LayerStore

        return LayerStore(self.root)

    def layers(self) -> list[dict]:
        return self.layer_store.index()

    def layer(self, key: str) -> dict:
        """IDか名前でレイヤーを引く。"""
        m = next((l for l in self.layers() if key in (l["id"], l["name"])), None)
        if m is None:
            raise ProjectError("レイヤーがありません: %s" % key)
        return m

    def create_layer(self, name: str) -> dict:
        self._guard_base()
        name = name.strip()
        if not BRANCH_NAME.match(name):
            raise ProjectError("レイヤー名が不正です: %r" % name)
        index = self.layers()
        if any(l["name"] == name for l in index):
            raise ProjectError("同名のレイヤーがあります: %s" % name)
        used = {l.get("color") for l in index}
        palette = COLORS[::-1]
        meta = {"id": new_id("l-", {l["id"] for l in index}), "name": name,
                "color": next((c for c in palette if c not in used), palette[len(index) % len(palette)])}
        self.layer_store.save_index(index + [meta])
        self.layer_store.save(meta["id"], {"format": "pbranch-layer/1", "slides": {}})
        return meta

    def rename_layer(self, key: str, new: str) -> None:
        meta = self.layer(key)
        new = new.strip()
        if not BRANCH_NAME.match(new) or any(l["name"] == new and l["id"] != meta["id"] for l in self.layers()):
            raise ProjectError("レイヤー名が不正か重複しています: %r" % new)
        self.layer_store.save_index([{**l, "name": new} if l["id"] == meta["id"] else l for l in self.layers()])

    def delete_layer(self, key: str) -> None:
        self._guard_base()
        meta = self.layer(key)
        self.layer_store.save_index([l for l in self.layers() if l["id"] != meta["id"]])
        self.layer_store.remove(meta["id"])
        sc = self.scripts()
        sc.drop(layer=meta["id"])
        sc.save()

    def shape_hashes(self) -> dict[str, dict[str, str]]:
        """Baseの図形ハッシュ(見直し判定用)。Baseが変わるまでキャッシュする。"""
        from .layer import base_hashes

        st = self.base_path.stat()
        stamp = [st.st_mtime_ns, st.st_size]
        cache = self.root / "slides/shape-hashes.json"
        if cache.exists():
            c = json.loads(cache.read_text(encoding="utf-8"))
            if c.get("stamp") == stamp:
                return c["hashes"]
        hashes = base_hashes(Package.open(self.base_path))
        _write(cache, {"stamp": stamp, "hashes": hashes})
        return hashes

    def layer_summary(self, meta: dict, hashes: dict | None = None) -> dict:
        from .layer import stale_of

        data = self.layer_store.load(meta["id"])
        counts = {"replaced": 0, "added": 0, "removed": 0}
        for spec in data["slides"].values():
            for o in spec["order"]:
                if "own" in o:
                    counts["replaced" if "base_hash" in o else "added"] += 1
            counts["removed"] += len(spec.get("removed", []))
        stale = stale_of(self.layer_store, meta["id"], hashes if hashes is not None else self.shape_hashes())
        for x in stale:
            s = self.slide(x["slide"])
            x["shape_name"] = (s or {}).get("names", {}).get(x["shape"] or "", "")
        return {**meta, "changed_slides": sorted(data["slides"]), "counts": counts, "stale": stale}

    def sync_layer(self, key: str, pptx: str | Path, hints: dict | None = None, scope: set[str] | None = None,
                   exported: set[str] | None = None) -> dict:
        """PowerPointで編集したレイヤー(全スライド)を読み戻し、Baseとの図形単位の差分として保存する。"""
        from .layer import extract

        meta = self.layer(key)
        used = {h for s in self.slides for h in s["shapes"]}
        for m in self.layers():
            for spec in self.layer_store.load(m["id"])["slides"].values():
                used |= {o["own"] for o in spec["order"] if "own" in o}
        report = extract(self.layer_store, meta["id"], Package.open(self.base_path), Package.open(pptx), used, hints, scope, exported)
        self.save()  # 更新時刻を進めてGUIに知らせる
        return report

    def layer_summaries(self) -> list[dict]:
        metas = self.layers()
        if not metas:
            return []
        hashes = self.shape_hashes()
        return [self.layer_summary(m, hashes) for m in metas]

    def resolve_stale(self, key: str, slide_id: str, shape_id: str, action: str) -> None:
        """見直し対象の図形を、accept=今のBaseを確認済みにする / revert=レイヤーの置き換えをやめてBaseに戻す。"""
        self._guard_base()
        meta = self.layer(key)
        data = self.layer_store.load(meta["id"])
        spec = data["slides"].get(slide_id)
        entry = next((o for o in (spec or {}).get("order", []) if o.get("own") == shape_id and "base_hash" in o), None)
        if entry is None:
            raise ProjectError("見直し対象の図形がありません")
        cur = self.shape_hashes().get(slide_id, {}).get(shape_id)
        if action == "accept":
            if cur is None:
                entry.pop("base_hash")  # Baseから消えた: レイヤーの追加図形として残す
            else:
                entry["base_hash"] = cur
        elif action == "revert":
            if cur is None:
                spec["order"].remove(entry)
            else:
                spec["order"][spec["order"].index(entry)] = {"base": shape_id}
        else:
            raise ProjectError("不明な操作です: %s" % action)
        self.layer_store.save(meta["id"], data)

    # ------------------------------------------------------------------ scripts
    def scripts(self):
        from .scripts import Scripts

        return Scripts(self.root)

    def script_rows(self, branch: str | None, layer: str | None) -> list[dict]:
        """Branchの経路(省略時はBaseの全スライド)の順に、使う原稿を並べる。"""
        lid = self.layer(layer)["id"] if layer else None
        sc = self.scripts()
        if branch:
            items = [(n["id"], s) for n, s in self.path_slides(branch)]
        else:
            items = [(None, s) for s in self.slides]
        order = {s["id"]: i + 1 for i, s in enumerate(self.slides)}
        out = []
        for nid, s in items:
            r = sc.resolve(s["id"], branch, lid)
            out.append({"node": nid, "slide": s["id"], "order": order[s["id"]], "title": s["title"],
                        "text": r["text"], "source": r["source"], "fallback": r["fallback"],
                        "branch_specific": bool(r["source"] and r["source"].startswith("B:"))})
        return out

    def set_script(self, slide_id: str, text: str, branch: str | None = None, layer: str | None = None) -> None:
        """原稿を書く。branch を指定するとそのBranchだけの原稿、layer を指定するとそのレイヤーの原稿。"""
        from .scripts import scope_key

        if self.slide(slide_id) is None:
            raise ProjectError("スライドがありません: %s" % slide_id)
        if branch:
            self.branch(branch)
        lid = self.layer(layer)["id"] if layer else None
        sc = self.scripts()
        sc.set(slide_id, scope_key(branch, lid), text)
        sc.save()

    def import_notes(self, overwrite: bool = False) -> int:
        """Base資料のノートを共通の原稿として取り込む。既に共通の原稿があるスライドは overwrite=False なら飛ばす。"""
        from .scripts import notes_by_slide

        sc = self.scripts()
        n = 0
        for sid, text in notes_by_slide(Package.open(self.base_path)).items():
            if text.strip() and (overwrite or not sc.get(sid, "*")):
                sc.set(sid, "*", text)
                n += 1
        sc.save()
        return n

    def sync_notes(self, pptx: str | Path, sent: dict, branch: str | None, layer_id: str | None,
                   ids: dict[str, str] | None = None) -> int:
        """PowerPointで直したノートを原稿に書き戻す。sent は書き出し時の原稿(apply_to_package の返り値)。

        書き出した原稿と違うノートだけを書き戻し、sent も更新する。返り値: 書き戻したスライド数。
        ids: {編集ファイルの sldId: スライドID}(コピーしたスライドのノートを元のスライドに書かないため)。
        """
        from .scripts import notes_by_slide, writeback_key

        known = {s["id"] for s in self.slides}
        sc = self.scripts()
        n = 0
        for sid, text in notes_by_slide(Package.open(pptx), ids).items():
            if sid not in known:
                continue
            prev = sent.get(sid, {})
            if text.strip() == (prev.get("text") or "").strip():
                continue
            key = writeback_key(prev, branch, layer_id)
            sc.set(sid, key, text)
            sent[sid] = {"source": key if text.strip() else None, "fallback": False, "text": text}
            n += 1
        sc.save()
        return n

    # ------------------------------------------------------------------ history
    def commit(self, message: str) -> dict:
        from .history import History

        return History(self.root).commit(message)

    def restore(self, rev_id: str) -> dict:
        from .history import History, HistoryError

        self._guard_base()
        try:
            return History(self.root).restore(rev_id)
        except HistoryError as e:
            raise ProjectError(str(e))

    def to_dict(self) -> dict:
        return {
            "root": str(self.root),
            "manifest": self.manifest,
            "slides": [{**s, "description": self.descriptions.get(s["id"], "")} for s in self.slides],
            "nodes": self.nodes,
            "edges": self.edges(),
            "branches": self.branches,
            "issues": self.issues(),
            "editing": self.editing,
            "layers": self.layer_summaries(),
        }
