"""GUI用のローカルHTTPサーバ。web/dist の静的ファイルとJSON APIを提供する。

リクエストごとにディスクからプロジェクトを読み直すので、CLIと併用しても状態がずれない。
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from fastapi import Body, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .export import export_branch
from .project import Project, ProjectError

WEB_DIST = Path(__file__).resolve().parents[2] / "web" / "dist"


def create_app(project_root: str | Path) -> FastAPI:
    root = Path(project_root)
    Project(root)  # 存在確認
    app = FastAPI(title="pbranch")
    lock = threading.Lock()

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
        return mutate(lambda p: p.move_nodes(positions))

    @app.post("/api/layout")
    def layout():
        return mutate(lambda p: p.auto_layout())

    @app.delete("/api/nodes/{nid}")
    def remove_node(nid: str):
        return mutate(lambda p: p.remove_node(nid))

    @app.post("/api/branches")
    def create_branch(name: str = Body(...), base: str | None = Body(None), until: str | None = Body(None)):
        return mutate(lambda p: p.create_branch(name, base, until) and None)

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

    @app.post("/api/branches/{name}/connect")
    def connect(name: str, source: str = Body(...), target: str = Body(...)):
        return mutate(lambda p: p.connect(name, source, target))

    @app.post("/api/export")
    def export(branch: str | None = Body(None, embed=True)):
        with lock:
            p = Project(root)
            try:
                out, mapping = export_branch(p, branch)
            except ProjectError as e:
                raise HTTPException(400, str(e))
            return {"file": out.name, "path": str(out), "slides": len(mapping)}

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

    @app.post("/api/sync")
    async def sync(file: UploadFile = File(...), allow_delete: bool = Form(False)):
        data = await file.read()
        with tempfile.NamedTemporaryFile(suffix=".pptx", delete=False) as tmp:
            tmp.write(data)
        try:
            return mutate(lambda p: p.sync_base(tmp.name, allow_delete))
        finally:
            Path(tmp.name).unlink(missing_ok=True)

    if WEB_DIST.exists():
        app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="web")
    return app


def serve(project_root: str, host: str = "127.0.0.1", port: int = 8765) -> None:
    import uvicorn

    if not WEB_DIST.exists():
        print("注意: web/dist がありません。`cd web && pnpm install && pnpm build` でGUIをビルドしてください(APIのみ起動します)。")
    print("pbranch GUI: http://%s:%d" % (host, port))
    uvicorn.run(create_app(project_root), host=host, port=port, log_level="warning")
