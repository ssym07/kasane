import { Handle, Position, type Node, type NodeProps } from "@xyflow/react";

export type Step = { branch: string; color: string; index: number | string };
/** 選択中のレイヤーでこのスライドに差分があるとき */
export type LayerMark = { name: string; color: string; stale: boolean } | null;

/**
 * 各Branchで何枚目かのバッジ。同じ番号のBranchは1つのバッジにまとめ、色の点で並べる
 * (Branchが多いとバッジがカードからはみ出すため)。
 */
function Steps({ steps }: { steps: Step[] }) {
  const groups: { label: string; items: Step[] }[] = [];
  for (const st of steps) {
    const label = String(st.index);
    const g = groups.find((x) => x.label === label);
    if (g) g.items.push(st);
    else groups.push({ label, items: [st] });
  }
  return (
    <span className="steps">
      {groups.map((g) => {
        const title = g.items.map((x) => `${x.branch} の ${x.index}枚目`).join("\n");
        if (g.items.length === 1)
          return (
            <span key={g.label} className="step" style={{ background: g.items[0].color }} title={title}>
              {g.label}
            </span>
          );
        return (
          <span key={g.label} className="step multi" title={title}>
            <span className="dots">
              {g.items.map((x) => (
                <span key={x.branch} className="sdot" style={{ background: x.color }} />
              ))}
            </span>
            {g.label}
          </span>
        );
      })}
    </span>
  );
}

function LayerChip({ mark }: { mark: LayerMark }) {
  if (!mark) return null;
  return (
    <span
      className={"layer-chip" + (mark.stale ? " stale" : "")}
      style={{ color: mark.color, borderColor: mark.color }}
      title={mark.stale ? `${mark.name}: 見直しが必要な図形があります` : `${mark.name} の差分があります`}
    >
      {mark.stale ? "⚠ " : ""}
      {mark.name}
    </span>
  );
}
export type SlideNodeData = {
  order: number | null; // Base内の並び(1始まり)。削除済みなら null
  title: string;
  lines: string[];
  description: string;
  /** サムネイル表示中なら画像のURL(null: 準備中, false: Quick Look で描けなかった) */
  thumb?: string | null | false;
  steps: Step[];
  inActive: boolean;
  activeColor: string | null;
  layer: LayerMark;
  /** 展開中の一本道の先頭なら、まとめ直す操作(枚数つき) */
  collapse?: { count: number; onCollapse: () => void };
};
export type SlideFlowNode = Node<SlideNodeData, "slide">;

export function SlideNode({ data, selected }: NodeProps<SlideFlowNode>) {
  const missing = data.order === null;
  const cls = ["slide-node", selected && "selected", data.inActive ? "in-active" : "dim", missing && "missing"]
    .filter(Boolean)
    .join(" ");
  return (
    <div className={cls} style={data.inActive && data.activeColor ? { borderColor: data.activeColor } : undefined}>
      <Handle type="target" position={Position.Left} />
      <div className="slide-node-head">
        <span className="slide-no">{missing ? "削除済み" : `#${data.order}`}</span>
        <LayerChip mark={data.layer} />
        {data.collapse && (
          <button
            className="collapse-btn nodrag"
            title={`ここから続く一本道（${data.collapse.count}枚）を1枚にまとめる`}
            onClick={(e) => {
              e.stopPropagation();
              data.collapse!.onCollapse();
            }}
          >
            ⇤ {data.collapse.count}枚をまとめる
          </button>
        )}
        <Steps steps={data.steps} />
      </div>
      {data.thumb !== undefined && (
        <div className="thumb">
          {data.thumb ? (
            <img src={data.thumb} alt="" draggable={false} />
          ) : data.thumb === false ? (
            <span className="muted" title="Quick Look がこのスライドを描けませんでした。スライドを編集すると作り直します">
              画像を作れません
            </span>
          ) : (
            <span className="muted">画像を準備中…</span>
          )}
        </div>
      )}
      <div className="slide-title">{data.title || "（無題）"}</div>
      {data.thumb === undefined && data.description && (
        <div className="slide-desc" title={data.description}>
          {data.description}
        </div>
      )}
      {data.thumb === undefined && data.lines.slice(0, data.description ? 1 : 2).map((l, i) => (
        <div key={i} className="slide-line">
          {l}
        </div>
      ))}
      <Handle type="source" position={Position.Right} />
    </div>
  );
}

export type RunNodeData = {
  fromOrder: number | null;
  toOrder: number | null;
  count: number;
  first: string;
  last: string;
  steps: Step[];
  inActive: boolean;
  activeColor: string | null;
  layer: LayerMark;
};
export type RunFlowNode = Node<RunNodeData, "run">;

/** まとめた一本道。クリックで展開する */
export function RunNode({ data, selected }: NodeProps<RunFlowNode>) {
  const cls = ["slide-node", "run-node", selected && "selected", data.inActive ? "in-active" : "dim"].filter(Boolean).join(" ");
  const range = data.fromOrder && data.toOrder ? `#${data.fromOrder}〜#${data.toOrder}` : "";
  return (
    <div
      className={cls}
      style={data.inActive && data.activeColor ? { borderColor: data.activeColor } : undefined}
      title="クリックで展開"
    >
      <Handle type="target" position={Position.Left} />
      <div className="slide-node-head">
        <span className="slide-no">
          {range} · {data.count}枚
        </span>
        <LayerChip mark={data.layer} />
        <Steps steps={data.steps} />
      </div>
      <div className="slide-title">{data.first || "（無題）"}</div>
      <div className="slide-line">⋮ {data.count - 2}枚</div>
      <div className="slide-title">{data.last || "（無題）"}</div>
      <Handle type="source" position={Position.Right} />
    </div>
  );
}
