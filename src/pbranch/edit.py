"""PowerPointでのBase編集を、保存のたびに自動で読み戻す編集セッション。

流れ:
  start()  Base全体を exports/<名前>-edit.pptx に書き出し、PowerPointで開く。
  check()  ファイルが保存されて落ち着いたら(更新から SETTLE 秒)読み戻す。サーバが定期的に呼ぶ。
  stop()   セッションを終える。

PowerPointで開いたまま保存を繰り返すと、前回の読み戻しで振ったIDはファイル側に書き込まれていない。
そこで、振ったIDを「ファイル側の sldId / cNvPr id」をキーに覚えておき、次回の読み戻しに渡す(hints)。
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from .export import export_branch
from .project import Project, ProjectError

SESSION_FILE = "edit-session.json"
SETTLE = 1.5  # 保存直後の書き込み途中を読まないための待ち時間(秒)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class EditSession:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.path = self.root / SESSION_FILE

    def load(self) -> dict | None:
        if not self.path.exists():
            return None
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _save(self, state: dict) -> None:
        self.path.write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    def public(self) -> dict:
        """GUI向けの状態(hints は除く)。"""
        st = self.load()
        if st is None:
            return {"active": False}
        return {"active": True, **{k: v for k, v in st.items() if k not in ("hints", "export_map")}}

    # ------------------------------------------------------------------ 操作
    def start(self, open_app: bool = True, layer: str | None = None, branch: str | None = None) -> dict:
        """編集を始める。

        layer : そのレイヤーを重ねた状態で編集する(読み戻すとレイヤーの差分になる)。
        branch: そのBranchの経路のスライドだけを経路順に開く。省略時はBase全体。
        """
        st = self.load()
        if st is not None:
            lid = Project(self.root).layer(layer)["id"] if layer else None
            if st.get("layer") != lid or st.get("branch") != branch:
                raise ProjectError("別の編集が進行中です。先に終了してください。")
        if st is None:
            p = Project(self.root)
            meta = p.layer(layer) if layer else None
            if branch:
                p.branch(branch)
            label = p.manifest["name"] + ("-" + branch if branch else "") + ("-" + meta["name"] if meta else "")
            safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in label)
            out, mapping = export_branch(p, branch, self.root / "exports" / ("%s-edit.pptx" % safe), layer=meta["id"] if meta else None)
            stat = out.stat()
            st = {
                "file": str(out),
                "layer": meta["id"] if meta else None,
                "layer_name": meta["name"] if meta else None,
                "branch": branch,
                "export_map": mapping,
                "started": _now(),
                "mtime": stat.st_mtime,
                "syncs": 0,
                "last_sync": None,
                "last_report": None,
                "error": None,
                "needs_confirm": False,
                "hints": {"slides": {}, "shapes": {}, "nodes": {}},
            }
            self._save(st)
        if open_app and sys.platform == "darwin":
            subprocess.run(["open", st["file"]], check=False)
        return self.public()

    def stop(self) -> None:
        self.path.unlink(missing_ok=True)

    def check(self, now: float | None = None) -> bool:
        """保存されていれば読み戻す。読み戻したら True。"""
        st = self.load()
        if st is None:
            return False
        f = Path(st["file"])
        if not f.exists():
            return False
        mtime = f.stat().st_mtime
        if mtime == st["mtime"] or (now or time.time()) - mtime < SETTLE:
            return False
        return self._sync(st, mtime, allow_delete=False)

    def confirm_delete(self) -> bool:
        """スライドの削除を含む読み戻しを、利用者の確認後に実行する。"""
        st = self.load()
        if st is None:
            raise ProjectError("編集セッションがありません")
        return self._sync(st, Path(st["file"]).stat().st_mtime, allow_delete=True)

    def _sent_from_export(self, st: dict) -> dict:
        rec = Path(st["file"]).with_name(Path(st["file"]).stem + ".export.json")
        return json.loads(rec.read_text(encoding="utf-8")).get("scripts", {}) if rec.exists() else {}

    def _sync(self, st: dict, mtime: float, allow_delete: bool) -> bool:
        st["mtime"] = mtime  # 失敗しても同じ保存を何度も読み直さない
        try:
            p = Project(self.root)
            if st.get("layer"):
                report = p.sync_layer(st["layer"], st["file"], st["hints"]["shapes"],
                                      scope={m["slide"] for m in st.get("export_map", [])} if st.get("branch") else None,
                                      exported={m["sldId"] for m in st.get("export_map", [])})
                ids = {m["sldId"]: m["slide"] for m in st.get("export_map", [])}
            elif st.get("branch"):
                report = p.sync_branch(st["branch"], st["file"], st["export_map"], st["hints"])
                st["hints"].setdefault("nodes", {}).update(report.pop("assigned_nodes", {}))
                ids = report.pop("slide_ids")
            else:
                report = p.sync_base(st["file"], allow_delete=allow_delete, hints=st["hints"])
                ids = {s["sldId"]: s["id"] for s in p.slides}
        except Exception as e:  # 保存途中の壊れたZIPなども含め、セッションは止めずに知らせる
            st["error"] = str(e)
            st["needs_confirm"] = "消えます" in str(e)
            self._save(st)
            return False
        # ノート欄の原稿の書き戻し(スライドの取り込みが済んでから)
        try:
            sent = st.setdefault("scripts_sent", self._sent_from_export(st))
            report["notes_updated"] = p.sync_notes(st["file"], sent, st.get("branch"), st.get("layer"), ids)
        except Exception as e:
            report["notes_error"] = str(e)
        st["hints"]["slides"].update(report.pop("assigned_slides", {}))
        st["hints"]["shapes"].update(report.pop("assigned_shapes", {}))
        st["syncs"] += 1
        st["last_sync"] = _now()
        st["last_report"] = report
        st["error"] = None
        st["needs_confirm"] = False
        self._save(st)
        return True
