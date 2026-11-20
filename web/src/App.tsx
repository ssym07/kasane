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
import { api, ApiError, type EditStatus, type PreviewStatus, type Project } from "./api";
import { RunNode, SlideNode, type LayerMark, type RunFlowNode, type SlideFlowNode, type Step } from "./SlideNode";
import { BranchEdge, type BranchFlowEdge } from "./BranchEdge";
import { collapseView, findRuns } from "./collapse";
import { BranchPlanner } from "./BranchPlanner";
import { HistoryPanel } from "./HistoryPanel";
import { ScriptView } from "./ScriptView";

const nodeTypes = { slide: SlideNode, run: RunNode };
const edgeTypes = { branch: BranchEdge };

type Exported = { file: string; slides: number; label: string };
type AppNode = SlideFlowNode | RunFlowNode;

/** 起動時・自動配置後の表示倍率。これより縮めないと全体が入らないときは、選択中のBranchの先頭から表示する */
const HOME_ZOOM = 0.85;
const CARD_W = 214;
/** サムネイル表示中は、表示上だけ行の間隔をこの倍率で広げる(保存する座標は変えない) */
const THUMB_Y = 1.6;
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
  const [edit, setEdit] = useState<EditStatus>({ active: false });
  const [mode, setMode] = useState<"graph" | "script">("graph");
  const [previews, setPreviews] = useState<PreviewStatus | null>(null);
  const [hovered, setHovered] = useState<string | null>(null);
  const [thumbs, setThumbs] = useState<boolean>(() => {
    try {
      return localStorage.getItem("pbranch.thumbs") === "1";
    } catch {
      return false;
    }
  });
  const yScale = thumbs ? THUMB_Y : 1;
  const CARD_H = thumbs ? 210 : 84;
  const [layerId, setLayerId] = useState<string | null>(null); // null = Base（共通）
  const [blankForm, setBlankForm] = useState<{ layouts: { part: string; name: string; type: string }[]; layout: string; title: string } | null>(null);
  const moreMenu = useRef<HTMLDetailsElement>(null);
  /** 新しいBranchの作成パネル(base: 元にするBranch、until: ここまで共有) */
  const [planner, setPlanner] = useState<{ base: string | null; until: string | null } | null>(null);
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

  // PowerPointで編集中は状態を定期的に確認し、読み戻されたらプロジェクトを読み直す
  const editing = !!project?.editing || edit.active;
  const lastUpdated = useRef<string | undefined>(undefined);
  useEffect(() => {
    lastUpdated.current = project?.manifest.updated;
  }, [project]);
  useEffect(() => {
    if (!editing) return;
    let alive = true;
    const tick = async () => {
      try {
        const st = await api.editStatus();
        if (!alive) return;
        setEdit(st);
        if (st.project_updated && st.project_updated !== lastUpdated.current) {
          lastUpdated.current = st.project_updated;
          const p = await api.project();
          if (alive) setProject(p);
          if (st.last_report) setNotice(syncSummary(st.last_report as unknown as Record<string, unknown>));
        }
      } catch {
        /* 次の周期で再試行 */
      }
    };
    tick();
    const t = setInterval(tick, 1500);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [editing]);

  /** branch=null ならBase全体 */
  const startEdit = (branch: string | null) =>
    run(async () => {
      setEdit(await api.editStart(layerId, branch));
      setNotice(null);
      return api.project();
    });
  const stopEdit = () =>
    run(async () => {
      const p = await api.editStop();
      setEdit({ active: false });
      return p;
    });

  // プレビュー画像: プロジェクトかレイヤーが変わったら取り直し、作成中は少し待って取り直す
  useEffect(() => {
    if (!project) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const load = async () => {
      try {
        const st = await api.previews(layerId);
        if (!alive) return;
        setPreviews(st);
        if (st.running) timer = setTimeout(load, 1500);
      } catch {
        /* プレビューは補助機能なので、失敗しても他は使える */
      }
    };
    load();
    return () => {
      alive = false;
      if (timer) clearTimeout(timer);
    };
  }, [project?.manifest.updated, layerId]);
  const previewOf = (slideId: string | undefined) => {
    const key = slideId ? previews?.images[slideId] : undefined;
    if (key) return api.previewUrl(key);
    return slideId && previews?.failed?.includes(slideId) ? false : null;
  };

  // 選択中のBranchが消えたら先頭へ
  useEffect(() => {
    if (!project) return;
    if (!active || !project.branches.some((b) => b.name === active)) setActive(project.branches[0]?.name ?? null);
  }, [project, active]);

  const slideIndex = useMemo(() => new Map(project?.slides.map((s, i) => [s.id, { ...s, order: i + 1 }])), [project]);
  const nodeById = useMemo(() => new Map(project?.nodes.map((n) => [n.id, n])), [project]);
  const activeBranch = project?.branches.find((b) => b.name === active) ?? null;
  const layer = project?.layers.find((l) => l.id === layerId) ?? null;

  // 選択中のレイヤーが消えたらBaseへ
  useEffect(() => {
    if (project && layerId && !project.layers.some((l) => l.id === layerId)) setLayerId(null);
  }, [project, layerId]);

  /** スライドごとのレイヤー差分の印 */
  const layerMarkOf = useMemo(() => {
    if (!layer) return () => null as LayerMark;
    const changed = new Set(layer.changed_slides);
    const stale = new Set(layer.stale.map((x) => x.slide));
    return (slideIds: string[]): LayerMark =>
      slideIds.some((id) => changed.has(id))
        ? { name: layer.name, color: layer.color, stale: slideIds.some((id) => stale.has(id)) }
        : null;
  }, [layer]);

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
          position: { x: n.x - (view.shift.get(n.id) ?? 0), y: n.y * yScale },
          selected: sel.has(n.id),
          data: {
            order: s ? s.order : null,
            title: s?.title ?? n.slide,
            lines: s?.lines ?? [],
            description: s?.description ?? "",
            thumb: thumbs ? previewOf(n.slide) : undefined,
            steps: steps.get(n.id) ?? [],
            inActive: inActive(n.id),
            activeColor: activeBranch?.color ?? null,
            layer: layerMarkOf([n.slide]),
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
          position: { x: first.x - (view.shift.get(first.id) ?? 0), y: first.y * yScale },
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
            layer: layerMarkOf(r.nodes.map((id) => nodeById.get(id)!.slide)),
          },
        });
      }
      return out;
    });
  }, [project, slideIndex, nodeById, activeBranch, view, collapsed, runs, expanded, collapseRun, layerMarkOf, setNodes, thumbs, previews]);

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
  }, [project === null, mode]);

  // 原稿の画面からグラフに戻ったら、キャンバスを作り直すので表示位置も整え直す
  useEffect(() => {
    if (mode === "graph") homed.current = false;
  }, [mode]);

  /**
   * 動かせる範囲 = 表示中のスライドの外接矩形 + 余白。
   * ドラッグ中に範囲が揺れないよう、保存済みの座標から求める。
   * 縮小も、この範囲全体が画面に収まる倍率までに制限する。
   */
  const { extent, minZoom } = useMemo(() => {
    const heads = new Set(collapsed.map((r) => r.nodes[0]));
    const pts = (project?.nodes ?? [])
      .filter((n) => !view.hidden.has(n.id) || heads.has(n.id))
      .map((n) => ({ x: n.x - (view.shift.get(n.id) ?? 0), y: n.y * yScale }));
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
  }, [project, view, collapsed, canvasSize, yScale, CARD_H]);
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
  }, [nodes, activeBranch, view, fitView, setViewport, CARD_H]);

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
        .map((n) => [n.id, { x: Math.round(n.position.x + (view.shift.get(n.id) ?? 0)), y: Math.round(n.position.y / yScale) }]),
    );
    if (Object.keys(positions).length) run(() => api.moveNodes(positions));
  };

  /** 選択中のBranchの最後から dst に合流するときの続きの候補(サーバの merge_options と同じ考え方) */
  const mergeOptions = (dst: string) => {
    if (!project || !activeBranch) return [];
    const seq = new Set(activeBranch.nodes);
    const out: { branches: string[]; nodes: string[]; ok: boolean }[] = [];
    for (const b of project.branches) {
      if (b.name === active || !b.nodes.includes(dst)) continue;
      const rest = b.nodes.slice(b.nodes.indexOf(dst));
      const same = out.find((o) => o.nodes.join() === rest.join());
      if (same) same.branches.push(b.name);
      else out.push({ branches: [b.name], nodes: rest, ok: !rest.some((x) => seq.has(x)) });
    }
    return out;
  };

  const doMerge = (dst: string, follow: string | null, count: number) =>
    run(async () => {
      const p = await api.merge(active!, dst, follow);
      setNotice(`「${active}」の最後から合流しました（${follow ?? "他のBranch"}の続き ${count}枚を引き継ぎ）`);
      return p;
    });

  const onConnect = (c: Connection) => {
    if (!active) return setError("先にBranchを選んでください");
    // 最後のスライドから他のBranchのスライドへつないだら、そのBranchの続きを引き継いで合流する
    const srcRun = runs.find((r) => r.id === c.source);
    const dstRun = runs.find((r) => r.id === c.target);
    const srcId = srcRun ? srcRun.nodes[srcRun.nodes.length - 1] : c.source;
    const dstId = dstRun ? dstRun.nodes[0] : c.target;
    // つなぎ元が選択中のBranchに無いとつなげない。どのスライドで、どのBranchにあるかを示す
    if (activeBranch && activeBranch.nodes.length > 0 && !activeBranch.nodes.includes(srcId)) {
      const sl = slideIndex.get(nodeById.get(srcId)?.slide ?? "");
      const on = project!.branches.filter((b) => b.nodes.includes(srcId)).map((b) => `「${b.name}」`);
      return setError(
        `つなぎ元の「#${sl?.order ?? "?"} ${sl?.title || "（無題）"}」は、選択中のBranch「${active}」の経路にありません。` +
          (on.length
            ? `このスライドは${on.join("・")}の経路にあります。そのBranchの経路を変えるなら、右の「Branch」で選んでからつないでください。`
            : `どのBranchにも入っていないスライドです。「${active}」に入れるなら、カードを選んで「末尾に追加」を使うか、「${active}」上のカードからこのカードへつないでください。`),
      );
    }
    const last = activeBranch?.nodes[activeBranch.nodes.length - 1];
    if (srcId === last && !activeBranch?.nodes.includes(dstId)) {
      const opts = mergeOptions(dstId).filter((o) => o.ok);
      if (opts.length === 1 && opts[0].nodes.length > 1) return doMerge(dstId, opts[0].branches[0], opts[0].nodes.length);
      if (opts.length > 1)
        setNotice("合流先を通るBranchが複数あります。1枚だけつなぎました。続きを引き継ぐときは、合流先のカードを選んで「ここに合流」を使ってください");
    }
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
    run(() => api.addNode(slideId, Math.round(center.x), Math.round(center.y / yScale), active ?? undefined));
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
      const r = await api.export(branch, layerId);
      const label = (branch ?? "Base全体") + (layer ? ` × ${layer.name}` : "");
      setExported({ file: r.file, slides: r.slides, label });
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
          <span className="seg mode">
            <button className={mode === "graph" ? "on share" : ""} onClick={() => setMode("graph")}>
              グラフ
            </button>
            <button className={mode === "script" ? "on share" : ""} onClick={() => setMode("script")}>
              原稿
            </button>
          </span>
          {mode === "graph" && (
            <button
              disabled={busy}
              onClick={async () => {
                if (await run(() => api.layout())) homed.current = false;
              }}
            >
              自動配置
            </button>
          )}
          <button className="primary" disabled={!activeBranch || busy} onClick={() => doExport(active)}>
            「{active ?? "-"}{layer ? ` × ${layer.name}` : ""}」をPPTXに書き出し
          </button>
          <button
            disabled={busy || editing || !activeBranch}
            onClick={() => startEdit(active)}
            title={
              layer
                ? `「${active}」の経路のスライドを、「${layer.name}」を重ねてPowerPointで開きます。翻訳・配置の調整をして保存すると、Baseとの差分（図形単位）として取り込みます`
                : `「${active}」の経路のスライドをPowerPointで開きます。保存するたびに取り込み、スライドの追加・並べ替え・削除は「${active}」の経路に反映します（Baseからは消しません）`
            }
          >
            「{active ?? "-"}{layer ? ` × ${layer.name}` : ""}」をPowerPointで編集
          </button>
          <details className="menu" ref={moreMenu}>
            <summary>その他 ▾</summary>
            <div className="menu-items" onClick={() => moreMenu.current?.removeAttribute("open")}>
              <button disabled={busy || editing} onClick={() => startEdit(null)}>
                {layer ? `全スライド × ${layer.name} をPowerPointで編集` : "Base全体をPowerPointで編集"}
              </button>
              <button disabled={busy} onClick={() => doExport(null)} title="全スライドを含むBase資料">
                Base全体を書き出し{layer ? `（× ${layer.name}）` : ""}
              </button>
              <button disabled={busy || editing} onClick={() => fileInput.current?.click()} title="PowerPointで編集したBase全体を取り込む">
                Baseを読み戻し…
              </button>
            </div>
          </details>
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

      {(error || notice || exported || editing) && (
        <div className="messages">
          {editing && (
            <div className="msg editing">
              <span className="pulse" />
              PowerPointで「{edit.branch ?? "Base全体"}{edit.layer_name ? ` × ${edit.layer_name}` : ""}」を編集中 — 保存するたびに自動で取り込みます
              {edit.last_sync && <span className="muted">（最終取り込み {new Date(edit.last_sync).toLocaleTimeString()}）</span>}
              <button onClick={stopEdit} disabled={busy}>
                編集を終了
              </button>
            </div>
          )}
          {editing && edit.error && (
            <div className="msg error">
              取り込めませんでした: {edit.error}
              {edit.needs_confirm && (
                <button onClick={() => api.editConfirmDelete().then(setEdit).catch((e) => setError(String(e)))}>
                  削除を含めて取り込む
                </button>
              )}
            </div>
          )}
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
        {mode === "script" && (
          <ScriptView
            project={project}
            branch={active}
            layer={layer}
            selected={selected}
            onSelect={setSelected}
            busy={busy}
            run={run}
            setError={(m) => setError(m)}
            onExported={(file, slides, label) => setExported({ file, slides, label })}
          />
        )}
        {mode === "graph" && (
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
            onNodeMouseEnter={(_e, n) => setHovered(n.id)}
            onNodeMouseLeave={() => setHovered(null)}
            deleteKeyCode={null}
            minZoom={minZoom}
            translateExtent={extent}
          >
            <Background gap={24} />
            <Controls />
            <MiniMap pannable zoomable />
          </ReactFlow>
          <div className="hint">ノード右端の点から別のノードへドラッグ → 選択中のBranchでその順に通る</div>
          <label className="thumb-toggle" title="カードにスライドの画像を表示します（Quick Look で作成）">
            <input
              type="checkbox"
              checked={thumbs}
              disabled={previews !== null && !previews.available}
              onChange={(e) => {
                setThumbs(e.target.checked);
                try {
                  localStorage.setItem("pbranch.thumbs", e.target.checked ? "1" : "0");
                } catch {
                  /* 保存できなくても表示は切り替わる */
                }
              }}
            />
            サムネイル{previews?.running && <span className="muted">（作成中…）</span>}
          </label>
          {(() => {
            // カーソルを合わせたカード(なければ選択中のカード)を大きく表示
            const nid = hovered ?? selected;
            const run_ = nid ? runs.find((r) => r.id === nid) : undefined;
            const node = nid ? nodeById.get(run_ ? run_.nodes[0] : nid) : undefined;
            const url = previewOf(node?.slide);
            if (!node || !url) return null;
            const s = slideIndex.get(node.slide);
            return (
              <div className="preview-pop">
                <img src={url} alt="" />
                <div className="cap">
                  {s ? `#${s.order} ${s.title || "（無題）"}` : ""}
                  {layer && <span className="muted"> · {layer.name}</span>}
                </div>
              </div>
            );
          })()}
        </div>
        )}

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
              <button onClick={() => setPlanner({ base: active, until: null })}>＋ 新規</button>
              <button disabled={!active} onClick={() => newBranch(active!)}>複製</button>
              <button disabled={!active} onClick={renameBranch}>名前変更</button>
              <button disabled={!active} className="danger" onClick={deleteBranch}>削除</button>
            </div>
            {planner && (
              <>
                <h2 style={{ marginTop: 12 }}>新しいBranch</h2>
                <BranchPlanner
                  key={`${planner.base}|${planner.until}`}
                  branches={project.branches}
                  initialBase={planner.base}
                  until={planner.until}
                  label={(nid) => {
                    const s = slideIndex.get(nodeById.get(nid)?.slide ?? "");
                    return s ? `#${s.order} ${s.title || "（無題）"}` : "削除済み";
                  }}
                  describe={(nid) => slideIndex.get(nodeById.get(nid)?.slide ?? "")?.description ?? ""}
                  busy={busy}
                  disabledReason={editing ? "PowerPointで編集中は、複製・空のスライドを作れません" : null}
                  onCancel={() => setPlanner(null)}
                  onCreate={(name, rows) =>
                    run(async () => {
                      const p = await api.createBranchPlanned(name, rows);
                      setPlanner(null);
                      setActive(name);
                      return p;
                    })
                  }
                />
              </>
            )}
          </section>

          <section>
            <h2>Layer</h2>
            <ul className="layers">
              <li className={layerId === null ? "active" : ""} onClick={() => setLayerId(null)}>
                <span className="dot base" />
                <span className="name">Base（共通）</span>
              </li>
              {project.layers.map((l) => (
                <li key={l.id} className={l.id === layerId ? "active" : ""} onClick={() => setLayerId(l.id)}>
                  <span className="dot" style={{ background: l.color }} />
                  <span className="name">{l.name}</span>
                  {l.stale.length > 0 && <span className="warn" title="見直しが必要な図形">⚠{l.stale.length}</span>}
                  <span className="muted">差分{l.changed_slides.length}枚</span>
                </li>
              ))}
            </ul>
            <div className="row">
              <button
                disabled={editing}
                onClick={() => {
                  const name = window.prompt("新しいレイヤーの名前（例: English）", "");
                  if (name)
                    run(async () => {
                      const p = await api.createLayer(name.trim());
                      setLayerId(p.layers.find((l) => l.name === name.trim())?.id ?? null);
                      return p;
                    });
                }}
              >
                ＋ 新規
              </button>
              <button
                disabled={!layer}
                onClick={() => {
                  const name = layer && window.prompt("新しい名前", layer.name);
                  if (layer && name && name !== layer.name) run(() => api.renameLayer(layer.id, name.trim()));
                }}
              >
                名前変更
              </button>
              <button
                disabled={!layer || editing}
                className="danger"
                onClick={() => {
                  if (layer && window.confirm(`レイヤー「${layer.name}」を削除しますか？（レイヤーの差分は失われます）`))
                    run(() => api.deleteLayer(layer.id));
                }}
              >
                削除
              </button>
            </div>
            {layer && (
              <p className="muted small">
                置き換え {layer.counts.replaced} · 追加 {layer.counts.added} · 削除 {layer.counts.removed}（図形）。
                「{layer.name}をPowerPointで編集」で翻訳・調整します。
              </p>
            )}
            {layer && layer.stale.length > 0 && (
              <>
                <h2 className="warn">見直しが必要な図形</h2>
                <ul className="stale-list">
                  {layer.stale.map((x) => {
                    const s = slideIndex.get(x.slide);
                    return (
                      <li key={x.slide + (x.shape ?? "")}>
                        <div>
                          {s ? `#${s.order} ${s.title || "（無題）"}` : "削除済みスライド"}
                          {x.shape_name && <span className="muted"> · {x.shape_name}</span>}
                        </div>
                        <div className="muted">{x.reason}（レイヤーでは置き換え済み）</div>
                        {x.shape && (
                          <div className="row">
                            <button
                              disabled={editing}
                              onClick={() => run(() => api.resolve(layer.id, x.slide, x.shape!, "accept"))}
                              title="レイヤー側の内容のままでよいとして、見直し済みにします"
                            >
                              確認済みにする
                            </button>
                            <button
                              disabled={editing}
                              onClick={() => run(() => api.resolve(layer.id, x.slide, x.shape!, "revert"))}
                              title="レイヤーでの置き換えをやめ、Baseの図形を使います"
                            >
                              Baseに戻す
                            </button>
                          </div>
                        )}
                      </li>
                    );
                  })}
                </ul>
              </>
            )}
          </section>

          {sel && (
            <section className="selected">
              <h2>選択中のノード</h2>
              <div className="sel-title">
                {selSlide ? `#${selSlide.order} ${selSlide.title || "（無題）"}` : "削除済みスライド"}
              </div>
              {selSlide && (
                <DescriptionEditor
                  key={selSlide.id + "|" + selSlide.description}
                  initial={selSlide.description}
                  shared={project.nodes.filter((n) => n.slide === selSlide.id).length > 1 || project.branches.filter((b) => b.nodes.includes(sel.id)).length > 1}
                  onSave={(text) => run(() => api.setDescription(selSlide.id, text))}
                />
              )}
              <div className="row">
                {activeBranch && !selInActive && (
                  <button onClick={() => setPath([...activeBranch.nodes, sel.id])}>「{active}」の末尾に追加</button>
                )}
                {activeBranch &&
                  !selInActive &&
                  activeBranch.nodes.length > 0 &&
                  mergeOptions(sel.id).map((o) => (
                    <button
                      key={o.branches.join()}
                      disabled={!o.ok}
                      onClick={() => doMerge(sel.id, o.branches[0], o.nodes.length)}
                      title={
                        o.ok
                          ? `「${active}」の最後のスライドの次にここを通り、「${o.branches.join("・")}」と同じ順で最後まで進みます`
                          : "続きに、このBranchで既に通ったスライドが含まれるため合流できません"
                      }
                    >
                      「{active}」の最後からここに合流（{o.branches.join("・")}の続き {o.nodes.length}枚）
                    </button>
                  ))}
                {activeBranch && selInActive && (
                  <>
                    <button onClick={() => setPlanner({ base: active, until: sel.id })}>ここから分岐</button>
                    <button onClick={() => setPath(activeBranch.nodes.filter((x) => x !== sel.id))}>「{active}」から外す</button>
                  </>
                )}
                {selSlide && (
                  <button
                    disabled={editing}
                    onClick={() =>
                      run(() => api.duplicate(selSlide.id, active, selInActive ? sel.id : null))
                    }
                    title={
                      editing
                        ? "PowerPointで編集中は使えません"
                        : "このスライドを複製して新しいスライドを作り、選択中のBranchのこの直後（経路外なら末尾）に入れます。中身は「PowerPointで編集」で直します"
                    }
                  >
                    複製して「{active ?? "-"}」に追加
                  </button>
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
              {(() => {
                const afterNode = sel && selInActive ? sel.id : null;
                const afterSlide = afterNode ? slideIndex.get(nodeById.get(afterNode)!.slide) : undefined;
                const where = afterSlide ? `#${afterSlide.order} ${afterSlide.title || "（無題）"} の後` : "末尾";
                if (!blankForm)
                  return (
                    <div className="row">
                      <button
                        disabled={editing || busy}
                        title={editing ? "PowerPointで編集中は使えません" : "レイアウトを選んで空のスライドを作り、この経路に入れます"}
                        onClick={() =>
                          run(async () => {
                            const ls = await api.layouts();
                            const def = ls.find((l) => l.type === "titleOnly") ?? ls[0];
                            setBlankForm({ layouts: ls, layout: def?.part ?? "", title: "" });
                          })
                        }
                      >
                        ＋ 空のスライド
                      </button>
                    </div>
                  );
                return (
                  <form
                    className="blank-form"
                    onSubmit={(e) => {
                      e.preventDefault();
                      run(async () => {
                        const p = await api.addBlank(blankForm.layout, blankForm.title, active, afterNode);
                        setBlankForm(null);
                        if (p.result?.node) setSelected(p.result.node as string);
                        return p;
                      });
                    }}
                  >
                    <label>
                      レイアウト
                      <select value={blankForm.layout} onChange={(e) => setBlankForm({ ...blankForm, layout: e.target.value })}>
                        {blankForm.layouts.map((l) => (
                          <option key={l.part} value={l.part}>
                            {l.name || l.part}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      タイトル
                      <input
                        value={blankForm.title}
                        placeholder="（空欄でも可）"
                        onChange={(e) => setBlankForm({ ...blankForm, title: e.target.value })}
                        autoFocus
                      />
                    </label>
                    <div className="muted">挿入位置: {where}（カードを選ぶと位置を変えられます）</div>
                    <div className="row">
                      <button className="primary" type="submit" disabled={busy || editing}>
                        追加
                      </button>
                      <button type="button" onClick={() => setBlankForm(null)}>
                        やめる
                      </button>
                    </div>
                  </form>
                );
              })()}
              <ol className="path">
                {activeBranch.nodes.map((nid, i) => {
                  const s = slideIndex.get(nodeById.get(nid)?.slide ?? "");
                  return (
                    <li key={nid} className={nid === selected ? "sel" : ""} onClick={() => focusNode(nid)} title={s?.description || undefined}>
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

          <section>
            <HistoryPanel project={project} editing={editing} busy={busy} run={run} setError={setError} />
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

/** スライドの説明の編集欄。フォーカスが外れたとき(または⌘Enter)に保存する */
function DescriptionEditor({ initial, shared, onSave }: { initial: string; shared: boolean; onSave: (text: string) => void }) {
  const [text, setText] = useState(initial);
  const save = () => {
    if (text.trim() !== initial.trim()) onSave(text);
  };
  return (
    <label className="desc-editor">
      説明{shared && <span className="muted">（共有しているBranchすべてに表示）</span>}
      <textarea
        value={text}
        rows={2}
        maxLength={500}
        placeholder="このスライドの簡単な内容（アプリ内だけのメモ。PPTXには書き出しません）"
        onChange={(e) => setText(e.target.value)}
        onBlur={save}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) (e.target as HTMLTextAreaElement).blur();
        }}
      />
    </label>
  );
}

function syncSummary(r: Record<string, unknown> | undefined): string {
  if (!r) return "読み戻しました";
  if ("changed_slides" in r) {
    const w = Array.isArray(r.warnings) && r.warnings.length ? `　注意: ${(r.warnings as string[]).join(" / ")}` : "";
    return `レイヤーに取り込みました: 差分のあるスライド ${r.changed_slides}枚 / 置き換え ${r.replaced} / 追加 ${r.added} / 削除 ${r.removed}（図形）${w}`;
  }
  const len = (k: string) => (Array.isArray(r[k]) ? (r[k] as unknown[]).length : 0);
  return `読み戻しました: 新規スライド ${len("new_slides")}枚 / 複製 ${len("duplicated_slides")}枚 / 削除 ${len("deleted_slides")}枚 / 新規図形 ${r["new_shapes"] ?? 0}個（新規スライドは未接続のノードとして追加されます）`;
}
