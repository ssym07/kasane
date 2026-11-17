"""pbranch コマンド。

  pbranch init <project> <deck.pptx> [--name NAME]
  pbranch status <project>
  pbranch layout <project>                              # ノードの自動配置
  pbranch branch list|create|delete|rename|show|set|connect ...
  pbranch node add <project> <slide-id> / node rm <project> <node-id>
  pbranch export <project> [<branch>] [-o out.pptx]     # branch 省略時はBase全体
  pbranch sync <project> <edited-base.pptx> [--allow-delete]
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


def cmd_status(p: Project) -> None:
    print("%s  (%s)" % (p.manifest["name"], p.root))
    print("スライド %d枚 / ノード %d / Branch %d" % (len(p.slides), len(p.nodes), len(p.branches)))
    for b in p.branches:
        print("  %-12s %2d枚" % (b["name"], len(b["nodes"])))
    for i in p.issues():
        print("  [%s] %s" % (i["level"], i["message"]))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pbranch")
    sub = ap.add_subparsers(dest="cmd", required=True)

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

    a = sub.add_parser("node")
    nsub = a.add_subparsers(dest="ncmd", required=True)
    x = nsub.add_parser("add"); x.add_argument("project"); x.add_argument("slide")
    x = nsub.add_parser("rm"); x.add_argument("project"); x.add_argument("node")

    a = sub.add_parser("export", help="Branch(省略時はBase全体)をPPTXに書き出す")
    a.add_argument("project")
    a.add_argument("branch", nargs="?")
    a.add_argument("-o", "--out")

    a = sub.add_parser("sync", help="PowerPointで編集したBase全体を読み戻す")
    a.add_argument("project")
    a.add_argument("deck")
    a.add_argument("--allow-delete", action="store_true")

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
                p.save()
                cmd_status(p)
        elif args.cmd == "node":
            if args.ncmd == "add":
                print(p.add_node(args.slide)["id"])
            else:
                p.remove_node(args.node)
            p.save()
        elif args.cmd == "export":
            out, mapping = export_branch(p, args.branch, args.out)
            print("書き出し: %s (%d枚)" % (out, len(mapping)))
        elif args.cmd == "sync":
            report = p.sync_base(args.deck, args.allow_delete)
            print(json.dumps(report, ensure_ascii=False, indent=1))
            cmd_status(p)
    except ProjectError as e:
        print("エラー: %s" % e, file=sys.stderr)
        return 1
    return 0
