"""pbranch コマンド。

  pbranch open <deck.pptx | project.pbranch>             # これだけで開始: 無ければ作り、GUIを開く
  pbranch init <project> <deck.pptx> [--name NAME]
  pbranch status <project>
  pbranch layout <project>                              # ノードの自動配置
  pbranch branch list|create|delete|rename|show|set|connect ...
  pbranch node add <project> <slide-id> / node rm <project> <node-id>
  pbranch export <project> [<branch>] [-o out.pptx]     # branch 省略時はBase全体
  pbranch sync <project> <edited-base.pptx> [--allow-delete]
  pbranch edit <project>                                # PowerPointで編集し、保存のたびに自動で読み戻す
  pbranch dup <project> <slide-id> [--branch B] [--after NODE]
  pbranch new <project> [--layout 名前] [--title T] [--branch B] [--after NODE]   # 空のスライド
  pbranch edit <project> --branch dev [--layer English]    # Branchの経路だけをPowerPointで編集
  pbranch layer list|create|rename|delete|sync|resolve ...  # 図形単位レイヤー
  pbranch export <project> [<branch>] --layer English      # Branch × Layer
  pbranch edit <project> --layer English                   # レイヤーをPowerPointで編集
  pbranch commit <project> -m "メッセージ" / log / diff <project> r3 [r5] / restore <project> r3   # 履歴
  pbranch scripts <project> [branch] [--layer L] / script <project> <slide> "原稿" [--branch B] [--layer L]
  pbranch script-pdf <project> [branch] [--layer L] / import-notes <project>                # 原稿
  pbranch serve <project> [--port 8765]
"""
from __future__ import annotations

import argparse
import json
import sys

from .export import export_branch
from .project import Project, ProjectError


def _label(p: Project, nid: str) -> str:
    n = p.node(nid)
    s = p.slide(n["slide"])
    return "%s [%s] %s" % (nid, n["slide"], s["title"] if s else "(削除済み)")


def print_diff(d: dict) -> None:
    if d["empty"]:
        print("違いはありません")
        return
    s = d["slides"]
    for k, name in (("added", "追加"), ("removed", "削除"), ("changed", "内容の変更")):
        for x in s[k]:
            print("スライド%s: %s" % (name, x))
    for x in d["descriptions"]:
        print("説明: %s 「%s」→「%s」" % (x["slide"], x["before"], x["after"]))
    b = d["branches"]
    for x in b["added"]:
        print("Branch追加: %s (%d枚)" % (x["name"], x["count"]))
    for x in b["removed"]:
        print("Branch削除: %s (%d枚)" % (x["name"], x["count"]))
    for x in b["changed"]:
        print("Branch変更: %s %d枚 → %d枚" % (x["name"], len(x["before"]), len(x["after"])))
        for y in x["added"]:
            print("   + %s" % y)
        for y in x["removed"]:
            print("   - %s" % y)
    l = d["layers"]
    for x in l["added"]:
        print("レイヤー追加: %s" % x)
    for x in l["removed"]:
        print("レイヤー削除: %s" % x)
    for x in l["changed"]:
        print("レイヤー変更: %s%s %s" % (x["name"], "（旧名 %s）" % x["renamed_from"] if x["renamed_from"] else "", ", ".join(x["slides"])))
    if d["moved_nodes"]:
        print("配置の変更: %d枚" % d["moved_nodes"])


def cmd_open(path: str, port: int, browser: bool) -> int:
    from pathlib import Path

    from .server import serve

    src = Path(path).expanduser().resolve()
    if src.is_dir():
        project = src
        Project(project)  # プロジェクトでなければ ProjectError
    elif src.suffix.lower() == ".pptx" and src.is_file():
        project = src.with_suffix(".pbranch")
        if (project / "manifest.json").exists():
            print("既存のプロジェクトを開きます: %s" % project)
        else:
            print("新しいプロジェクトを作ります: %s" % project)
            cmd_status(Project.create(project, src))
    else:
        raise ProjectError("PPTXファイルか .pbranch フォルダを指定してください: %s" % src)
    serve(str(project), port=port, open_browser=browser, find_port=True)
    return 0


def cmd_status(p: Project) -> None:
    print("%s  (%s)" % (p.manifest["name"], p.root))
    print("スライド %d枚 / ノード %d / Branch %d" % (len(p.slides), len(p.nodes), len(p.branches)))
    for b in p.branches:
        print("  %-12s %2d枚" % (b["name"], len(b["nodes"])))
    for i in p.issues():
        print("  [%s] %s" % (i["level"], i["message"]))


def cmd_edit(p: Project, layer: str | None = None, branch: str | None = None) -> int:
    import time

    from .edit import EditSession

    s = EditSession(p.root)
    st = s.start(layer=layer, branch=branch)
    print("PowerPointで編集中: %s\n保存するたびに読み戻します。終了は Ctrl-C。" % st["file"])
    try:
        while True:
            time.sleep(1.0)
            if s.check():
                r = s.load()["last_report"]
                if layer:
                    print("[%s] 読み戻し: 差分スライド %d / 置換 %d / 追加 %d / 削除 %d" % (
                        s.load()["last_sync"], r["changed_slides"], r["replaced"], r["added"], r["removed"]))
                    for w in r["warnings"]:
                        print("  注意:", w)
                elif branch:
                    print("[%s] 読み戻し: 新しいスライド %d / 経路から外したノード %d" % (
                        s.load()["last_sync"], len(r["new_slides"]), len(r["removed_from_branch"])))
                else:
                    print("[%s] 読み戻し: 新規 %d / 複製 %d / 新規図形 %d" % (
                        s.load()["last_sync"], len(r["new_slides"]), len(r["duplicated_slides"]), r["new_shapes"]))
            st = s.load()
            if st and st["needs_confirm"]:
                ans = input("%s\n削除を含めて読み戻しますか? [y/N] " % st["error"])
                if ans.strip().lower() == "y":
                    s.confirm_delete()
                else:
                    st["needs_confirm"] = False
                    s._save(st)
            elif st and st["error"]:
                print("エラー:", st["error"])
                st["error"] = None
                s._save(st)
    except KeyboardInterrupt:
        s.check(now=time.time() + 60)
        s.stop()
        print("\n編集を終了しました")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pbranch")
    sub = ap.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("open", help="PPTXかプロジェクトを開く(無ければ作る)。GUIを起動してブラウザで開く")
    a.add_argument("path", help="発表.pptx(隣に 発表.pbranch を作る/開く) か 発表.pbranch")
    a.add_argument("--port", type=int, default=8765, help="使うポート(使われていれば次の空き番号)")
    a.add_argument("--no-browser", action="store_true", help="ブラウザを開かない")

    a = sub.add_parser("init", help="PPTXからプロジェクトを作る")
    a.add_argument("project")
    a.add_argument("deck")
    a.add_argument("--name")

    a = sub.add_parser("status")
    a.add_argument("project")

    a = sub.add_parser("layout", help="ノードを経路に沿って自動配置する")
    a.add_argument("project")

    a = sub.add_parser("slides", help="スライド一覧")
    a.add_argument("project")

    a = sub.add_parser("describe", help="スライドに説明(簡単な内容のメモ)を付ける。空文字で削除")
    a.add_argument("project")
    a.add_argument("slide")
    a.add_argument("text")

    a = sub.add_parser("branch")
    bsub = a.add_subparsers(dest="bcmd", required=True)
    x = bsub.add_parser("list"); x.add_argument("project")
    x = bsub.add_parser("show"); x.add_argument("project"); x.add_argument("name")
    x = bsub.add_parser("create"); x.add_argument("project"); x.add_argument("name")
    x.add_argument("--from", dest="base"); x.add_argument("--until", help="このノードまでを引き継ぐ")
    x = bsub.add_parser("delete"); x.add_argument("project"); x.add_argument("name")
    x = bsub.add_parser("rename"); x.add_argument("project"); x.add_argument("name"); x.add_argument("new")
    x = bsub.add_parser("set", help="経路をノードIDの列で置き換える"); x.add_argument("project"); x.add_argument("name")
    x.add_argument("nodes", nargs="*")
    x = bsub.add_parser("connect", help="src の次に dst を通る"); x.add_argument("project"); x.add_argument("name")
    x.add_argument("src"); x.add_argument("dst")
    x = bsub.add_parser("merge", help="最後のスライドから dst に合流し、他のBranchの続きを引き継ぐ")
    x.add_argument("project"); x.add_argument("name"); x.add_argument("dst")
    x.add_argument("--follow", help="続きを引き継ぐBranch(合流先を通るBranchが複数あるとき)")

    a = sub.add_parser("node")
    nsub = a.add_subparsers(dest="ncmd", required=True)
    x = nsub.add_parser("add"); x.add_argument("project"); x.add_argument("slide")
    x = nsub.add_parser("rm"); x.add_argument("project"); x.add_argument("node")

    a = sub.add_parser("export", help="Branch(省略時はBase全体)をPPTXに書き出す")
    a.add_argument("project")
    a.add_argument("branch", nargs="?")
    a.add_argument("-o", "--out")
    a.add_argument("--layer", help="このレイヤーを重ねて書き出す")

    a = sub.add_parser("layer", help="図形単位レイヤー")
    lsub = a.add_subparsers(dest="lcmd", required=True)
    x = lsub.add_parser("list"); x.add_argument("project")
    x = lsub.add_parser("create"); x.add_argument("project"); x.add_argument("name")
    x = lsub.add_parser("rename"); x.add_argument("project"); x.add_argument("name"); x.add_argument("new")
    x = lsub.add_parser("delete"); x.add_argument("project"); x.add_argument("name")
    x = lsub.add_parser("sync", help="PowerPointで編集したレイヤー(全スライド)を読み戻す")
    x.add_argument("project"); x.add_argument("name"); x.add_argument("deck")
    x = lsub.add_parser("resolve", help="見直し対象の図形を accept(確認済み) / revert(Baseに戻す)")
    x.add_argument("project"); x.add_argument("name"); x.add_argument("slide"); x.add_argument("shape")
    x.add_argument("action", choices=["accept", "revert"])

    a = sub.add_parser("sync", help="PowerPointで編集したBase全体を読み戻す")
    a.add_argument("project")
    a.add_argument("deck")
    a.add_argument("--allow-delete", action="store_true")

    a = sub.add_parser("edit", help="Baseを PowerPoint で開き、保存のたびに自動で読み戻す(Ctrl-Cで終了)")
    a.add_argument("project")
    a.add_argument("--layer", help="Baseではなくこのレイヤーを編集する")
    a.add_argument("--branch", help="このBranchの経路のスライドだけを開く(追加・並べ替え・削除は経路に反映)")

    a = sub.add_parser("new", help="空のスライドを追加し、新しいノードを作る")
    a.add_argument("project")
    a.add_argument("--layout", help="レイアウト名(省略時は「タイトルのみ」)")
    a.add_argument("--title", default="")
    a.add_argument("--branch", help="この経路に入れる")
    a.add_argument("--after", help="このノードの直後に入れる(省略時は末尾)")

    a = sub.add_parser("dup", help="スライドを複製し、新しいノードを作る")
    a.add_argument("project")
    a.add_argument("slide")
    a.add_argument("--branch", help="この経路に入れる")
    a.add_argument("--after", help="このノードの直後に入れる(省略時は末尾)")

    a = sub.add_parser("scripts", help="原稿の一覧(Branchの経路順)")
    a.add_argument("project")
    a.add_argument("branch", nargs="?")
    a.add_argument("--layer")

    a = sub.add_parser("script", help="原稿を書く(空文字で削除)")
    a.add_argument("project")
    a.add_argument("slide")
    a.add_argument("text")
    a.add_argument("--branch", help="このBranchだけの原稿にする")
    a.add_argument("--layer", help="このレイヤーの原稿にする")

    a = sub.add_parser("import-notes", help="Base資料のノートを共通の原稿として取り込む")
    a.add_argument("project")
    a.add_argument("--overwrite", action="store_true", help="既にある共通の原稿も上書きする")

    a = sub.add_parser("script-pdf", help="原稿をスライドごとに1ページのPDFにする")
    a.add_argument("project")
    a.add_argument("branch", nargs="?")
    a.add_argument("--layer")
    a.add_argument("-o", "--out")

    a = sub.add_parser("commit", help="今の状態を版として記録する")
    a.add_argument("project")
    a.add_argument("-m", "--message", default="")

    a = sub.add_parser("log", help="記録した版の一覧")
    a.add_argument("project")

    a = sub.add_parser("diff", help="版どうし(省略時は今の状態)の違い")
    a.add_argument("project")
    a.add_argument("a", help="比較元の版(例: r3)")
    a.add_argument("b", nargs="?", default="current", help="比較先の版(省略時は今の状態)")

    a = sub.add_parser("restore", help="過去の版に戻す(戻したことも新しい版として記録)")
    a.add_argument("project")
    a.add_argument("rev")

    a = sub.add_parser("serve", help="GUIを起動する")
    a.add_argument("project")
    a.add_argument("--host", default="127.0.0.1")
    a.add_argument("--port", type=int, default=8765)

    args = ap.parse_args(argv)
    try:
        if args.cmd == "init":
            p = Project.create(args.project, args.deck, args.name)
            cmd_status(p)
            return 0
        if args.cmd == "open":
            return cmd_open(args.path, args.port, not args.no_browser)
        if args.cmd == "serve":
            from .server import serve

            serve(args.project, args.host, args.port)
            return 0
        p = Project(args.project)
        if args.cmd == "status":
            cmd_status(p)
        elif args.cmd == "layout":
            p.auto_layout()
            p.save()
        elif args.cmd == "slides":
            for i, s in enumerate(p.slides, 1):
                print("%2d %s sldId=%s 図形%d  %s" % (i, s["id"], s["sldId"], len(s["shapes"]), s["title"]))
                if p.descriptions.get(s["id"]):
                    print("      説明: %s" % p.descriptions[s["id"]])
        elif args.cmd == "describe":
            p.set_description(args.slide, args.text)
            p.save()
        elif args.cmd == "branch":
            if args.bcmd == "list":
                for b in p.branches:
                    print(b["name"], len(b["nodes"]))
            elif args.bcmd == "show":
                for i, nid in enumerate(p.branch(args.name)["nodes"], 1):
                    print("%2d %s" % (i, _label(p, nid)))
            else:
                if args.bcmd == "create":
                    p.create_branch(args.name, args.base, args.until)
                elif args.bcmd == "delete":
                    p.delete_branch(args.name)
                elif args.bcmd == "rename":
                    p.rename_branch(args.name, args.new)
                elif args.bcmd == "set":
                    p.set_branch_nodes(args.name, args.nodes)
                elif args.bcmd == "connect":
                    p.connect(args.name, args.src, args.dst)
                elif args.bcmd == "merge":
                    print("引き継いだノード: %d" % len(p.merge_into(args.name, args.dst, args.follow)))
                p.save()
                cmd_status(p)
        elif args.cmd == "node":
            if args.ncmd == "add":
                print(p.add_node(args.slide)["id"])
            else:
                p.remove_node(args.node)
            p.save()
        elif args.cmd == "export":
            out, mapping = export_branch(p, args.branch, args.out, layer=args.layer)
            print("書き出し: %s (%d枚)" % (out, len(mapping)))
        elif args.cmd == "scripts":
            for r in p.script_rows(args.branch, args.layer):
                mark = "（未翻訳）" if r["fallback"] else ""
                print("#%d %s [%s]%s" % (r["order"], r["title"], r["source"] or "なし", mark))
                for line in (r["text"] or "（原稿なし）").split("\n"):
                    print("    " + line)
        elif args.cmd == "script":
            p.set_script(args.slide, args.text, args.branch, args.layer)
        elif args.cmd == "import-notes":
            print("取り込んだスライド: %d" % p.import_notes(args.overwrite))
        elif args.cmd == "script-pdf":
            from .pdf import script_pdf

            label = (args.branch or "base") + ("-" + p.layer(args.layer)["name"] if args.layer else "")
            out = args.out or p.root / "exports" / ("%s-%s-原稿.pdf" % (p.manifest["name"], label))
            print("書き出し: %s" % script_pdf(p, args.branch, args.layer, out))
        elif args.cmd == "commit":
            r = p.commit(args.message)
            print("記録: %s %s" % (r["id"], r["message"]))
        elif args.cmd == "log":
            from .history import History

            h = History(p.root)
            for r in h.log()[::-1]:
                st = r["stats"]
                print("%-4s %s  %s  (スライド%d / Branch%d / レイヤー%d)" % (
                    r["id"], r["created"][:16].replace("T", " "), r["message"], st["slides"], st["branches"], st["layers"]))
            print("未記録の変更: %s / 履歴の容量: %.1fMB" % ("あり" if h.is_dirty() else "なし", h.size() / 1e6))
        elif args.cmd == "diff":
            from .history import History, HistoryError, diff

            h = History(p.root)
            try:
                d = diff(h.resolve(args.a), h.resolve(args.b))
            except HistoryError as e:
                raise ProjectError(str(e))
            print_diff(d)
        elif args.cmd == "restore":
            r = p.restore(args.rev)
            print("記録: %s %s" % (r["id"], r["message"]))
        elif args.cmd == "dup":
            r = p.duplicate_slide(args.slide, args.branch, args.after)
            print("複製: スライド %s / ノード %s" % (r["slide"], r["node"]))
        elif args.cmd == "edit":
            return cmd_edit(p, args.layer, args.branch)
        elif args.cmd == "new":
            r = p.add_blank_slide(args.layout, args.title, args.branch, args.after)
            print("追加: スライド %s / ノード %s" % (r["slide"], r["node"]))
        elif args.cmd == "layer":
            if args.lcmd == "list":
                for l in p.layer_summaries():
                    c = l["counts"]
                    print("%-12s %s  差分スライド%d 置換%d 追加%d 削除%d 要見直し%d" % (
                        l["name"], l["id"], len(l["changed_slides"]), c["replaced"], c["added"], c["removed"], len(l["stale"])))
                    for x in l["stale"]:
                        print("   [見直し] %s %s %s: %s" % (x["slide"], x["shape"], x["shape_name"], x["reason"]))
            elif args.lcmd == "create":
                print(p.create_layer(args.name)["id"])
            elif args.lcmd == "rename":
                p.rename_layer(args.name, args.new)
            elif args.lcmd == "delete":
                p.delete_layer(args.name)
            elif args.lcmd == "sync":
                if p.editing:
                    raise ProjectError("PowerPointで編集中です。編集を終了してから読み戻してください。")
                r = p.sync_layer(args.name, args.deck)
                r.pop("assigned_shapes", None)
                print(json.dumps(r, ensure_ascii=False, indent=1))
            elif args.lcmd == "resolve":
                p.resolve_stale(args.name, args.slide, args.shape, args.action)
        elif args.cmd == "sync":
            if p.editing:
                raise ProjectError("PowerPointで編集中です(pbranch edit / GUI)。編集を終了してから読み戻してください。")
            report = p.sync_base(args.deck, args.allow_delete)
            print(json.dumps(report, ensure_ascii=False, indent=1))
            cmd_status(p)
    except ProjectError as e:
        print("エラー: %s" % e, file=sys.stderr)
        return 1
    return 0
