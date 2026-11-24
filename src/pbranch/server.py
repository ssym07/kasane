"""GUI用のローカルHTTPサーバ。web/dist の静的ファイルとJSON APIを提供する。

リクエストごとにディスクからプロジェクトを読み直すので、CLIと併用しても状態がずれない。
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from fastapi import Body, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .edit import EditSession
from .export import export_branch
from .project import Project, ProjectError

def _web_dist() -> Path:
    """GUIの場所。Macアプリに同梱したもの(pbranch/web) → 開発中のリポジトリ(web/dist)の順に探す。"""
    if os.environ.get("PBRANCH_WEB_DIST"):
        return Path(os.environ["PBRANCH_WEB_DIST"])
    bundled = Path(__file__).resolve().parent / "web"
    return bundled if (bundled / "index.html").exists() else Path(__file__).resolve().parents[2] / "web" / "dist"


WEB_DIST = _web_dist()


def create_app(project_root: str | Path) -> FastAPI:
    root = Path(project_root)
    Project(root)  # 存在確認
    app = FastAPI(title="pbranch")
    lock = threading.Lock()
    session = EditSession(root)
    from .preview import Previews

    previews = Previews(root)

    def watch():
        """PowerPointでの保存を待ち受けて読み戻す。"""
        while True:
            time.sleep(1.0)
            try:
                with lock:
                    session.check()
            except Exception as e:  # 監視スレッドは止めない
                print("edit watcher:", e, file=sys.stderr)

    threading.Thread(target=watch, daemon=True).start()

    def mutate(fn):
        with lock:
            p = Project(root)
            try:
                result = fn(p)
                p.save()
            except ProjectError as e:
                raise HTTPException(400, str(e))
            out = p.to_dict()
            if isinstance(result, dict):
                out["result"] = result
            return out

    @app.get("/api/project")
    def get_project():
        return Project(root).to_dict()

    @app.post("/api/nodes")
    def add_node(slide: str = Body(...), x: float | None = Body(None), y: float | None = Body(None),
                 append_to: str | None = Body(None)):
        def op(p: Project):
            n = p.add_node(slide, x, y)
            if append_to:
                p.set_branch_nodes(append_to, p.branch(append_to)["nodes"] + [n["id"]])
            return {"node": n["id"]}
        return mutate(op)

    @app.put("/api/nodes/positions")
    def move_nodes(positions: dict[str, dict] = Body(..., embed=True)):
        # ドラッグで置いた位置はそのまま尊重する(自動でずらさない)
        with lock:
            p = Project(root)
            try:
                p.move_nodes(positions)
                p.save(fix_flow=False)
            except ProjectError as e:
                raise HTTPException(400, str(e))
            return p.to_dict()

    @app.post("/api/layout")
    def layout():
        return mutate(lambda p: p.auto_layout())

    @app.delete("/api/nodes/{nid}")
    def remove_node(nid: str):
        return mutate(lambda p: p.remove_node(nid))

    @app.post("/api/branches")
    def create_branch(name: str = Body(...), base: str | None = Body(None), until: str | None = Body(None)):
        return mutate(lambda p: p.create_branch(name, base, until) and None)

    @app.post("/api/branches/planned")
    def create_branch_planned(name: str = Body(...), plan: list[dict] = Body(...)):
        return mutate(lambda p: p.create_branch_planned(name, plan))

    @app.patch("/api/branches/{name}")
    def update_branch(name: str, new_name: str | None = Body(None), nodes: list[str] | None = Body(None)):
        def op(p: Project):
            if nodes is not None:
                p.set_branch_nodes(name, nodes)
            if new_name and new_name != name:
                p.rename_branch(name, new_name)
        return mutate(op)

    @app.delete("/api/branches/{name}")
    def delete_branch(name: str):
        return mutate(lambda p: p.delete_branch(name))

    @app.post("/api/branches/{name}/merge")
    def merge(name: str, target: str = Body(...), follow: str | None = Body(None)):
        return mutate(lambda p: {"added": p.merge_into(name, target, follow)})

    @app.post("/api/branches/{name}/connect")
    def connect(name: str, source: str = Body(...), target: str = Body(...)):
        return mutate(lambda p: p.connect(name, source, target))

    @app.post("/api/export")
    def export(branch: str | None = Body(None), layer: str | None = Body(None)):
        with lock:
            p = Project(root)
            try:
                out, mapping = export_branch(p, branch, layer=layer)
            except ProjectError as e:
                raise HTTPException(400, str(e))
            return {"file": out.name, "path": str(out), "slides": len(mapping)}

    @app.post("/api/layers")
    def create_layer(name: str = Body(..., embed=True)):
        return mutate(lambda p: p.create_layer(name))

    @app.patch("/api/layers/{key}")
    def rename_layer(key: str, new_name: str = Body(..., embed=True)):
        return mutate(lambda p: p.rename_layer(key, new_name))

    @app.delete("/api/layers/{key}")
    def delete_layer(key: str):
        return mutate(lambda p: p.delete_layer(key))

    @app.post("/api/layers/{key}/resolve")
    def resolve(key: str, slide: str = Body(...), shape: str = Body(...), action: str = Body(...)):
        return mutate(lambda p: p.resolve_stale(key, slide, shape, action))

    @app.get("/api/exports/{name}")
    def download(name: str):
        f = (root / "exports" / name).resolve()
        if f.parent != (root / "exports").resolve() or not f.is_file():
            raise HTTPException(404)
        return FileResponse(f, filename=name)

    @app.post("/api/open")
    def open_file(name: str = Body(..., embed=True)):
        """書き出したファイルを既定のアプリ(PowerPoint)で開く。macOS のみ。"""
        f = (root / "exports" / name).resolve()
        if f.parent != (root / "exports").resolve() or not f.is_file():
            raise HTTPException(404)
        if sys.platform != "darwin":
            raise HTTPException(501, "macOS以外では未対応です")
        subprocess.run(["open", str(f)], check=False)
        return {"ok": True}

    @app.post("/api/slides/{sid}/duplicate")
    def duplicate(sid: str, branch: str | None = Body(None), after: str | None = Body(None)):
        return mutate(lambda p: p.duplicate_slide(sid, branch, after))

    @app.get("/api/layouts")
    def get_layouts():
        return Project(root).layouts()

    @app.post("/api/slides")
    def add_blank(layout: str | None = Body(None), title: str = Body(""), branch: str | None = Body(None),
                  after: str | None = Body(None)):
        return mutate(lambda p: p.add_blank_slide(layout, title, branch, after))

    @app.put("/api/slides/{sid}/description")
    def set_description(sid: str, text: str = Body(..., embed=True)):
        return mutate(lambda p: p.set_description(sid, text))

    @app.get("/api/previews")
    def get_previews(layer: str | None = None):
        """スライドID -> 画像のキー。足りない画像は裏で作り始める。"""
        lid = None
        if layer:
            try:
                lid = Project(root).layer(layer)["id"]
            except ProjectError as e:
                raise HTTPException(400, str(e))
        previews.ensure(lid)
        return previews.status(lid)

    @app.get("/api/previews/img/{key}.png")
    def preview_image(key: str):
        f = previews.image(key)
        if f is None:
            raise HTTPException(404)
        # 内容ハッシュが名前なので、ずっとキャッシュしてよい
        return FileResponse(f, media_type="image/png", headers={"Cache-Control": "public, max-age=31536000, immutable"})

    @app.get("/api/scripts")
    def get_scripts(branch: str | None = None, layer: str | None = None):
        try:
            return Project(root).script_rows(branch or None, layer or None)
        except ProjectError as e:
            raise HTTPException(400, str(e))

    @app.put("/api/scripts")
    def put_script(slide: str = Body(...), text: str = Body(""), branch: str | None = Body(None),
                   layer: str | None = Body(None)):
        return mutate(lambda p: p.set_script(slide, text, branch, layer))

    @app.post("/api/scripts/import-notes")
    def import_notes(overwrite: bool = Body(False, embed=True)):
        return mutate(lambda p: {"imported": p.import_notes(overwrite)})

    @app.post("/api/export/scripts-pdf")
    def export_scripts_pdf(branch: str | None = Body(None), layer: str | None = Body(None)):
        from .pdf import script_pdf

        with lock:
            p = Project(root)
            try:
                label = (branch or "base") + ("-" + p.layer(layer)["name"] if layer else "")
                safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in "%s-%s-原稿" % (p.manifest["name"], label))
                out = script_pdf(p, branch, layer, root / "exports" / (safe + ".pdf"))
            except ProjectError as e:
                raise HTTPException(400, str(e))
            return {"file": out.name, "path": str(out), "slides": len(p.script_rows(branch, layer))}

    @app.get("/api/history")
    def history():
        from .history import History

        h = History(root)
        return {"revisions": h.log()[::-1], "dirty": h.is_dirty(), "size": h.size()}

    @app.post("/api/history/commit")
    def history_commit(message: str = Body("", embed=True)):
        with lock:
            return Project(root).commit(message)

    @app.get("/api/history/diff")
    def history_diff(a: str, b: str = "current"):
        from .history import History, HistoryError, diff

        h = History(root)
        try:
            return diff(h.resolve(a), h.resolve(b))
        except HistoryError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/history/restore")
    def history_restore(rev: str = Body(..., embed=True)):
        with lock:
            try:
                r = Project(root).restore(rev)
            except ProjectError as e:
                raise HTTPException(400, str(e))
            out = Project(root).to_dict()
            out["result"] = r
            return out

    @app.get("/api/edit")
    def edit_status():
        st = session.public()
        st["project_updated"] = Project(root).manifest.get("updated")
        return st

    @app.post("/api/edit/start")
    def edit_start(layer: str | None = Body(None), branch: str | None = Body(None)):
        with lock:
            try:
                return session.start(layer=layer, branch=branch)
            except ProjectError as e:
                raise HTTPException(400, str(e))

    @app.post("/api/edit/stop")
    def edit_stop():
        with lock:
            session.check(now=time.time() + 60)  # 終了直前の保存を取りこぼさない
            session.stop()
        return Project(root).to_dict()

    @app.post("/api/edit/confirm-delete")
    def edit_confirm_delete():
        with lock:
            try:
                session.confirm_delete()
            except ProjectError as e:
                raise HTTPException(400, str(e))
        return session.public()

    @app.post("/api/sync")
    async def sync(file: UploadFile = File(...), allow_delete: bool = Form(False)):
        if Project(root).editing:
            raise HTTPException(400, "PowerPointで編集中です。編集を終了してから読み戻してください。")
        data = await file.read()
        with tempfile.NamedTemporaryFile(suffix=".pptx", delete=False) as tmp:
            tmp.write(data)
        try:
            return mutate(lambda p: p.sync_base(tmp.name, allow_delete))
        finally:
            Path(tmp.name).unlink(missing_ok=True)

    @app.middleware("http")
    async def no_stale_gui(request, call_next):
        """GUI(index.html)は毎回確認させる。Macアプリの WebKit がキャッシュした古い画面を出し続けないように。
        assets/ はファイル名にハッシュが入るのでずっと使ってよい。"""
        resp = await call_next(request)
        path = request.url.path
        if path.startswith("/assets/"):
            resp.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
        elif not path.startswith("/api/previews/img/"):
            resp.headers.setdefault("Cache-Control", "no-cache")
        return resp

    if WEB_DIST.exists():
        app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="web")
    return app


def free_port(host: str, start: int, tries: int = 50) -> int:
    """start から順に、使われていないポートを探す(別のプロジェクトを同時に開けるように)。"""
    import socket

    for port in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, port))
                return port
            except OSError:
                continue
    raise OSError("空いているポートが見つかりません(%d〜%d)" % (start, start + tries - 1))


def serve(project_root: str, host: str = "127.0.0.1", port: int = 8765, open_browser: bool = False,
          find_port: bool = False) -> None:
    import uvicorn

    if not WEB_DIST.exists():
        print("注意: web/dist がありません。`cd web && pnpm install && pnpm build` でGUIをビルドしてください(APIのみ起動します)。")
    if find_port:
        port = free_port(host, port)
    url = "http://%s:%d" % (host, port)
    print("pbranch GUI: %s  (%s)" % (url, Path(project_root).resolve()), flush=True)
    print("終了するには Ctrl-C", flush=True)
    if open_browser:
        import webbrowser

        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    uvicorn.run(create_app(project_root), host=host, port=port, log_level="warning")
