import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Background,
  Controls,
  MarkerType,
  MiniMap,
  ReactFlow,
  useNodesState,
  useReactFlow,
  type Connection,
  type OnNodeDrag,
} from "@xyflow/react";
import { api, ApiError, type Project } from "./api";
import { RunNode, SlideNode, type RunFlowNode, type SlideFlowNode, type Step } from "./SlideNode";
import { BranchEdge, type BranchFlowEdge } from "./BranchEdge";
import { collapseView, findRuns } from "./collapse";

const nodeTypes = { slide: SlideNode, run: RunNode };
const edgeTypes = { branch: BranchEdge };

type Exported = { file: string; slides: number; label: string };
type AppNode = SlideFlowNode | RunFlowNode;

/** 起動時・自動配置後の表示倍率。これより縮めないと全体が入らないときは、選択中のBranchの先頭から表示する */
const HOME_ZOOM = 0.85;
const CARD_W = 214;
const CARD_H = 84;
/** 表示範囲としてスライドの外側に取る余白(キャンバス座標) */
const EXTENT_PAD = 320;

export default function App() {
  const [project, setProject] = useState<Project | null>(null);
  const [active, setActive] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [exported, setExported] = useState<Exported | null>(null);
  const [busy, setBusy] = useState(false);
  const [nodes, setNodes, onNodesChange] = useNodesState<AppNode>([]);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const fileInput = useRef<HTMLInputElement>(null);
  const canvasRef = useRef<HTMLDivElement>(null);
  const homed = useRef(false);
  const [canvasSize, setCanvasSize] = useState({ w: 0, h: 0 });
  const { screenToFlowPosition, fitView, setViewport, setCenter, getZoom } = useReactFlow();

  const run = useCallback(async (fn: () => Promise<Project | void>) => {
    setBusy(true);
    setError(null);
    try {
      const p = await fn();
      if (p) setProject(p);
      return true;
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
      return false;
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => {
    run(() => api.project());
  }, [run]);

  // 選択中のBranchが消えたら先頭へ
  useEffect(() => {
    if (!project) return;
    if (!active || !project.branches.some((b) => b.name === active)) setActive(project.branches[0]?.name ?? null);
  }, [project, active]);

  const slideIndex = useMemo(() => new Map(project?.slides.map((s, i) => [s.id, { ...s, order: i + 1 }])), [project]);
  const nodeById = useMemo(() => new Map(project?.nodes.map((n) => [n.id, n])), [project]);
  const activeBranch = project?.branches.find((b) => b.name === active) ?? null;

  // 一本道の区間(展開したもの以外)をまとめる
  const runs = useMemo(() => (project ? findRuns(project) : []), [project]);
  const collapsed = useMemo(() => runs.filter((r) => !expanded.has(r.id)), [runs, expanded]);
  const view = useMemo(() => collapseView(project?.nodes ?? [], collapsed), [project, collapsed]);
  const runOf = (nid: string) => runs.find((r) => r.nodes.includes(nid));
  const collapseRun = useCallback((id: string) => {
    setExpanded((x) => {
      const y = new Set(x);
      y.delete(id);
      return y;
    });
    setSelected(null);
  }, []);

  // プロジェクト → React Flow のノード
  useEffect(() => {
    if (!project) return;
    const steps = new Map<string, Step[]>();
    for (const b of project.branches)
      b.nodes.forEach((nid, i) => {
        const list = steps.get(nid) ?? [];
        list.push({ branch: b.name, color: b.color, index: i + 1 });
        steps.set(nid, list);
      });
    const inActive = (nid: string) => !!activeBranch?.nodes.includes(nid);
    setNodes((prev) => {
      const sel = new Set(prev.filter((n) => n.selected).map((n) => n.id));
      const out: AppNode[] = [];
      for (const n of project.nodes) {
        if (view.hidden.has(n.id)) continue;
        const s = slideIndex.get(n.slide);
        out.push({
          id: n.id,
          type: "slide",
          position: { x: n.x - (view.shift.get(n.id) ?? 0), y: n.y },
          selected: sel.has(n.id),
          data: {
            order: s ? s.order : null,
            title: s?.title ?? n.slide,
            lines: s?.lines ?? [],
            steps: steps.get(n.id) ?? [],
            inActive: inActive(n.id),
            activeColor: activeBranch?.color ?? null,
            collapse: (() => {
              const r = runs.find((x) => x.nodes[0] === n.id && expanded.has(x.id));
              return r ? { count: r.nodes.length, onCollapse: () => collapseRun(r.id) } : undefined;
            })(),
          },
        });
      }
      for (const r of collapsed) {
        const first = nodeById.get(r.nodes[0])!;
        const s0 = slideIndex.get(first.slide);
        const s1 = slideIndex.get(nodeById.get(r.nodes[r.nodes.length - 1])!.slide);
        const firstSteps = steps.get(r.nodes[0]) ?? [];
        const lastSteps = new Map((steps.get(r.nodes[r.nodes.length - 1]) ?? []).map((x) => [x.branch, x.index]));
        out.push({
          id: r.id,
          type: "run",
          position: { x: first.x - (view.shift.get(first.id) ?? 0), y: first.y },
          draggable: false,
          data: {
            fromOrder: s0?.order ?? null,
            toOrder: s1?.order ?? null,
            count: r.nodes.length,
            first: s0?.title ?? "",
            last: s1?.title ?? "",
            steps: firstSteps.map((x) => ({ ...x, index: `${x.index}–${lastSteps.get(x.branch) ?? "?"}` })),
            inActive: inActive(r.nodes[0]),
            activeColor: activeBranch?.color ?? null,
          },
        });
      }
      return out;
    });
  }, [project, slideIndex, nodeById, activeBranch, view, collapsed, runs, expanded, collapseRun, setNodes]);

  // 導出エッジを、通るBranchごとに1本ずつ描く(まとめた区間の内側は描かない)
  const edges: BranchFlowEdge[] = useMemo(() => {
    if (!project) return [];
    const color = new Map(project.branches.map((b) => [b.name, b.color]));
    const at = (nid: string) => view.hidden.get(nid) ?? nid;
    return project.edges
      .filter((e) => !(view.hidden.has(e.source) && view.hidden.get(e.source) === view.hidden.get(e.target)))
      .flatMap((e) =>
        e.branches.map((b, slot) => ({
          id: `${e.source}->${e.target}@${b}`,
          source: at(e.source),
          target: at(e.target),
          type: "branch" as const,
          zIndex: b === active ? 1 : 0,
          markerEnd: { type: MarkerType.ArrowClosed, color: color.get(b), width: 14, height: 14 },
          data: { color: color.get(b) ?? "#888", slot, slots: e.branches.length, active: b === active, branch: b },
        })),
      );
  }, [project, active, view]);

  // ------------------------------------------------------------------ 表示位置
  useEffect(() => {
    const el = canvasRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setCanvasSize({ w: el.clientWidth, h: el.clientHeight }));
    ro.observe(el);
    return () => ro.disconnect();
  }, [project === null]);

  /**
   * 動かせる範囲 = 表示中のスライドの外接矩形 + 余白。
   * ドラッグ中に範囲が揺れないよう、保存済みの座標から求める。
   * 縮小も、この範囲全体が画面に収まる倍率までに制限する。
   */
  const { extent, minZoom } = useMemo(() => {
    const heads = new Set(collapsed.map((r) => r.nodes[0]));
    const pts = (project?.nodes ?? [])
      .filter((n) => !view.hidden.has(n.id) || heads.has(n.id))
      .map((n) => ({ x: n.x - (view.shift.get(n.id) ?? 0), y: n.y }));
    if (pts.length === 0) return { extent: undefined, minZoom: 0.1 };
    const x0 = Math.min(...pts.map((p) => p.x)) - EXTENT_PAD;
    const y0 = Math.min(...pts.map((p) => p.y)) - EXTENT_PAD;
    const x1 = Math.max(...pts.map((p) => p.x)) + CARD_W + EXTENT_PAD;
    const y1 = Math.max(...pts.map((p) => p.y)) + CARD_H + EXTENT_PAD;
    const fit = canvasSize.w ? Math.min(canvasSize.w / (x1 - x0), canvasSize.h / (y1 - y0)) : 0.1;
    return {
      extent: [[x0, y0], [x1, y1]] as [[number, number], [number, number]],
      minZoom: Math.max(0.1, Math.min(HOME_ZOOM, fit)),
    };
  }, [project, view, collapsed, canvasSize]);
  /** 読める倍率で表示する。全体が入るなら全体、入らなければ選択中のBranchの先頭から */
  const home = useCallback(() => {
    const el = canvasRef.current;
    const shown = nodes;
    if (!el || shown.length === 0) return;
    const xs = shown.map((n) => n.position.x);
    const ys = shown.map((n) => n.position.y);
    const w = Math.max(...xs) - Math.min(...xs) + CARD_W;
    const h = Math.max(...ys) - Math.min(...ys) + CARD_H;
    if (w * HOME_ZOOM <= el.clientWidth - 80 && h * HOME_ZOOM <= el.clientHeight - 80) {
      fitView({ maxZoom: 1, duration: 200 });
      return;
    }
    const startId = activeBranch?.nodes[0];
    const start = shown.find((n) => n.id === (startId && (view.hidden.get(startId) ?? startId))) ?? shown[0];
    const top = Math.min(...ys);
    const centerY = h * HOME_ZOOM <= el.clientHeight - 80 ? top + h / 2 : start.position.y + CARD_H / 2;
    setViewport(
      { x: 48 - Math.min(...xs) * HOME_ZOOM, y: el.clientHeight / 2 - centerY * HOME_ZOOM, zoom: HOME_ZOOM },
      { duration: 200 },
    );
  }, [nodes, activeBranch, view, fitView, setViewport]);

  // 最初にノードが揃ったときに1回だけ
  useEffect(() => {
    if (!homed.current && nodes.length && activeBranch) {
      homed.current = true;
      requestAnimationFrame(() => home());
    }
  }, [nodes, activeBranch, home]);

  /** 経路リストから選んだノードへ移動する(まとめた区間の中ならその区間へ) */
  const focusNode = (nid: string) => {
    setSelected(nid);
    const target = nodes.find((n) => n.id === (view.hidden.get(nid) ?? nid));
    if (target) setCenter(target.position.x + CARD_W / 2, target.position.y + CARD_H / 2, { zoom: Math.max(getZoom(), HOME_ZOOM), duration: 250 });
  };

  // ------------------------------------------------------------------ 操作
  const onNodeDragStop: OnNodeDrag<AppNode> = (_e, _n, moved) => {
    const positions = Object.fromEntries(
      moved
        .filter((n) => n.type === "slide")
        .map((n) => [n.id, { x: Math.round(n.position.x + (view.shift.get(n.id) ?? 0)), y: Math.round(n.position.y) }]),
    );
    if (Object.keys(positions).length) run(() => api.moveNodes(positions));
  };

  const onConnect = (c: Connection) => {
    if (!active) return setError("先にBranchを選んでください");
    // まとめた区間につなぐときは、出る側は区間の末尾・入る側は区間の先頭
    const src = runs.find((r) => r.id === c.source);
    const dst = runs.find((r) => r.id === c.target);
    run(() => api.connect(active, src ? src.nodes[src.nodes.length - 1] : c.source, dst ? dst.nodes[0] : c.target));
  };

  const newBranch = (base?: string, until?: string) => {
    const name = window.prompt(until ? "このスライドから分岐する新しいBranchの名前" : "新しいBranchの名前", "");
    if (!name) return;
    run(async () => {
      const p = await api.createBranch(name.trim(), base, until);
      setActive(name.trim());
      return p;
    });
  };

  const renameBranch = () => {
    if (!active) return;
    const name = window.prompt("新しい名前", active);
    if (!name || name === active) return;
    run(async () => {
      const p = await api.updateBranch(active, { new_name: name.trim() });
      setActive(name.trim());
      return p;
    });
  };

  const deleteBranch = () => {
    if (active && window.confirm(`Branch「${active}」を削除しますか？（ノードとスライドは残ります）`))
      run(() => api.deleteBranch(active));
  };

  const setPath = (nodes: string[]) => active && run(() => api.updateBranch(active, { nodes }));

  const move = (i: number, d: number) => {
    if (!activeBranch) return;
    const list = [...activeBranch.nodes];
    const j = i + d;
    if (j < 0 || j >= list.length) return;
    [list[i], list[j]] = [list[j], list[i]];
    setPath(list);
  };

  const addSlide = (slideId: string) => {
    const center = screenToFlowPosition({ x: window.innerWidth / 2 - 160, y: window.innerHeight / 2 });
    run(() => api.addNode(slideId, Math.round(center.x), Math.round(center.y), active ?? undefined));
  };

  const removeNode = (id: string) => {
    if (window.confirm("このノードを削除しますか？（全Branchの経路から外れます。スライド自体は残ります）")) {
      setSelected(null);
      run(() => api.removeNode(id));
    }
  };

  const doExport = async (branch: string | null) => {
    setBusy(true);
    setError(null);
    try {
      const r = await api.export(branch);
      setExported({ file: r.file, slides: r.slides, label: branch ?? "Base全体" });
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const onSyncFile = async (file: File) => {
    let ok = await run(async () => {
      const p = await api.sync(file, false);
      setNotice(syncSummary(p.result));
      return p;
    });
    if (!ok && window.confirm("Baseからスライドが消える読み戻しです。削除が意図どおりなら続行しますか？\n（消えたスライドを参照するノードは警告付きで残ります）")) {
      ok = await run(async () => {
        const p = await api.sync(file, true);
        setNotice(syncSummary(p.result));
        return p;
      });
    }
  };

  if (!project) return <div className="loading">{error ?? "読み込み中…"}</div>;

  const sel = selected ? nodeById.get(selected) : undefined;
  const selSlide = sel ? slideIndex.get(sel.slide) : undefined;
  const selInActive = !!(sel && activeBranch?.nodes.includes(sel.id));

  return (
    <div className="app">
      <header>
        <div className="title">
          <strong>{project.manifest.name}</strong>
          <span className="muted">
            スライド {project.slides.length}枚 · ノード {project.nodes.length} · Branch {project.branches.length}
          </span>
        </div>
        <div className="actions">
          <button
            disabled={busy}
            onClick={async () => {
              if (await run(() => api.layout())) homed.current = false;
            }}
          >
            自動配置
          </button>
          <button className="primary" disabled={!activeBranch || busy} onClick={() => doExport(active)}>
            「{active ?? "-"}」をPPTXに書き出し
          </button>
          <button disabled={busy} onClick={() => doExport(null)} title="全スライドを含むBase資料。PowerPointで編集して読み戻す用">
            Baseを書き出し
          </button>
          <button disabled={busy} onClick={() => fileInput.current?.click()} title="PowerPointで編集したBase全体を取り込む">
            Baseを読み戻し…
          </button>
          <input
            ref={fileInput}
            type="file"
            accept=".pptx"
            hidden
            onChange={(e) => {
              const f = e.target.files?.[0];
              e.target.value = "";
              if (f) onSyncFile(f);
            }}
          />
        </div>
      </header>

      {(error || notice || exported) && (
        <div className="messages">
          {error && (
            <div className="msg error">
              {error} <button onClick={() => setError(null)}>×</button>
            </div>
          )}
          {notice && (
            <div className="msg info">
              {notice} <button onClick={() => setNotice(null)}>×</button>
            </div>
          )}
          {exported && (
            <div className="msg ok">
              {exported.label} を書き出しました（{exported.slides}枚）: <code>{exported.file}</code>
              <button onClick={() => api.open(exported.file).catch((e) => setError(String(e)))}>PowerPointで開く</button>
              <a href={api.downloadUrl(exported.file)} download>
                ダウンロード
              </a>
              <button onClick={() => setExported(null)}>×</button>
            </div>
          )}
        </div>
      )}

      <main>
        <div className="canvas" ref={canvasRef}>
          <ReactFlow
            nodes={nodes}
            edges={edges}
            nodeTypes={nodeTypes}
            edgeTypes={edgeTypes}
            onNodesChange={onNodesChange}
            onNodeDragStop={onNodeDragStop}
            onConnect={onConnect}
            onNodeClick={(_e, n) => {
              if (n.type === "run") {
                setExpanded((x) => new Set(x).add(n.id));
                setSelected(null);
              } else setSelected(n.id);
            }}
            onPaneClick={() => setSelected(null)}
            deleteKeyCode={null}
            minZoom={minZoom}
            translateExtent={extent}
          >
            <Background gap={24} />
            <Controls />
            <MiniMap pannable zoomable />
          </ReactFlow>
          <div className="hint">ノード右端の点から別のノードへドラッグ → 選択中のBranchでその順に通る</div>
        </div>

        <aside>
          <section>
            <h2>Branch</h2>
            <ul className="branches">
              {project.branches.map((b) => (
                <li key={b.name} className={b.name === active ? "active" : ""} onClick={() => setActive(b.name)}>
                  <span className="dot" style={{ background: b.color }} />
                  <span className="name">{b.name}</span>
                  <span className="muted">{b.nodes.length}枚</span>
                </li>
              ))}
            </ul>
            <div className="row">
              <button onClick={() => newBranch()}>＋ 新規</button>
              <button disabled={!active} onClick={() => newBranch(active!)}>複製</button>
              <button disabled={!active} onClick={renameBranch}>名前変更</button>
              <button disabled={!active} className="danger" onClick={deleteBranch}>削除</button>
            </div>
          </section>

          {sel && (
            <section className="selected">
              <h2>選択中のノード</h2>
              <div className="sel-title">
                {selSlide ? `#${selSlide.order} ${selSlide.title || "（無題）"}` : "削除済みスライド"}
              </div>
              <div className="row">
                {activeBranch && !selInActive && (
                  <button onClick={() => setPath([...activeBranch.nodes, sel.id])}>「{active}」の末尾に追加</button>
                )}
                {activeBranch && selInActive && (
                  <>
                    <button onClick={() => newBranch(active!, sel.id)}>ここから分岐</button>
                    <button onClick={() => setPath(activeBranch.nodes.filter((x) => x !== sel.id))}>「{active}」から外す</button>
                  </>
                )}
                {selSlide && <button onClick={() => addSlide(selSlide.id)} title="同じスライドを別の位置でもう一度通すとき">同じスライドのノードを追加</button>}
                {(() => {
                  const r = runOf(sel.id);
                  return r && expanded.has(r.id) ? (
                    <button
                      onClick={() => collapseRun(r.id)}
                      title={`この前後の一本道（${r.nodes.length}枚）を1つにまとめる`}
                    >
                      一本道をまとめる
                    </button>
                  ) : null;
                })()}
                <button className="danger" onClick={() => removeNode(sel.id)}>ノード削除</button>
              </div>
            </section>
          )}

          {activeBranch && (
            <section>
              <h2>
                <span className="dot" style={{ background: activeBranch.color }} /> {activeBranch.name} の経路
              </h2>
              {activeBranch.nodes.length === 0 && <p className="muted">ノードを選んで「末尾に追加」するか、キャンバスで接続してください。</p>}
              <ol className="path">
                {activeBranch.nodes.map((nid, i) => {
                  const s = slideIndex.get(nodeById.get(nid)?.slide ?? "");
                  return (
                    <li key={nid} className={nid === selected ? "sel" : ""} onClick={() => focusNode(nid)}>
                      <span className="pno">{i + 1}</span>
                      <span className="ptitle">{s ? `#${s.order} ${s.title || "（無題）"}` : "削除済み"}</span>
                      <span className="pbtn">
                        <button onClick={(e) => (e.stopPropagation(), move(i, -1))} disabled={i === 0} aria-label="上へ">↑</button>
                        <button onClick={(e) => (e.stopPropagation(), move(i, 1))} disabled={i === activeBranch.nodes.length - 1} aria-label="下へ">↓</button>
                        <button onClick={(e) => (e.stopPropagation(), setPath(activeBranch.nodes.filter((x) => x !== nid)))} aria-label="経路から外す">×</button>
                      </span>
                    </li>
                  );
                })}
              </ol>
            </section>
          )}

          <section>
            <details>
              <summary>
                <h2>スライド一覧（{project.slides.length}）</h2>
              </summary>
              <ul className="slides">
                {project.slides.map((s, i) => (
                  <li key={s.id}>
                    <span className="muted">#{i + 1}</span> <span className="ptitle">{s.title || "（無題）"}</span>
                    <button onClick={() => addSlide(s.id)} title={active ? `ノードを作って「${active}」の末尾に追加` : "ノードを作る"}>
                      ＋
                    </button>
                  </li>
                ))}
              </ul>
            </details>
          </section>

          {project.issues.length > 0 && (
            <section>
              <h2>注意</h2>
              <ul className="issues">
                {project.issues.map((i, k) => (
                  <li key={k} className={i.level}>
                    {i.message}
                  </li>
                ))}
              </ul>
            </section>
          )}
        </aside>
      </main>
    </div>
  );
}

function syncSummary(r: Record<string, unknown> | undefined): string {
  if (!r) return "読み戻しました";
  const len = (k: string) => (Array.isArray(r[k]) ? (r[k] as unknown[]).length : 0);
  return `読み戻しました: 新規スライド ${len("new_slides")}枚 / 複製 ${len("duplicated_slides")}枚 / 削除 ${len("deleted_slides")}枚 / 新規図形 ${r["new_shapes"] ?? 0}個（新規スライドは未接続のノードとして追加されます）`;
}
